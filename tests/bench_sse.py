"""Run with pytest -qs tests/bench_sse.py on Linux with nginx and openssl installed."""

import asyncio
import json
import os
import socket
import ssl
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import httpx
from test_socket import loopback

from apirouter.main import create_app
from apirouter.services import keys, users


@asynccontextmanager
async def ingress(root, url):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    template = (Path(__file__).resolve().parents[1] / "deploy/nginx.conf").read_text()
    cert = root / "server.pem"
    key = root / "server.key"
    await asyncio.to_thread(
        subprocess.run,
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        stderr=subprocess.DEVNULL,
    )
    site = (
        template.replace("listen 443 ssl;", f"listen 127.0.0.1:{port} ssl;")
        .replace("/etc/nginx/tls/api.example.com/fullchain.pem", str(cert))
        .replace("/etc/nginx/tls/api.example.com/privkey.pem", str(key))
        .replace("http://127.0.0.1:8000", url)
    )
    assert [s.strip() for s in site.splitlines() if s.strip().startswith("listen")] == [
        f"listen 127.0.0.1:{port} ssl;"
    ]
    assert f"proxy_pass {url};" in site
    (root / "nginx.conf").write_text(
        "daemon off; master_process off; pid nginx.pid; error_log stderr warn;\n"
        "events { worker_connections 1024; }\nhttp { client_body_temp_path body; proxy_temp_path proxy;\n"
        + site
        + "\n}"
    )
    server = await asyncio.create_subprocess_exec(
        "nginx", "-p", str(root) + "/", "-c", "nginx.conf"
    )
    try:
        await asyncio.sleep(0.4)
        assert server.returncode is None
        async with httpx.AsyncClient(
            base_url=f"https://127.0.0.1:{port}",
            verify=ssl.create_default_context(cafile=str(cert)),
            trust_env=False,
            timeout=30,
            limits=httpx.Limits(max_connections=120, max_keepalive_connections=0),
        ) as client:
            yield client
    finally:
        if server.returncode is None:
            server.terminate()
        await server.wait()


async def test_streams(setup, monkeypatch, tmp_path):
    count = 100
    duration = int(os.getenv("SSE_SECONDS", "600"))
    assert duration >= 1
    interval = min(duration, 5)
    tokens = setup.tokens[:1] + setup.tokens[2:]
    team = {k: v.model_dump(mode="json") for k, v in users.read_users(setup.root).items()}
    with setup.db.transaction(True) as db:
        for i in range(count - 2):
            uid = str(uuid4())
            team[f"test{i}"] = {"id": uid, "enabled": True}
            tokens.append(users.issue(db, setup.db.vault, uid, "test"))
    (setup.root / "users.yaml").write_text(json.dumps({"users": team}))
    keys.import_keys(setup.db, [f"sk-fake-benchmark-{i:04}" for i in range(count - 2)])
    active = sent = 0
    ready = asyncio.Event()
    first = []

    async def fake(scope, receive, send):
        nonlocal active, sent
        if scope["type"] == "lifespan":
            await receive()
            await send({"type": "lifespan.startup.complete"})
            await receive()
            await send({"type": "lifespan.shutdown.complete"})
            return
        while (await receive()).get("more_body"):
            pass
        active += 1
        sent += 1
        try:
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-type", b"text/event-stream")],
                }
            )
            await send({"type": "http.response.body", "body": b"data: 0\n\n", "more_body": True})
            await asyncio.wait_for(ready.wait(), 20)
            for offset in range(0, duration, interval):
                await asyncio.sleep(min(duration - offset, interval))
                await send(
                    {
                        "type": "http.response.body",
                        "body": f"data: {offset + 1}\n\n".encode(),
                        "more_body": True,
                    }
                )
            await send({"type": "http.response.body", "body": b"data: [DONE]\n\n"})
        finally:
            active -= 1

    async with loopback(fake) as address:
        monkeypatch.setattr("apirouter.providers.openai.ORIGIN", address)
        async with loopback(create_app(setup.root)) as url, ingress(tmp_path, url) as client:
            assert (await client.get("/health/ready")).status_code == 404
            assert (await client.get("/v1/models")).status_code == 401

            async def consume(token):
                start = time.monotonic()
                items = []
                async with client.stream(
                    "POST",
                    "/v1/chat/completions",
                    json={"stream": True, "model": "example"},
                    headers={"Authorization": "Bearer " + token},
                ) as response:
                    assert response.status_code == 200
                    async for line in response.aiter_lines():
                        if not line:
                            continue
                        if not items:
                            first.append(time.monotonic() - start)
                            if len(first) == count:
                                assert active == count
                                print(
                                    f"streams={active} max_first_byte_s={max(first):.3f} hold_s={duration}",
                                    flush=True,
                                )
                                ready.set()
                        items.append(line)
                assert items == [
                    "data: 0",
                    *(f"data: {n + 1}" for n in range(0, duration, interval)),
                    "data: [DONE]",
                ]

            await asyncio.gather(*(consume(token) for token in tokens))
    assert sent == count and active == 0
    assert setup.db.query("SELECT count(*) AS n FROM request_logs WHERE outcome='success'") == [
        {"n": count}
    ]
    print(f"successes={count} upstream_calls={sent} active_after={active}", flush=True)
