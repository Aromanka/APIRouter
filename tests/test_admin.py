import json
import sqlite3
import time
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from cryptography.fernet import Fernet, InvalidToken
from ruamel.yaml.error import YAMLError
from typer.testing import CliRunner

from apirouter.cli.main import app
from apirouter.core.config import Config, parse_yaml
from apirouter.core.errors import AdminError
from apirouter.db.engine import Store, connect, migrate
from apirouter.services import keys, usage
from apirouter.tasks.sync import sync


@pytest.mark.parametrize("action", ["start", "stop", "restart"])
def test_stage2_commands(action, monkeypatch, tmp_path):
    runner = CliRunner()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("APIROUTER_CONFIG_DIR", str(tmp_path / "other"))
    with patch("apirouter.cli.main.sys") as runtime, patch("subprocess.run") as run:
        runtime.platform = "linux"
        runtime.prefix = str(tmp_path / "ml_env")
        result = runner.invoke(app, [action])
        assert isinstance(result.exception, AdminError)
        run.assert_not_called()

        root = tmp_path / ".local/share/apirouter-stage2/config"
        monkeypatch.setenv("APIROUTER_CONFIG_DIR", str(root))
        run.return_value.returncode = 0
        assert runner.invoke(app, [action]).exit_code == 0
        script = Path(__file__).resolve().parents[1] / "deploy/stage2.sh"
        run.assert_called_once_with(["bash", str(script), action, runtime.prefix], check=False)
        run.return_value.returncode = 1
        assert runner.invoke(app, [action]).exit_code == 1


@pytest.mark.parametrize(
    "yaml",
    [
        "proxy: {enabled: true}",
        "proxy: {url: ftp://bad}",
        "proxy: {enabled: false, unknown: 11}",
        "proxy: {enabled: false, enabled: true}",
        "proxy: !!python/object:foo {}",
    ],
)
def test_config(yaml):
    with pytest.raises((ValueError, YAMLError)):
        Config.model_validate(parse_yaml(yaml))


def test_migration_rollback(tmp_path):
    (tmp_path / "001_broken.sql").write_text(
        "BEGIN; CREATE TABLE bad(id); SELECT * FROM missing; COMMIT;"
    )
    with sqlite3.connect(":memory:") as db:
        with pytest.raises(sqlite3.Error):
            migrate(db, tmp_path)
        assert not db.execute("SELECT * FROM sqlite_master").fetchall()
        db.execute("PRAGMA user_version=2")
        with pytest.raises(AdminError):
            migrate(db)


def test_backup_and_restore(setup):
    g = setup
    db = g.db
    keys.manage(db, 1, "disable")
    usage.finish(db, usage.Call("/v1/models", g.ids["alice"], 1, usage={"total_tokens": 12}))
    path = db.backup()
    with connect(path, "ro") as backup:
        assert backup.execute("SELECT count(*) FROM request_logs").fetchone()[0] == 0
        assert (
            backup.execute(
                "SELECT count(*) FROM sqlite_master WHERE type='table' AND name!='sqlite_sequence'"
            ).fetchone()[0]
            == 9
        )
    keys.manage(db, 1, "enable")
    original = g.cfg.security.master_key_file.read_bytes()
    g.cfg.security.master_key_file.write_bytes(Fernet.generate_key())
    with pytest.raises(InvalidToken):
        Store(g.cfg).restore(path)
    g.cfg.security.master_key_file.write_bytes(original)
    bad = g.root / "corrupt"
    bad.write_bytes(b"garbage")
    with pytest.raises(sqlite3.DatabaseError):
        db.restore(bad)
    assert keys.list_keys(db, 1)[0]["management_status"] == "enabled"
    db.restore(path)
    db.check(True)
    assert not db.query("SELECT * FROM request_logs")
    assert keys.list_keys(db, 1)[0]["management_status"] == "disabled"
    assert usage.summary(db)[0]["total_tokens"] == 12


def test_retention(setup, monkeypatch):
    now = 1800000000
    monkeypatch.setattr(time, "time", lambda: now)
    for age in (86399, 86400, 86401):
        usage.finish(setup.db, usage.Call("/v1/models", setup.ids["alice"], 1, start=now - age))
    usage.cleanup(setup.db)
    assert len(setup.db.query("SELECT * FROM request_logs")) == 1
    assert usage.summary(setup.db)[0]["requests"] == 3
    monkeypatch.setattr(time, "time", lambda: now + 2)
    usage.cleanup(setup.db)
    assert not setup.db.query("SELECT * FROM request_logs")


def test_cli(setup, monkeypatch):
    runner = CliRunner()

    def run(*args, code=0, stdin=None):
        result = runner.invoke(app, list(args), input=stdin)
        assert result.exit_code == code, (result.output, repr(result.exception))
        return result.output.strip()

    value = "sk-test-offline-12345"
    counts = run("keys", "import", "-", "--json", code=1, stdin=f"{value}\n\nbad\n{value}\n")
    assert json.loads(counts) == [{"added": 1, "duplicate": 1, "invalid": 1}]
    file = setup.root / "input.txt"
    file.write_text(value)
    assert "duplicate" in run("keys", "import", str(file), "--json")
    run(
        "accounts",
        "create",
        "team",
        "--organization",
        "org-test",
        "--project",
        "proj-a",
        "--grant",
        "A",
        "--amount",
        "8.50",
    )
    run("keys", "update", "3", "--account", "1", "--project", "1", "--key-ref", "key_1")
    run("keys", "priority", "1", "50")
    for action in ("disable", "enable", "recover", "archive"):
        run("keys", action, "3")
    run("users", "create", "alice2")
    run("users", "disable", "alice2")
    assert "# team" in (setup.root / "users.yaml").read_text()
    run("users", "enable", "alice2")
    run("config", "reload")
    monkeypatch.setattr("apirouter.cli.main.secret_terminal", lambda: None)
    raw = run("tokens", "create", "alice2", "--name", "test")
    assert raw.startswith("rt-") and run("tokens", "show", "4") == raw
    assert run("tokens", "rotate", "4") != raw
    run("tokens", "revoke", "5")
    for command in (
        "keys list",
        "keys show 1",
        "users list",
        "users show alice",
        "accounts list",
        "accounts show 1",
        "tokens list",
        "config show",
        "version",
        "status",
        "usage summary",
        "usage today",
        "usage month",
        "usage user alice",
        "usage key 1",
        "usage model abc",
        "db version",
    ):
        result = run(*command.split(), "--json")
        assert json.loads(result) and raw not in result and value not in result


async def test_reports(setup):
    db = setup.db
    with db.transaction(True) as conn:
        for i, key in enumerate((None, db.vault.seal("admin"))):
            conn.execute(
                "INSERT INTO accounts(provider,name,admin_key_enc,created_at,updated_at) VALUES('openai',?,?,1,1)",
                (str(i), key),
            )
    seen = []

    def report(request):
        assert request.headers["authorization"] == "Bearer admin"
        seen.append(request.url.path)
        params = request.url.params
        more = "page" not in params
        return httpx.Response(
            200,
            json={
                "has_more": more,
                "next_page": "next",
                "data": [
                    {
                        "start_time": int(params["start_time"]),
                        "end_time": int(params["end_time"]),
                        "results": [{"project_id": "a" if more else "b", "usage": 42}],
                    }
                ],
            },
        )

    for _ in range(2):
        rows = await sync(db, setup.cfg, transport=httpx.MockTransport(report))
        assert [r["status"] for r in rows] == ["skipped", "ok"]
    assert len(seen) == 24
    saved = db.query("SELECT * FROM official_usage")
    assert len(saved) == 12
    rows = await sync(db, setup.cfg, transport=httpx.MockTransport(lambda req: httpx.Response(500)))
    assert rows[1]["status"] == "failed" and db.query("SELECT * FROM official_usage") == saved


async def test_unavailable_proxy(setup, monkeypatch):
    from apirouter.transport.client import client

    cfg = setup.cfg
    cfg.proxy.enabled = True
    cfg.proxy.url = "http://127.0.0.1:1"
    attempts = []

    async def down(*args, **kwargs):
        attempts.append((kwargs["remote_host"], kwargs["remote_port"]))
        raise OSError

    monkeypatch.setattr("anyio.connect_tcp", down)
    async with client(cfg) as http:
        with pytest.raises(httpx.ConnectError):
            await http.get("https://api.openai.com/v1/models")
    assert attempts == [("127.0.0.1", 1)]
