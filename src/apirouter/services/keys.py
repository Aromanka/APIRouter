import json
import re
import time

from ..core.errors import AdminError
from ..core.security import digest

KEY_COLUMNS = """id,name,account_id,project_id,key_ref,priority,management_status,health_status,
               verified,expires_at,cooldown_until,last_used_at,last_success_at,last_error_code,restrictions_json"""


def check_key(value):
    return re.fullmatch(r"sk-[a-zA-Z0-9._-]{12,}", value) and not value.startswith("sk-admin-")


def add_key(db, vault, value, name=None, account=None, project=None):
    if not check_key(value):
        raise AdminError("Invalid business key format")
    fingerprint = digest(value)
    if db.execute("SELECT 1 FROM upstream_keys WHERE key_fingerprint=?", (fingerprint,)).fetchone():
        return False
    if not name:
        number = db.execute("SELECT coalesce(max(id),0)+1 FROM upstream_keys").fetchone()[0]
        name = f"openai-{number:03}"
        while db.execute("SELECT 1 FROM upstream_keys WHERE name=?", (name,)).fetchone():
            number += 1
            name = f"openai-{number:03}"
    now = int(time.time())
    db.execute(
        """INSERT INTO upstream_keys(provider,name,account_id,project_id,encrypted_key,
        key_fingerprint,created_at,updated_at) VALUES('openai',?,?,?,?,?,?,?)""",
        (name, account, project, vault.seal(value), fingerprint, now, now),
    )
    return True


def import_keys(store, lines):
    counts = {"added": 0, "duplicate": 0, "invalid": 0}
    with store.transaction(True) as db:
        for line in lines:
            key = line.strip()
            if key:
                if not check_key(key):
                    counts["invalid"] += 1
                elif add_key(db, store.vault, key):
                    counts["added"] += 1
                else:
                    counts["duplicate"] += 1
    return counts


def manage(store, identifier, action, priority=None):
    changes = {
        "disable": "management_status='disabled'",
        "enable": "management_status='enabled'",
        "archive": "management_status='archived'",
        "priority": "priority=?",
        "recover": """health_status='unknown',verified=0,cooldown_until=NULL,restrictions_json='{}'""",
    }
    extra = " AND health_status NOT IN ('invalid','expired')" if action == "recover" else ""
    params = (int(time.time()), identifier)
    if action == "priority":
        params = (priority, *params)
    store.change(
        f"""UPDATE upstream_keys SET {changes[action]},state_version=state_version+1,
                 updated_at=? WHERE id=? AND management_status!='archived' {extra}""",
        params,
    )


def update_key(store, identifier, account, project, ref, expires):
    store.change(
        """UPDATE upstream_keys SET account_id=coalesce(?,account_id),project_id=coalesce(?,project_id),
        key_ref=coalesce(?,key_ref), expires_at=coalesce(?,expires_at),state_version=state_version+1,
        updated_at=? WHERE id=? AND (account_id IS NULL OR ? IS NULL OR account_id=?)
        AND (project_id IS NULL OR ? IS NULL OR project_id=?)""",
        (
            account,
            project,
            ref,
            expires,
            int(time.time()),
            identifier,
            account,
            account,
            project,
            project,
        ),
    )


def list_keys(store, identifier=None):
    now = int(time.time())
    rows = store.query(
        "SELECT "
        + KEY_COLUMNS
        + """, EXISTS(SELECT 1 FROM accounts WHERE accounts.id=upstream_keys.account_id
              AND blocked_reason IS NOT NULL AND (blocked_until IS NULL OR blocked_until>?))
            OR EXISTS(SELECT 1 FROM projects WHERE projects.id=upstream_keys.project_id
              AND blocked_reason IS NOT NULL AND (blocked_until IS NULL OR blocked_until>?)) AS parent_blocked
            FROM upstream_keys WHERE (? IS NULL OR id=?) ORDER BY priority DESC,id""",
        (now, now, identifier, identifier),
    )
    for row in rows:
        row["verified"] = bool(row["verified"])
        if row["expires_at"] is not None and row["expires_at"] <= time.time():
            row.update(health_status="expired", verified=False)
        elif (
            row["health_status"] in ("cooldown", "exhausted")
            and row["cooldown_until"] is not None
            and row["cooldown_until"] <= now
        ):
            row["health_status"] = "unknown"
        row["restrictions"] = json.loads(row.pop("restrictions_json"))
        row["pool"] = (
            "ACTIVE"
            if row["management_status"] == "enabled"
            and not row["parent_blocked"]
            and row["health_status"] in ("unknown", "healthy")
            else "INACTIVE"
        )
    return rows
