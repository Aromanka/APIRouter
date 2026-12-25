"""One opt-in, credential-isolated GET through the gateway. Never send inference."""

from pathlib import Path

import httpx
import pytest
from dotenv import dotenv_values

from apirouter.main import create_app


@pytest.mark.live
async def test_official_models(setup, monkeypatch):
    secret = dotenv_values(Path(__file__).resolve().parents[1] / ".env", interpolate=False).get(
        "OPENAI_API_KEY"
    )
    if not secret:
        pytest.fail("Missing OPENAI_API_KEY", pytrace=False)
    # Substitute the one selected credential in memory. Do not persist a real key.
    app = create_app(setup.root)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://localhost", headers=setup.auth(0)
        ) as client,
    ):
        monkeypatch.setattr(app.state.store.vault, "open", lambda encrypted: secret.strip())
        response = await client.get("/v1/models")
        if response.status_code != 200:
            pytest.fail(f"Gateway HTTP {response.status_code}", pytrace=False)
        data = response.json().get("data")
        if not isinstance(data, list):
            pytest.fail("Invalid model list", pytrace=False)
        print(f"GET /v1/models HTTP 200, models: {len(data)}")
