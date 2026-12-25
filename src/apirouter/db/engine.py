import asyncio
import os
import sqlite3
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, closing, contextmanager, nullcontext
from pathlib import Path

from filelock import FileLock

from ..core.errors import AdminError
from ..core.security import Vault, digest

MIGRATIONS = Path(__file__).parent / "migrations"
VERSION = 1
LONG_TABLES = (
    "accounts",
    "projects",
    "credit_grants",
    "upstream_keys",
    "downstream_tokens",
    "resource_bindings",
    "official_usage",
    "daily_usage",
)


def version(db):
    return db.execute("PRAGMA user_version").fetchone()[0]


def migrate(db, directory=MIGRATIONS, target=VERSION):
    current = version(db)
    if current > target:
        raise AdminError("Database version is newer than this program")
    for number in range(current + 1, target + 1):
        (script,) = directory.glob(f"{number:03}_*.sql")
        try:
            db.executescript(script.read_text(encoding="utf-8"))
            if version(db) != number or db.in_transaction:
                raise AdminError("Invalid migration")
        except Exception:
            db.rollback()
            raise


def check_secrets(db, vault):
    for table, column, fingerprint in (
        ("upstream_keys", "encrypted_key", "key_fingerprint"),
        ("downstream_tokens", "token_enc", "token_hash"),
        ("accounts", "admin_key_enc", "NULL"),
    ):
        for encrypted, expected in db.execute(
            f"SELECT {column},{fingerprint} FROM {table} WHERE {column} IS NOT NULL"
        ):
            raw = vault.open(encrypted)
            if expected is not None and digest(raw) != expected:
                raise AdminError("Credential verification failed")


def schema(db):
    return [
        tuple(row)
        for row in db.execute(
            "SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name"
        )
    ]


def validate_backup(db, vault):
    with closing(sqlite3.connect(":memory:")) as reference:
        migrate(reference)
        if schema(db) != schema(reference):
            raise AdminError("Unexpected backup schema")
    if (
        version(db) != VERSION
        or db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
        or db.execute("PRAGMA foreign_key_check").fetchone()
        or db.execute("SELECT 1 FROM request_logs LIMIT 1").fetchone()
    ):
        raise AdminError("Invalid backup")
    check_secrets(db, vault)


@contextmanager
def connect(path, mode="rw"):
    with closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True, isolation_level=None)
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=5000")
        yield db


@contextmanager
def temporary_db(directory):
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as f:
        path = Path(f.name)
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


class Store:
    def __init__(self, cfg):
        self.path = cfg.database.path
        self.backups = cfg.backup
        self.vault = Vault(cfg.security.master_key_file)
        self.local = threading.local()

    @asynccontextmanager
    async def worker(self):
        """Keep one WAL connection on its owning thread. Each operation has its own transaction."""
        loop = asyncio.get_running_loop()
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="router-sql") as pool:

            async def run(fn, *args):
                return await loop.run_in_executor(pool, fn, *args)

            owner = connect(self.path)

            def start():
                self.local.connection = owner.__enter__()

            await run(start)
            try:
                yield run
            finally:
                await run(owner.__exit__, None, None, None)

    def service_lock(self):
        return FileLock(str(self.path) + ".service.lock", timeout=0)

    def upgrade(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.service_lock(), connect(self.path, "rwc") as db:
            current = version(db)
            if current:
                if current > VERSION:
                    raise AdminError("Unsupported database version")
                check_secrets(db, self.vault)
                if current < VERSION:
                    self.backup()
            if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise AdminError("WAL unavailable")
            migrate(db)

    @contextmanager
    def transaction(self, write=False):
        shared = getattr(self.local, "connection", None)
        if shared is not None and not self.path.is_file():
            raise AdminError("Database missing")
        manager = nullcontext(shared) if shared is not None else connect(self.path)
        with manager as db, db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if version(db) != VERSION:
                raise AdminError("Run db upgrade with the service stopped")
            yield db

    def check(self, full=False):
        self.vault.check()
        with self.transaction() as db:
            if full:
                check_secrets(db, self.vault)
            db.execute("SELECT id FROM upstream_keys LIMIT 1")

    def query(self, sql, params=()):
        with self.transaction() as db:
            return [dict(row) for row in db.execute(sql, params)]

    def change(self, sql, params):
        with self.transaction(True) as db:
            if db.execute(sql, params).rowcount != 1:
                raise AdminError("Record missing or operation not permitted")

    def backup(self):
        root = self.backups.directory
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with FileLock(str(root / ".backup.lock"), timeout=5), temporary_db(root) as temp:
            dest = root / f"apirouter-{time.time_ns()}.db"
            with self.transaction() as src, connect(temp) as out:
                migrate(out)
                with out:
                    out.execute("BEGIN")
                    for table in (*LONG_TABLES, "sqlite_sequence"):
                        if table == "sqlite_sequence":
                            out.execute("DELETE FROM sqlite_sequence")
                        rows = src.execute(f"SELECT * FROM {table}")
                        placeholders = ",".join("?" for _ in rows.description)
                        out.executemany(f"INSERT INTO {table} VALUES ({placeholders})", rows)
                validate_backup(out, self.vault)
            os.replace(temp, dest)
            for old in sorted(root.glob("apirouter-[0-9]*.db"), reverse=True)[
                self.backups.retention_count :
            ]:
                old.unlink()
            return dest

    def restore(self, source):
        if source.resolve() == self.path:
            raise AdminError("Use a separate backup")
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.service_lock(), temporary_db(self.path.parent) as temp:
            with connect(source, "ro") as src, connect(temp) as out:
                validate_backup(src, self.vault)
                src.backup(out)
                validate_backup(out, self.vault)
                out.execute("PRAGMA journal_mode=WAL")
            if self.path.exists():
                with connect(self.path) as db:
                    if db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
                        raise AdminError("Database is busy")
            if any(
                Path(str(self.path) + suffix).exists() for suffix in ("-shm", "-wal", "-journal")
            ):
                raise AdminError("Existing SQLite sidecars require offline inspection")
            os.replace(temp, self.path)
