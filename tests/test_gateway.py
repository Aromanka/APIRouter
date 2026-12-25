import asyncio
import json
import time

import httpx
import pytest

from apirouter.providers.openai import ENDPOINTS
from apirouter.services import keys, usage, users


async def test_auth_and_reload(gateway):
    g = gateway
    for auth in ("", "Bearer bad"):
        assert (
            await g.client.get("/v1/models", headers={"Authorization": auth})
        ).status_code == 401
    g.db.change("UPDATE downstream_tokens SET expires_at=1 WHERE id=?", (2,))
    g.db.change("UPDATE downstream_tokens SET revoked_at=1 WHERE id=?", (3,))
    for n in (1, 2):
        assert (await g.client.get("/v1/models", headers=g.auth(n))).status_code == 401
    users.update_user(g.root, "alice", "disable")
    assert "reloaded" in await asyncio.to_thread(users.reload_users, g.root, g.db)
    assert (await g.client.get("/v1/models")).status_code == 403
    (g.root / "users.yaml").write_text("users: [", encoding="utf8")
    assert not g.app.state.users.poll(True)
    assert (await g.client.get("/v1/models")).status_code == 403
    (g.root / "users.yaml").write_text("users: {}", encoding="utf8")
    users.update_user(g.root, "alice", "create")
    assert g.app.state.users.poll(True)
    assert (await g.client.get("/v1/models")).status_code == 401
    assert not g.calls


async def test_regional_refusal_is_not_a_key_failure(gateway):
    g = gateway
    code = "unsupported_country_region_territory"
    g.respond = lambda req: httpx.Response(
        403, json={"error": {"code": code, "message": g.keys[0]}}
    )
    r = await g.client.get("/v1/models")
    assert r.status_code == 403 and r.json()["error"]["code"] == code
    assert len(g.calls) == 1 and g.keys[0] not in r.text
    selected = keys.list_keys(g.db, 1)[0]
    assert selected["last_error_code"] == code
    assert selected["health_status"] == "unknown" and not selected["verified"]
    g.respond = lambda req: httpx.Response(200, json={"data": []})
    assert (await g.client.get("/v1/models")).status_code == 200
    assert g.calls[-1].headers["authorization"] == "Bearer " + g.keys[0]


async def test_key_order_and_redaction(gateway, caplog):
    g = gateway
    for _ in range(2):
        assert (await g.client.get("/v1/models")).status_code == 200
        assert g.calls[-1].headers["authorization"] == "Bearer " + g.keys[0]
    keys.manage(g.db, 2, "priority", 2)
    g.respond = lambda req: httpx.Response(
        401,
        json={"error": {"code": "invalid_api_key", "message": g.keys[1]}},
        headers={
            "set-cookie": g.keys[1],
            "x-request-id": g.keys[1],
            "openai-organization": "org-test",
        },
    )
    for n in (1, 0):
        r = await g.client.get("/v1/models")
        assert r.status_code == 502
        assert g.calls[-1].headers["authorization"] == "Bearer " + g.keys[n]
        assert g.keys[1] not in r.text + str(r.headers) + caplog.text + str(
            g.db.query("SELECT * FROM request_logs")
        )
        assert "cookie" not in g.calls[-1].headers
        assert keys.list_keys(g.db, n + 1)[0]["health_status"] == "invalid"
    assert (await g.client.get("/v1/models")).status_code == 503
    assert len(g.calls) == 4


@pytest.mark.parametrize("path,fmt", ENDPOINTS.items())
async def test_protocol(gateway, path, fmt):
    g = gateway
    path = path.replace("{model}", "example")
    body = {
        "model": "test",
        "unknown": 42,
        "tools": [{"parameters": {"properties": {"file_id": {}}}}],
        "input": [{"type": "input_image", "image_url": "data:image/png;base64,YQ=="}],
    }
    binary = b"\x00\xff\x11"
    if path.endswith("speech"):
        g.respond = lambda req: httpx.Response(
            200, content=binary, headers={"Content-Type": "audio/mpeg"}
        )
    options = {"headers": {"OpenAI-Project": "bad", "Cookie": "bad", "X-Forwarded-For": "bad"}}
    if fmt == "get":
        result = await g.client.get(path + "?limit=1", **options)
    elif fmt == "json":
        result = await g.client.post(path, json=body, **options)
    else:
        upload = g.client.build_request(
            "POST", path, files={"file": ("sound", binary)}, data={"model": "test"}, **options
        )
        await upload.aread()
        result = await g.client.send(upload)
    assert result.status_code == 200
    (req,) = g.calls
    assert req.url.host == "api.openai.com" and req.url.path == path
    assert req.content == result.request.content
    assert req.method == result.request.method
    assert not {"cookie", "openai-project", "x-forwarded-for"} & set(req.headers)
    if fmt == "get":
        assert req.url.query == b"limit=1"
    if path.endswith("speech"):
        assert result.content == binary
    assert usage.summary(g.db)[0]["unknown_usage"] == 1


@pytest.mark.parametrize(
    "method,path,data,status",
    [
        ("POST", "/v1/models", {}, 405),
        ("GET", "/v1/files", None, 404),
        ("GET", "/v1/models/a%2Fb", None, 404),
        ("GET", "/v1/models?api_key=bad", None, 400),
        (
            "POST",
            "/v1/responses",
            {"tools": [{"type": "file_search", "vector_store_ids": ["x"]}]},
            404,
        ),
        ("POST", "/v1/responses", {"input": [{"type": "item_reference", "id": "x"}]}, 404),
        ("POST", "/v1/responses", {"conversation": "x"}, 404),
        ("POST", "/v1/responses", {"previous_response_id": "resp_bad"}, 404),
        ("POST", "/v1/responses", {"stream": "true"}, 400),
    ],
)
async def test_reject(gateway, method, path, data, status):
    g = gateway
    assert (await g.client.request(method, path, json=data)).status_code == status
    assert not g.calls


async def test_binding(gateway):
    g = gateway
    stats = {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12, "nested": {"extra": 1}}
    g.respond = lambda req: httpx.Response(
        200,
        json={"id": "resp_one", "usage": stats, "unknown": 1},
        headers={"x-request-id": "req_12", "x-accel-redirect": "/bad"},
    )
    r = await g.client.post("/v1/responses", json={"input": "hi"})
    assert r.json()["unknown"] == 1 and r.headers["x-request-id"] == "req_12"
    assert "x-accel-redirect" not in r.headers
    (row,) = g.db.query("SELECT * FROM request_logs")
    assert row["total_tokens"] == 12 and json.loads(row["usage_json"]) == stats
    keys.manage(g.db, 2, "priority", 10)

    async def follow(n):
        return (
            await g.client.post(
                "/v1/responses", json={"previous_response_id": "resp_one"}, headers=g.auth(n)
            )
        ).status_code

    assert await follow(1) == 200 and g.calls[-1].headers["authorization"] == "Bearer " + g.keys[0]
    assert await follow(2) == 404
    keys.manage(g.db, 1, "disable")
    assert await follow(0) == 503 and len(g.calls) == 2


class Split(httpx.AsyncByteStream):
    closed = False

    async def __aiter__(self):
        for byte in self.data:
            yield bytes([byte])

    async def aclose(self):
        self.closed = True


async def test_sse(gateway):
    g = gateway
    stream = Split()
    stream.data = (
        'data: {"response":{"id":"resp_test"},"text":"中文"}\r\n\r\n'
        'data: {"type":"response.completed",\ndata: "response":{"usage":{"input_tokens":5}}}\n\n'
        "data: [DONE]\n\n"
    ).encode()
    g.respond = lambda req: httpx.Response(
        200, headers={"content-type": "text/event-stream"}, stream=stream
    )
    r = await g.client.post("/v1/responses", json={"stream": True})
    assert r.content == stream.data and stream.closed and g.calls[0].content == r.request.content
    assert g.db.query("SELECT * FROM resource_bindings")[0]["resource_id"] == "resp_test"
    (row,) = g.db.query("SELECT * FROM request_logs")
    assert row["input_tokens"] == 5 and row["total_tokens"] is None and row["outcome"] == "success"


@pytest.mark.parametrize(
    "failure,status",
    [
        (httpx.ProxyError, 502),
        (httpx.ConnectError, 502),
        (httpx.ReadTimeout, 504),
        (500, 500),
        (302, 502),
    ],
)
async def test_no_replay(gateway, failure, status):
    g = gateway

    def reply(req):
        if isinstance(failure, int):
            return httpx.Response(failure, headers={"location": "https://example.invalid"})
        raise failure("bad")

    g.respond = reply
    assert (await g.client.get("/v1/models")).status_code == status
    assert len(g.calls) == 1 and keys.list_keys(g.db)[0]["health_status"] == "unknown"


async def test_scoped_limits(gateway):
    g = gateway

    async def send(model, status, code):
        g.respond = lambda req: httpx.Response(
            status, json={"error": {"code": code}}, headers={"retry-after": "10"}
        )
        await g.client.post("/v1/responses", json={"model": model})
        return g.calls[-1].headers["authorization"].split()[1]

    assert await send("a", 403, "model_not_allowed") == g.keys[0]
    assert await send("a", 200, None) == g.keys[1]
    assert await send("b", 429, "rate_limit_exceeded") == g.keys[0]
    assert await send("b", 429, "insufficient_quota") == g.keys[1]
    assert (await g.client.get("/v1/models")).status_code == 503
    g.db.change("UPDATE upstream_keys SET cooldown_until=? WHERE id=1", (int(time.time()) - 1,))
    assert await send("b", 200, None) == g.keys[0]


async def test_late_and_idempotency(gateway):
    g = gateway

    def respond(req):
        keys.manage(g.db, 1, "archive")
        return httpx.Response(200, json={})

    g.respond = respond
    await g.client.get("/v1/models")
    assert keys.list_keys(g.db, 1)[0]["management_status"] == "archived"
    c = usage.Call("/v1/models", g.ids["alice"], 1)
    usage.finish(g.db, c)
    usage.finish(g.db, c)
    assert usage.summary(g.db)[0]["requests"] == 2


async def test_health_and_limits(gateway):
    g = gateway
    assert (await g.client.get("/health/ready")).status_code == 200
    g.app.state.cfg.server.max_body_bytes = 3
    assert (await g.client.post("/v1/embeddings", json={"input": 1})).status_code == 413
    assert (await g.client.post("/v1/responses", content=b"123")).status_code == 415
    assert not g.calls
