import time
from decimal import Decimal

from ..core.errors import AdminError


def update(
    store, identifier, name, org, admin, project, grant, amount, expires, recover, remove_admin
):
    now = int(time.time())
    with store.transaction(True) as db:
        if identifier is None:
            identifier = db.execute(
                """INSERT INTO accounts(provider,name,created_at,updated_at)
                                   VALUES('openai',?,?,?)""",
                (name, now, now),
            ).lastrowid
        if (
            db.execute(
                """UPDATE accounts SET organization_ref=coalesce(?,organization_ref),updated_at=?
                      WHERE id=? AND (organization_ref IS NULL OR ? IS NULL OR organization_ref=?)""",
                (org, now, identifier, org, org),
            ).rowcount
            != 1
        ):
            raise AdminError("Unknown account or organization mismatch")
        if admin or remove_admin:
            if admin and (not admin.startswith("sk-admin-") or not admin.isascii() or " " in admin):
                raise AdminError("Invalid Admin Key format")
            db.execute(
                "UPDATE accounts SET admin_key_enc=? WHERE id=?",
                (store.vault.seal(admin) if admin else None, identifier),
            )
        if project:
            db.execute(
                "INSERT INTO projects(account_id,project_ref) VALUES(?,?) ON CONFLICT DO NOTHING",
                (identifier, project),
            )
        if grant:
            money = Decimal(amount or "NaN")
            if not money.is_finite() or money < 0:
                raise AdminError("Expected a nonnegative amount in USD")
            db.execute(
                """INSERT INTO credit_grants(account_id,label,amount,expires_at,observed_at)
                          VALUES(?,?,?,?,?) ON CONFLICT(account_id,label) DO UPDATE SET
                          amount=excluded.amount,expires_at=excluded.expires_at,observed_at=excluded.observed_at""",
                (identifier, grant, str(money), expires, now),
            )
        if recover:
            if project:
                db.execute(
                    """UPDATE projects SET blocked_reason=NULL,blocked_until=NULL
                              WHERE account_id=? AND project_ref=?""",
                    (identifier, project),
                )
            else:
                db.execute(
                    "UPDATE accounts SET blocked_reason=NULL,blocked_until=NULL WHERE id=?",
                    (identifier,),
                )
            db.execute(
                "UPDATE upstream_keys SET state_version=state_version+1 WHERE account_id=?",
                (identifier,),
            )
        return identifier


def accounts(store, identifier=None):
    rows = store.query(
        """SELECT id,name,organization_ref,blocked_reason,blocked_until,
        admin_key_enc IS NOT NULL AS reporting,(SELECT max(synced_at) FROM official_usage
        WHERE account_id=accounts.id) AS last_sync FROM accounts WHERE (? IS NULL OR id=?)""",
        (identifier, identifier),
    )
    if identifier and rows:
        for table in ("projects", "credit_grants", "official_usage"):
            rows[0][table] = store.query(f"SELECT * FROM {table} WHERE account_id=?", (identifier,))
    return rows
