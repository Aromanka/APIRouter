"""Exercise a real CONNECT denial with fake credentials, entirely on loopback."""

import asyncio

import httpx
import pytest
from test_live import configure_proxy, error_category

from apirouter.main import create_app


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (
            b'{"error":{"code":"unsupported_country_region_territory","message":"PRIVATE"}}',
            "unsupported_country_region_territory",
        ),
        (b'{"error":{"message":"Missing scopes: PRIVATE"}}', "permission_denied"),
        (b'{"error":{"code":"PRIVATE","message":"PRIVATE"}}', "other_json_denial"),
        (b"<html>PRIVATE</html>", "html_denial"),
        (b"PRIVATE", "non_json_denial"),
    ],
)
def test_error_category(body, expected):
    assert error_category(body) == expected


async def test_proxy_isolation(setup, tmp_path):
    seen = []

    async def deny(reader, writer):
        try:
            seen.append(await reader.readuntil(b"\r\n\r\n"))
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    proxy = await asyncio.start_server(deny, "127.0.0.1", 0)
    async with proxy:
        port = proxy.sockets[0].getsockname()[1]
        (tmp_path / "config.yaml").write_text(
            f"proxy: {{enabled: true, url: 'http://127.0.0.1:{port}'}}\n", encoding="utf8"
        )
        configure_proxy(setup.root, tmp_path)
        app = create_app(setup.root)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app),
                base_url="http://localhost",
                headers=setup.auth(0),
            ) as http,
        ):
            assert (await http.get("/v1/models")).status_code == 502
    (handshake,) = seen
    assert handshake.startswith(b"CONNECT api.openai.com:443 HTTP/1.1")
    assert b"authorization:" not in handshake.lower()
    assert all(k.encode() not in handshake for k in setup.keys + setup.tokens)
    assert setup.db.query("SELECT health_status FROM upstream_keys WHERE id=1") == [
        {"health_status": "unknown"}
    ]


@pytest.mark.parametrize(
    "settings",
    ["enabled: false", "url: http://example.invalid:7890", "url: http://user:pass@127.0.0.1:7890"],
)
def test_live_proxy_guard(setup, tmp_path, settings):
    (tmp_path / "config.yaml").write_text(f"proxy: {{{settings}}}\n", encoding="utf8")
    with pytest.raises(pytest.fail.Exception):
        configure_proxy(setup.root, tmp_path)
