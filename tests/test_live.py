"""Opt-in, single GET. No inference or real credentials in fixtures or disk databases."""

import json
import sys
from pathlib import Path

import httpx
import pytest
from dotenv import dotenv_values

from apirouter.core.config import config_at
from apirouter.main import create_app


def error_category(body: bytes) -> str:
    """Only emit fixed categories, never include arbitrary upstream text or identifiers."""
    try:
        obj = json.loads(body)
    except (ValueError, RecursionError):
        head = body[:65536].lower()
        if b"cf-chl-" in head or b"cloudflare" in head:
            return "edge_html_denial"
        return "html_denial" if b"<html" in head else "non_json_denial"
    error = obj.get("error", obj) if isinstance(obj, dict) else {}
    if not isinstance(error, dict):
        return "other_json_denial"
    values = (error.get("type"), error.get("code"))
    message = str(error.get("message", "")).lower()
    if (
        "unsupported_country_region_territory" in values
        or "country, region, or territory not supported" in message
    ):
        return "unsupported_country_region_territory"
    if "ip_not_allowed" in values or "ip allowlist" in message:
        return "ip_not_allowed"
    if "invalid_api_key" in values or "incorrect api key" in message:
        return "invalid_api_key"
    if "insufficient_quota" in values:
        return "insufficient_quota"
    if "account_deactivated" in values or "organization_deactivated" in values:
        return "account_disabled"
    if (
        "missing scopes" in message
        or "insufficient permissions" in message
        or "permission_denied" in values
    ):
        return "permission_denied"
    return "other_json_denial"


def configure_proxy(root, directory):
    if not directory:
        return
    proxy = config_at(Path(directory).resolve()).proxy
    if not proxy.enabled:
        pytest.fail("The selected proxy is disabled", pytrace=False)
    # Copy only a loopback proxy. Never copy a proxy password to a temporary file.
    url = httpx.URL(proxy.url)
    if url.host not in {"127.0.0.1", "::1", "localhost"} or url.userinfo:
        pytest.fail("Expected an unauthenticated loopback proxy", pytrace=False)
    (root / "config.yaml").write_text(
        json.dumps(
            {"proxy": proxy.model_dump(), "sync": {"enabled": False}, "backup": {"enabled": False}}
        ),
        encoding="utf8",
    )


def read_key(from_pipe):
    if from_pipe:
        if sys.stdin.isatty():
            pytest.fail("Use a pipe and pytest -s", pytrace=False)
        print("APIRouter ready for one model-list check", flush=True)
        return sys.stdin.readline().strip()
    return (
        dotenv_values(Path(__file__).resolve().parents[1] / ".env", interpolate=False).get(
            "OPENAI_API_KEY"
        )
        or ""
    ).strip()


@pytest.mark.live
async def test_official_models(setup, monkeypatch, request):
    directory = request.config.getoption("--live-proxy-config")
    from_pipe = request.config.getoption("--live-key-stdin")
    if from_pipe and not directory:
        pytest.fail("Pipe mode requires --live-proxy-config", pytrace=False)
    configure_proxy(setup.root, directory)
    app = create_app(setup.root)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://localhost", headers=setup.auth(0)
        ) as client,
    ):
        attempts = 0

        async def guard(outbound):
            nonlocal attempts
            if (
                attempts
                or outbound.method != "GET"
                or str(outbound.url) != "https://api.openai.com/v1/models"
            ):
                raise RuntimeError("Blocked unexpected live request")
            attempts += 1

        async def report(upstream):
            print(f"Official HTTP {upstream.status_code}", flush=True)
            if upstream.is_error:
                print("Category", error_category(await upstream.aread()), flush=True)

        app.state.client.event_hooks = {"request": [guard], "response": [report]}
        secret = read_key(from_pipe)
        if not secret:
            pytest.fail("Missing OPENAI_API_KEY", pytrace=False)
        monkeypatch.setattr(app.state.store.vault, "open", lambda encrypted: secret)
        response = await client.get("/v1/models")
        if response.status_code != 200:
            pytest.fail(f"Gateway HTTP {response.status_code}", pytrace=False)
        data = response.json().get("data")
        if not isinstance(data, list):
            pytest.fail("Invalid model list", pytrace=False)
        print(f"GET /v1/models HTTP 200, models: {len(data)}")
