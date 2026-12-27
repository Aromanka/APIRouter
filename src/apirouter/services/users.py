import io
import signal
import time
from contextlib import contextmanager
from uuid import uuid4

from filelock import FileLock, Timeout
from ruamel.yaml import YAML

from ..core.config import Users, atomic_write, parse_yaml
from ..core.errors import AdminError, Rejected
from ..core.security import digest, new_token


def read_users(root):
    return Users.model_validate(parse_yaml((root / "users.yaml").read_bytes())).users


def user_lock(root):
    return FileLock(str(root / "users.yaml.lock"), timeout=5)


@contextmanager
def _user_change(root, name, action, description):
    path = root / "users.yaml"
    with user_lock(root):
        data = path.read_bytes()
        Users.model_validate(parse_yaml(data))
        yaml = YAML()
        yaml.preserve_quotes = True
        doc = yaml.load(data)
        users = doc["users"]
        if action == "create":
            if name in users:
                raise AdminError("User already exists")
            users[name] = {"id": str(uuid4()), "enabled": True, "description": description}
        elif name in users:
            users[name]["enabled"] = action == "enable"
        else:
            raise AdminError("Unknown user")
        buf = io.StringIO()
        yaml.dump(doc, buf)
        output = buf.getvalue().encode()
        validated = Users.model_validate(parse_yaml(output))
        atomic_write(path, output)
        try:
            yield str(validated.users[name].id)
        except BaseException:
            # Restore the exact file, including comments, before releasing the writer lock.
            atomic_write(path, data)
            # The service may already have seen the temporary user.
            with FileLock(str(root / ".reload.lock"), timeout=5):
                atomic_write(root / ".reload", uuid4().hex.encode())
            raise


def update_user(root, name, action, description=""):
    with _user_change(root, name, action, description) as owner:
        return owner


def provision(root, store, name, description, expires):
    with _user_change(root, name, "create", description) as owner:
        # Never hold a SQLite write transaction while waiting for the service.
        status = reload_users(root, store)
        with store.transaction(True) as db:
            token = issue(db, store.vault, owner, "default", expires)
    return status, token


class Snapshot:
    def __init__(self, root):
        self.root = root
        self.marker = root / ".reload"
        self.loaded = self.marker.read_bytes() if self.marker.exists() else b""
        self.refresh()

    def refresh(self):
        self.enabled = {str(u.id): u.enabled for u in read_users(self.root).values()}

    def poll(self, force=False):
        marker = self.marker.read_bytes() if self.marker.exists() else b""
        if not force and marker == self.loaded:
            return
        try:
            self.refresh()
            status = b" ok"
        except Exception:  # noqa: BLE001 - retain the last valid snapshot
            status = b" failed"
        atomic_write(self.root / ".reload.result", marker + status)
        self.loaded = marker
        return status == b" ok"

    def install_signal(self, loop):
        if hasattr(signal, "SIGHUP"):
            loop.add_signal_handler(signal.SIGHUP, self.poll, True)


def online(store):
    try:
        with store.service_lock():
            return False
    except Timeout:
        return True


def reload_users(root, store):
    read_users(root)
    with FileLock(str(root / ".reload.lock"), timeout=5):
        if not online(store):
            return "Offline. Changes take effect at next start."
        marker = uuid4().hex.encode()
        atomic_write(root / ".reload", marker)
        result = root / ".reload.result"
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            data = result.read_bytes() if result.exists() else b""
            if data == marker + b" ok":
                return "Users reloaded"
            if data == marker + b" failed":
                raise AdminError("Reload rejected")
            time.sleep(0.05)
        raise AdminError("Reload not confirmed")


def issue(db, vault, user, name, expires=None):
    now = int(time.time())
    if expires is not None and expires <= now:
        raise AdminError("Expiry must be in the future")
    token = new_token()
    db.execute(
        """INSERT INTO downstream_tokens(user_id,name,prefix,token_hash,token_enc,created_at,expires_at)
               VALUES(?,?,?,?,?,?,?)""",
        (user, name, token[:10], digest(token), vault.seal(token), now, expires),
    )
    return token


def active_token(db, identifier):
    row = db.execute(
        """SELECT * FROM downstream_tokens WHERE id=? AND revoked_at IS NULL
                   AND (expires_at IS NULL OR expires_at>?)""",
        (identifier, int(time.time())),
    ).fetchone()
    if not row:
        raise AdminError("No active token")
    return row


def authenticate(db, snapshot, token, now):
    row = db.execute(
        """SELECT id,user_id FROM downstream_tokens WHERE token_hash=? AND revoked_at IS NULL
            AND (expires_at IS NULL OR expires_at>?)""",
        (digest(token), now),
    ).fetchone()
    if not row or row["user_id"] not in snapshot.enabled:
        raise Rejected(401, "invalid_token")
    if not snapshot.enabled[row["user_id"]]:
        raise Rejected(403, "user_disabled")
    return row["user_id"], row["id"]
