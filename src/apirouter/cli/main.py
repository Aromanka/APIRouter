import asyncio
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import typer
from filelock import Timeout
from rich.console import Console
from rich.table import Table

from ..core.config import config_at, config_dir
from ..core.errors import AdminError
from ..core.security import Vault
from ..db.engine import Store, connect, version
from ..services import accounts, keys, usage, users
from ..tasks.sync import sync

app = typer.Typer(no_args_is_help=True, pretty_exceptions_enable=False)
groups = {}
for group in ("keys", "tokens", "accounts", "users", "usage", "requests", "config", "db"):
    groups[group] = typer.Typer(no_args_is_help=True)
    app.add_typer(groups[group], name=group)


def store():
    db = Store(config_at(config_dir()))
    db.check(full=True)
    return db


def show(rows, as_json):
    if isinstance(rows, dict):
        rows = [rows]
    if as_json:
        typer.echo(json.dumps(rows, ensure_ascii=False, default=str))
    elif rows:
        console = Console(markup=False, highlight=False)
        if len(rows[0]) > 7 or len(rows) == 1:
            for row in rows:
                table = Table("Field", "Value")
                for key, value in row.items():
                    table.add_row(key, str(value) if value is not None else "-")
                console.print(table)
        else:
            table = Table(*rows[0].keys())
            for row in rows:
                table.add_row(*(str(v) if v is not None else "-" for v in row.values()))
            console.print(table)
    else:
        typer.echo("No records")


def one(rows):
    if not rows:
        raise AdminError("Record not found")
    return rows


def timestamp(value):
    if value is None:
        return None
    date = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not date.tzinfo:
        raise AdminError("Specify ISO 8601 with time zone")
    return int(date.timestamp())


def user_id(name):
    user = users.read_users(config_dir()).get(name)
    if not user:
        raise AdminError("Unknown user")
    return str(user.id)


def secret_terminal():
    if not sys.stdout.isatty() or not sys.stdin.isatty():
        raise AdminError("Use an interactive terminal for secrets")


@app.command()
def init():
    """Create a new installation using config.yaml. Never replace a master key."""
    root = config_dir()
    cfg = config_at(root)
    if cfg.database.path.exists():
        raise AdminError("Existing database. Use db upgrade")
    if not (root / "users.yaml").exists():
        with (root / "users.yaml").open("x", encoding="utf8") as f:
            f.write("users: {}\n")
    users.read_users(root)
    if not cfg.security.master_key_file.exists():
        Vault.generate(cfg.security.master_key_file)
    Store(cfg).upgrade()
    typer.echo("Initialized")


@app.command("version")
def program_version(json: bool = False):
    show({"version": "0.1.0"}, json)


@app.command()
def status(json: bool = False):
    db = store()
    cfg = config_at(config_dir())
    users.read_users(config_dir())
    show(
        {
            "online": users.online(db),
            "database": "ok",
            "proxy": cfg.proxy.enabled,
            "keys": db.query(
                "SELECT management_status,health_status,count(*) AS n FROM upstream_keys GROUP BY 1,2"
            ),
            "today": usage.summary(db, "today")[0],
        },
        json,
    )


@app.command()
def serve():
    """Run the gateway in the foreground."""
    from ..main import serve as run

    run(config_dir())


def manage_service(ctx: typer.Context):
    """Control the local Stage 2 systemd service."""
    script = Path(__file__).resolve().parents[3] / "deploy" / "stage2.sh"
    if sys.platform != "linux" or not script.is_file():
        raise AdminError("Stage 2 requires a Linux editable installation")
    if config_dir() != (Path.home() / ".local/share/apirouter-stage2/config").resolve():
        raise AdminError("Activate the Stage 2 environment first")
    result = subprocess.run(["bash", str(script), ctx.info_name, sys.prefix], check=False)
    if result.returncode:
        raise typer.Exit(1)


for action in ("start", "stop", "restart"):
    app.command(action)(manage_service)


@groups["config"].command("show")
def settings(json: bool = False):
    cfg = config_at(config_dir())
    show(cfg.model_dump(mode="json", exclude={"proxy": {"url"}}), json)


@groups["config"].command("reload")
def reload_config():
    typer.echo(users.reload_users(config_dir(), store()))


@groups["db"].command("version")
def schema_version(json: bool = False):
    with connect(config_at(config_dir()).database.path, "ro") as db:
        show({"version": version(db)}, json)


@groups["db"].command()
def upgrade():
    Store(config_at(config_dir())).upgrade()


@groups["db"].command()
def backup():
    typer.echo(str(store().backup()))


@groups["db"].command()
def restore(file: Path):
    Store(config_at(config_dir())).restore(file)


@groups["keys"].command("add")
def add_key(name: str | None = None, account: int | None = None, project: int | None = None):
    secret_terminal()
    db = store()
    key = typer.prompt("Upstream Key", hide_input=True)
    with db.transaction(True) as conn:
        if not keys.add_key(conn, db.vault, key.strip(), name, account, project):
            raise AdminError("Duplicate key")


@groups["keys"].command("import")
def import_keys(file: str, json: bool = False):
    db = store()
    if file == "-":
        counts = keys.import_keys(db, sys.stdin)
    else:
        with open(file, encoding="utf-8-sig") as f:
            counts = keys.import_keys(db, f)
    show(counts, json)
    if counts["invalid"]:
        raise typer.Exit(1)


@groups["keys"].command("list")
def key_list(json: bool = False):
    show(keys.list_keys(store()), json)


@groups["keys"].command("show")
def key_info(identifier: int, json: bool = False):
    show(one(keys.list_keys(store(), identifier)), json)


@groups["keys"].command()
def priority(identifier: int, n: int):
    keys.manage(store(), identifier, "priority", n)


def key_action(ctx: typer.Context, identifier: int):
    keys.manage(store(), identifier, ctx.info_name)


for action in ("enable", "disable", "archive", "recover"):
    groups["keys"].command(action)(key_action)


@groups["keys"].command("update")
def key_update(
    identifier: int,
    account: int | None = None,
    project: int | None = None,
    key_ref: str | None = None,
    expires_at: str | None = None,
):
    keys.update_key(store(), identifier, account, project, key_ref, timestamp(expires_at))


@groups["accounts"].command("list")
def account_list(json: bool = False):
    show(accounts.accounts(store()), json)


@groups["accounts"].command("show")
def account_info(identifier: int, json: bool = False):
    show(one(accounts.accounts(store(), identifier)), json)


@groups["accounts"].command("sync")
def sync_accounts(account: int | None = None, date: str | None = None, json: bool = False):
    rows = asyncio.run(sync(store(), config_at(config_dir()), account, date))
    show(one(rows) if account else rows, json)
    if any(row["status"] == "failed" for row in rows):
        raise typer.Exit(1)


def edit_account(
    ctx: typer.Context,
    target: str,
    organization: str | None = None,
    admin_key: bool = False,
    project: str | None = None,
    grant: str | None = None,
    amount: str | None = None,
    expires_at: str | None = None,
    recover: bool = False,
    remove_admin: bool = False,
):
    db = store()
    admin = None
    if admin_key:
        secret_terminal()
        admin = typer.prompt("Admin Key", hide_input=True)
    identifier = None if ctx.info_name == "create" else int(target)
    typer.echo(
        accounts.update(
            db,
            identifier,
            target,
            organization,
            admin,
            project,
            grant,
            amount,
            timestamp(expires_at),
            recover,
            remove_admin,
        )
    )


for action in ("create", "update"):
    groups["accounts"].command(action)(edit_account)


def user_action(ctx: typer.Context, name: str, description: str = ""):
    db = store()
    users.update_user(config_dir(), name, ctx.info_name, description)
    typer.echo(users.reload_users(config_dir(), db))


for action in ("create", "enable", "disable"):
    groups["users"].command(action)(user_action)


@groups["users"].command("provision")
def provision_user(name: str, description: str = "", expires_at: str | None = None):
    """Create a user and print private .env settings. Tokens do not expire by default."""
    secret_terminal()
    if not name.strip() or not name.isprintable():
        raise AdminError("Enter a printable user name")
    url = os.getenv("APIROUTER_PUBLIC_BASE_URL", "").strip().rstrip("/")
    try:
        base = httpx.URL(url)
    except httpx.InvalidURL:
        raise AdminError("Invalid APIROUTER_PUBLIC_BASE_URL") from None
    if (
        base.scheme not in ("http", "https")
        or not base.host
        or base.userinfo
        or base.path != "/v1"
        or base.query
        or base.fragment
        or not url.isprintable()
    ):
        raise AdminError("Set APIROUTER_PUBLIC_BASE_URL to the public gateway URL ending in /v1")
    model = os.getenv("APIROUTER_DEFAULT_MODEL", "gpt-4o-mini")
    if not re.fullmatch(r"[A-Za-z0-9_.:/-]+", model):
        raise AdminError("Invalid APIROUTER_DEFAULT_MODEL")
    try:
        expiry = timestamp(expires_at)
    except ValueError:
        raise AdminError("Specify a valid ISO 8601 expiry with time zone") from None
    if expiry is not None and expiry <= time.time():
        raise AdminError("Expiry must be in the future")
    deadline = (
        "永不过期" if expiry is None else datetime.fromtimestamp(expiry, timezone.utc).isoformat()
    )
    status, token = users.provision(config_dir(), store(), name, description, expiry)
    typer.echo(status, err=True)
    if base.scheme == "http":
        typer.echo("HTTP exposes the Token and request content in transit.", err=True)
    typer.echo(
        f"# APIRouter 用户 {name}\n# 到期时间 {deadline}\n"
        f"ROUTER_BASE_URL={base}\nROUTER_TOKEN={token}\nROUTER_MODEL={model}"
    )


def list_users(name=None):
    db = store()
    counts = {
        r["user_id"]: r["n"]
        for r in db.query(
            """SELECT user_id,count(*) AS n FROM downstream_tokens
          WHERE revoked_at IS NULL AND (expires_at IS NULL OR expires_at>?) GROUP BY user_id""",
            (int(time.time()),),
        )
    }
    return [
        {"name": n, **u.model_dump(mode="json"), "tokens": counts.get(str(u.id), 0)}
        for n, u in users.read_users(config_dir()).items()
        if not name or n == name
    ]


@groups["users"].command("list")
def user_list(json: bool = False):
    show(list_users(), json)


@groups["users"].command("show")
def user_info(name: str, json: bool = False):
    show(one(list_users(name)), json)


@groups["tokens"].command("list")
def token_list(user: str | None = None, json: bool = False):
    owner = user_id(user) if user else None
    show(
        store().query(
            """SELECT id,user_id,name,prefix,created_at,expires_at,revoked_at
                          FROM downstream_tokens WHERE (? IS NULL OR user_id=?)""",
            (owner, owner),
        ),
        json,
    )


@groups["tokens"].command("create")
def create_token(user: str, name: str = typer.Option(...), expires_at: str | None = None):
    """Issue a token for an existing user. Omit --expires-at for no expiration."""
    secret_terminal()
    db = store()
    with users.user_lock(config_dir()):
        owner = user_id(user)
        with db.transaction(True) as conn:
            token = users.issue(conn, db.vault, owner, name, timestamp(expires_at))
    typer.echo(token)


@groups["tokens"].command("revoke")
def revoke(identifier: int):
    store().change(
        "UPDATE downstream_tokens SET revoked_at=? WHERE id=? AND revoked_at IS NULL",
        (int(time.time()), identifier),
    )


def token_action(ctx: typer.Context, identifier: int):
    secret_terminal()
    db = store()
    with db.transaction(ctx.info_name == "rotate") as conn:
        old = users.active_token(conn, identifier)
        if ctx.info_name == "rotate":
            conn.execute(
                "UPDATE downstream_tokens SET revoked_at=? WHERE id=?",
                (int(time.time()), identifier),
            )
            token = users.issue(conn, db.vault, old["user_id"], old["name"], old["expires_at"])
        else:
            token = db.vault.open(old["token_enc"])
    typer.echo(token)


for action in ("rotate", "show"):
    groups["tokens"].command(action)(token_action)


def totals(ctx: typer.Context, json: bool = False):
    show(usage.summary(store(), ctx.info_name), json)


def filtered(ctx: typer.Context, value: str, json: bool = False):
    column = {"user": "user_id", "key": "key_group", "model": "model"}[ctx.info_name]
    if column == "user_id":
        value = user_id(value)
    if column == "key_group":
        value = int(value)
    show(usage.summary(store(), column=column, value=value), json)


for action in ("today", "month", "summary"):
    groups["usage"].command(action)(totals)
for action in ("key", "model", "user"):
    groups["usage"].command(action)(filtered)


@groups["requests"].command("show")
def details(request_id: str, json: bool = False):
    show(
        one(
            store().query(
                "SELECT * FROM request_logs WHERE request_id=? AND created_at>?",
                (request_id, int(time.time()) - 86400),
            )
        ),
        json,
    )


def main():
    try:
        app()
    except AdminError as exc:
        typer.echo(str(exc), err=True)
        raise SystemExit(1)
    except Timeout:
        typer.echo("Service or maintenance lock busy", err=True)
        raise SystemExit(1)
    except Exception as exc:  # noqa: BLE001 - CLI errors must not expose secrets
        typer.echo(
            f"Operation failed ({type(exc).__name__}). Check input, config and database.", err=True
        )
        raise SystemExit(1)
