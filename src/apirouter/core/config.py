import os
import tempfile
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import (
    AnyUrl,
    BaseModel,
    ConfigDict,
    Field,
    PositiveFloat,
    PositiveInt,
    StrictBool,
    TypeAdapter,
    field_validator,
    model_validator,
)
from ruamel.yaml import YAML
from ruamel.yaml.constructor import SafeConstructor


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, allow_inf_nan=False)


class Server(Strict):
    host: Literal["127.0.0.1", "::1"] = "127.0.0.1"
    port: int = Field(8000, ge=1, le=65535)
    shutdown_grace_seconds: PositiveInt = 60
    max_body_bytes: PositiveInt = 64 * 1024 * 1024


class Database(Strict):
    path: Path = Path("../data/apirouter.db")


class Security(Strict):
    master_key_file: Path = Path("../secrets/master.key")


class Proxy(Strict):
    enabled: StrictBool = True
    url: str | None = Field(None, repr=False)

    @model_validator(mode="after")
    def validate_url(self):
        if self.enabled or self.url is not None:
            url = TypeAdapter(AnyUrl).validate_python(self.url)
            if (
                url.scheme not in {"http", "socks5"}
                or not url.host
                or not url.port
                or url.query
                or url.fragment
                or url.path not in ("", "/", None)
            ):
                raise ValueError("Invalid proxy configuration")
        return self


class Routing(Strict):
    strategy: Literal["sequential"] = "sequential"


class Timeouts(Strict):
    connect: PositiveFloat = 15
    read: PositiveFloat = 600
    write: PositiveFloat = 120
    pool: PositiveFloat = 30


class HTTP(Strict):
    timeout: Timeouts = Timeouts()
    max_connections: PositiveInt = 150
    max_keepalive_connections: PositiveInt = 30
    keepalive_expiry: PositiveFloat = 30

    @model_validator(mode="after")
    def limits(self):
        if self.max_keepalive_connections > self.max_connections:
            raise ValueError("Invalid pool size")
        return self


class Schedule(Strict):
    enabled: StrictBool = True
    interval_hours: PositiveInt = 24


class Backup(Schedule):
    directory: Path = Path("../data/backups")
    retention_count: PositiveInt = 3


class Storage(Strict):
    request_retention_hours: Literal[24] = 24
    cleanup_interval_minutes: PositiveInt = 10
    daily_summary_retention_days: Literal[365] = 365


class Logging(Strict):
    level: Literal["INFO", "WARNING", "ERROR"] = "INFO"


class Config(Strict):
    server: Server = Server()
    database: Database = Database()
    security: Security = Security()
    proxy: Proxy
    routing: Routing = Routing()
    http: HTTP = HTTP()
    sync: Schedule = Schedule()
    storage: Storage = Storage()
    backup: Backup = Backup()
    logging: Logging = Logging()


class User(Strict):
    id: UUID
    enabled: StrictBool
    description: str = ""


class Users(Strict):
    users: dict[str, User]

    @field_validator("users")
    @classmethod
    def unique_ids(cls, users):
        if len({u.id for u in users.values()}) != len(users) or any(
            not name.strip() for name in users
        ):
            raise ValueError("Invalid user name or duplicate UUID")
        return users


def parse_yaml(data):
    loader = YAML(typ="safe", pure=True)
    loader.Constructor = SafeConstructor
    return loader.load(data)


def config_dir():
    return Path(os.getenv("APIROUTER_CONFIG_DIR", "config")).resolve()


def config_at(root: Path) -> Config:
    cfg = Config.model_validate(parse_yaml((root / "config.yaml").read_bytes()))
    cfg.database.path = (root / cfg.database.path).resolve()
    cfg.security.master_key_file = (root / cfg.security.master_key_file).resolve()
    cfg.backup.directory = (root / cfg.backup.directory).resolve()
    if cfg.database.path == cfg.security.master_key_file:
        raise ValueError("Conflicting paths")
    return cfg


def atomic_write(path: Path, data: bytes):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            if path.exists():
                tmp.chmod(path.stat().st_mode & 0o777)
            os.replace(tmp, path)
        finally:
            f.close()
            tmp.unlink(missing_ok=True)
