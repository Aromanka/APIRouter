import socket
from types import SimpleNamespace

import httpx
import pytest

from apirouter.core.config import config_at
from apirouter.core.security import Vault
from apirouter.db.engine import Store
from apirouter.main import create_app
from apirouter.services.keys import import_keys
from apirouter.services.users import issue, read_users, update_user


def pytest_addoption(parser):
    parser.addoption("--run-live", action="store_true")
    parser.addoption(
        "--live-key-stdin", action="store_true", help="Read the live test key from a pipe"
    )
    parser.addoption("--live-proxy-config", help="Use only the proxy from this config directory")


@pytest.fixture(autouse=True)
def offline(request, monkeypatch):
    if request.node.get_closest_marker("live"):
        if request.config.getoption("--run-live") and request.config.getoption("-m") == "live":
            return
        pytest.skip("Use -m live --run-live")
    connect = socket.socket.connect

    def local_only(sock, address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1"):
            raise AssertionError("External connections disabled")
        return connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", local_only)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    root = tmp_path / "config"
    root.mkdir()
    monkeypatch.setenv("APIROUTER_CONFIG_DIR", str(root))
    (root / "config.yaml").write_text("proxy: {enabled: false}\n", encoding="utf8")
    (root / "users.yaml").write_text("# team\nusers: {}\n", encoding="utf8")
    cfg = config_at(root)
    Vault.generate(cfg.security.master_key_file)
    db = Store(cfg)
    db.upgrade()
    update_user(root, "alice", "create")
    update_user(root, "bob", "create")
    ids = {n: str(u.id) for n, u in read_users(root).items()}
    with db.transaction(True) as conn:
        tokens = [
            issue(conn, db.vault, ids[name], str(i))
            for i, name in enumerate(("alice", "alice", "bob"))
        ]
    keys = ["sk-test-first-000000", "sk-test-second-0000"]
    import_keys(db, keys)
    return SimpleNamespace(
        root=root,
        cfg=cfg,
        db=db,
        tokens=tokens,
        keys=keys,
        ids=ids,
        auth=lambda n: {"Authorization": "Bearer " + tokens[n]},
    )


@pytest.fixture
async def gateway(setup):
    setup.calls = []
    setup.respond = lambda req: httpx.Response(200, json={"data": []})

    async def handler(req):
        setup.calls.append(req)
        return setup.respond(req)

    app = setup.app = create_app(setup.root, httpx.MockTransport(handler))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://localhost", headers=setup.auth(0)
        ) as client,
    ):
        setup.client = client
        yield setup
