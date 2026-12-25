import asyncio
import socket
from contextlib import asynccontextmanager

import httpx
import uvicorn

from apirouter.main import create_app


@asynccontextmanager
async def loopback(app):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        cfg = uvicorn.Config(app, log_config=None, access_log=False, timeout_graceful_shutdown=2)
        server = uvicorn.Server(cfg)
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            for _ in range(300):
                if server.started:
                    break
                await asyncio.sleep(0.01)
            assert server.started
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            await task


async def test_stream_before_end_and_cancel(setup, monkeypatch):
    closed = asyncio.Event()
    calls = []

    async def upstream(scope, receive, send):
        if scope["type"] == "lifespan":
            await receive()
            await send({"type": "lifespan.startup.complete"})
            await receive()
            await send({"type": "lifespan.shutdown.complete"})
            return
        calls.append(scope["path"])
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/event-stream")],
            }
        )
        await send(
            {
                "type": "http.response.body",
                "body": b'data: {"response":{"id":"resp_live"}}\n\n',
                "more_body": True,
            }
        )
        while (await receive())["type"] != "http.disconnect":
            pass
        closed.set()

    async with loopback(upstream) as address:
        monkeypatch.setattr("apirouter.providers.openai.ORIGIN", address)
        async with (
            loopback(create_app(setup.root)) as local,
            httpx.AsyncClient(
                trust_env=False, base_url=local, headers=setup.auth(0), timeout=3
            ) as http,
        ):
            async with http.stream("POST", "/v1/responses", json={"stream": True}) as response:
                assert response.status_code == 200
                assert "resp_live" in await response.aiter_lines().__anext__()
                assert setup.db.query("SELECT 1 FROM resource_bindings")
                assert not closed.is_set()
            await asyncio.wait_for(closed.wait(), 3)
    assert calls == ["/v1/responses"]
    assert setup.db.query("SELECT outcome FROM request_logs") == [{"outcome": "interrupted"}]
