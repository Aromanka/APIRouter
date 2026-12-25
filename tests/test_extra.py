import asyncio
import sqlite3

import httpx
import pytest
from openai import AsyncOpenAI

from apirouter.services import gateway as handler
from apirouter.services import keys


async def test_sdk(gateway):
    g = gateway
    g.respond = lambda req: httpx.Response(
        200,
        json={
            "id": "chatcmpl_1",
            "object": "chat.completion",
            "created": 1,
            "model": "example",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "ok"},
                }
            ],
        },
    )
    sdk = AsyncOpenAI(
        base_url="http://localhost/v1", api_key=g.tokens[0], http_client=g.client, max_retries=0
    )
    result = await sdk.chat.completions.create(
        model="example",
        messages=[
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "call_a",
                        "type": "function",
                        "function": {"name": "f", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_a", "content": "answer"},
        ],
    )
    assert result.choices[0].message.content == "ok"
    assert len(g.calls) == 1


async def test_storage_failures(gateway, monkeypatch):
    g = gateway

    def broken(*args):
        raise sqlite3.OperationalError("confidential")

    monkeypatch.setattr(handler, "finish", broken)
    monkeypatch.setattr(handler, "bind", broken)
    g.respond = lambda req: httpx.Response(200, json={"id": "resp_unbound"})
    assert (await g.client.post("/v1/responses", json={})).status_code == 200
    assert (
        await g.client.post("/v1/responses", json={"previous_response_id": "resp_unbound"})
    ).status_code == 404
    monkeypatch.setattr(handler, "choose", broken)
    assert (await g.client.get("/v1/models")).status_code == 503
    assert len(g.calls) == 1


async def test_shared_account(gateway):
    g = gateway
    with g.db.transaction(True) as db:
        db.execute(
            "INSERT INTO accounts(provider,name,created_at,updated_at) VALUES('openai','team',1,1)"
        )
        db.execute("UPDATE upstream_keys SET account_id=1")
    g.respond = lambda req: httpx.Response(
        429, json={"error": {"code": "insufficient_quota", "scope": "organization"}}
    )
    assert (await g.client.get("/v1/models")).status_code == 429
    assert (await g.client.get("/v1/models")).status_code == 503
    assert len(g.calls) == 1


async def test_empty_pool(gateway):
    g = gateway
    for index in (1, 2):
        keys.manage(g.db, index, "disable")
    assert (await g.client.get("/health/ready")).status_code == 200
    assert (await g.client.get("/v1/models")).status_code == 503
    assert not g.calls


async def test_midstream_failure(gateway):
    class Broken(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b"data: {}\n\n"
            raise httpx.ReadError("interrupted")

        async def aclose(self):
            self.closed = True

    stream = Broken()
    g = gateway
    g.respond = lambda req: httpx.Response(
        200, stream=stream, headers={"content-type": "text/event-stream"}
    )
    with pytest.raises(RuntimeError, match="interrupted"):
        await g.client.post("/v1/responses", json={"stream": True})
    assert stream.closed and len(g.calls) == 1
    (row,) = g.db.query("SELECT outcome,total_tokens FROM request_logs")
    assert row == {"outcome": "interrupted", "total_tokens": None}


async def test_late_success_after_rejection(gateway):
    g = gateway
    ready = asyncio.Event()
    release = asyncio.Event()

    class Delayed(httpx.AsyncByteStream):
        async def __aiter__(self):
            ready.set()
            await release.wait()
            yield b"{}"

    g.respond = lambda req: httpx.Response(
        200, headers={"content-type": "application/json"}, stream=Delayed()
    )
    first = asyncio.create_task(g.client.get("/v1/models"))
    await asyncio.wait_for(ready.wait(), 2)
    g.respond = lambda req: httpx.Response(401, json={"error": {"code": "invalid_api_key"}})
    assert (await g.client.get("/v1/models")).status_code == 502
    release.set()
    assert (await first).status_code == 200
    assert keys.list_keys(g.db, 1)[0]["health_status"] == "invalid"
    assert len(g.calls) == 2


async def test_malformed_multipart(gateway):
    r = await gateway.client.post(
        "/v1/images/edits",
        headers={"Content-Type": "multipart/form-data; boundary=abc"},
        content=b'--abc\r\nContent-Disposition: form-data; name="model"\r\n\r\ntest',
    )
    assert r.status_code == 400 and not gateway.calls
