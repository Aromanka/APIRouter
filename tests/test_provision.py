import asyncio
import io
import time
from datetime import datetime, timezone

import pytest
from dotenv import dotenv_values
from typer.testing import CliRunner

from apirouter.cli.main import app
from apirouter.core.errors import AdminError, Rejected
from apirouter.services import users


def run(*args):
    return CliRunner().invoke(app, ["users", "provision", *args])


@pytest.fixture
def terminal(monkeypatch):
    monkeypatch.setattr("apirouter.cli.main.secret_terminal", lambda: None)
    monkeypatch.setenv("APIROUTER_PUBLIC_BASE_URL", "http://192.0.2.1/v1/")
    monkeypatch.setenv("APIROUTER_DEFAULT_MODEL", "test-model")


async def test_provision_live_reload(gateway, terminal):
    result = await asyncio.to_thread(run, "zhangsan", "--description", "实验组")
    assert result.exit_code == 0
    assert "Users reloaded" in result.stderr
    assert "# 到期时间 永不过期" in result.stdout
    config = dotenv_values(stream=io.StringIO(result.stdout))
    assert config["ROUTER_BASE_URL"] == "http://192.0.2.1/v1"
    assert config["ROUTER_MODEL"] == "test-model"
    token = config["ROUTER_TOKEN"]
    assert token.startswith("rt-") and result.output.count(token) == 1
    user = users.read_users(gateway.root)["zhangsan"]
    assert user.description == "实验组"
    (row,) = gateway.db.query(
        "SELECT name, expires_at FROM downstream_tokens WHERE user_id=?", (str(user.id),)
    )
    assert row["name"] == "default"
    assert row["expires_at"] is None
    response = await gateway.client.get("/v1/models", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert len(gateway.calls) == 1


def test_default_token_stays_valid_until_revoked(setup, terminal):
    result = run("long-term")
    assert result.exit_code == 0
    token = dotenv_values(stream=io.StringIO(result.stdout))["ROUTER_TOKEN"]
    snapshot = users.Snapshot(setup.root)
    future = int(time.time()) + 10 * 365 * 86400
    with setup.db.transaction() as db:
        owner, identifier = users.authenticate(db, snapshot, token, future)
    assert owner == str(users.read_users(setup.root)["long-term"].id)
    revoked = CliRunner().invoke(app, ["tokens", "revoke", str(identifier)])
    assert revoked.exit_code == 0
    with setup.db.transaction() as db, pytest.raises(Rejected) as exc:
        users.authenticate(db, snapshot, token, future)
    assert exc.value.status == 401


def test_provision_offline_and_duplicate(setup, terminal):
    result = run("zhangsan", "--expires-at", "2099-01-01T08:00:00+08:00")
    assert result.exit_code == 0
    assert "Offline" in result.stderr
    assert "2099-01-01T00:00:00+00:00" in result.stdout
    assert "永不过期" not in result.stdout
    owner = str(users.read_users(setup.root)["zhangsan"].id)
    (row,) = setup.db.query("SELECT expires_at FROM downstream_tokens WHERE user_id=?", (owner,))
    assert row["expires_at"] == datetime(2099, 1, 1, tzinfo=timezone.utc).timestamp()
    assert "# team" in (setup.root / "users.yaml").read_text()
    original = users.read_users(setup.root)
    again = run("zhangsan")
    assert isinstance(again.exception, AdminError)
    assert "ROUTER_TOKEN" not in again.output
    assert users.read_users(setup.root) == original
    assert len(setup.db.query("SELECT id FROM downstream_tokens")) == 4


def test_no_secrets_in_redirected_output(setup, monkeypatch):
    monkeypatch.setenv("APIROUTER_PUBLIC_BASE_URL", "https://example.com/v1")
    result = run("no-tty")
    assert isinstance(result.exception, AdminError)
    assert "interactive terminal" in str(result.exception)
    assert "no-tty" not in users.read_users(setup.root)


@pytest.mark.parametrize("failure", ["url", "expired", "reload", "issue"])
def test_no_partial_account_on_failure(setup, terminal, monkeypatch, failure):
    def reject(*args):
        raise AdminError("Rejected")

    args = []
    if failure == "url":
        monkeypatch.setenv("APIROUTER_PUBLIC_BASE_URL", "http://user:pass@example.com/v1")
    elif failure == "expired":
        args = ["--expires-at", "2000-01-01T00:00:00Z"]
    elif failure == "reload":
        monkeypatch.setattr(users, "reload_users", reject)
    else:
        issue = users.issue

        def fail_after_insert(*args):
            issue(*args)
            reject()

        monkeypatch.setattr(users, "issue", fail_after_insert)
    path = setup.root / "users.yaml"
    original = path.read_bytes()
    result = run("new-user", *args)
    assert isinstance(result.exception, AdminError)
    assert "ROUTER_TOKEN" not in result.output
    assert path.read_bytes() == original
    assert len(setup.db.query("SELECT id FROM downstream_tokens")) == 3
