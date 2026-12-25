import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import uuid4

from ..providers.errors import Decision
from ..routing.sequential import Candidate


@dataclass
class Call:
    endpoint: str
    user: str = ""
    token: int = 0
    model: str | None = None
    previous: str | None = None
    stream: bool = False
    store: bool = True
    key: Candidate | None = None
    upstream_id: str | None = None
    usage: dict | None = None
    recorded: bool = False
    decision: Decision | None = None
    status: int | None = None
    outcome: str = "interrupted"
    start: int = field(default_factory=lambda: int(time.time()))
    clock: float = field(default_factory=time.monotonic)
    id: str = field(default_factory=lambda: uuid4().hex)


def day(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).date().isoformat()


def counts(usage):
    def count(*fields):
        for name in fields:
            value = (usage or {}).get(name)
            if type(value) is int and 0 <= value < 2**63:
                return value

    return (
        count("input_tokens", "prompt_tokens"),
        count("output_tokens", "completion_tokens"),
        count("total_tokens"),
    )


def bind(store, ctx, resource):
    with store.transaction(True) as db:
        db.execute(
            """INSERT INTO resource_bindings(provider,resource_type,resource_id,user_id,upstream_key_id,created_at)
                   VALUES('openai','response',?,?,?,?) ON CONFLICT DO NOTHING""",
            (resource, ctx.user, ctx.key.id, int(time.time())),
        )


def observe(db, c, now):
    key = c.key
    if not key:
        return
    d = c.decision
    db.execute(
        "UPDATE upstream_keys SET last_used_at=?,updated_at=? WHERE id=?", (now, now, key.id)
    )
    if c.outcome == "success":
        db.execute(
            """UPDATE upstream_keys SET health_status='healthy',verified=1,last_success_at=?,
                   cooldown_until=NULL WHERE id=? AND state_version=? AND management_status='enabled'
                   AND (expires_at IS NULL OR expires_at>?)""",
            (now, key.id, key.version, now),
        )
        return
    if not d:
        return
    db.execute(
        "UPDATE upstream_keys SET last_error_at=?,last_error_code=? WHERE id=?",
        (now, d.code, key.id),
    )
    if not d.action:
        return
    if d.action == "expire_resource":
        db.execute(
            """UPDATE resource_bindings SET expires_at=? WHERE user_id=? AND upstream_key_id=?
                   AND provider='openai' AND resource_type='response' AND resource_id=?""",
            (now, c.user, key.id, c.previous),
        )
        return
    row = db.execute("SELECT * FROM upstream_keys WHERE id=?", (key.id,)).fetchone()
    if row["management_status"] != "enabled":
        return
    # A concurrent hard failure outranks a temporary cooldown. Never undo management.
    if row["state_version"] != key.version and (
        row["health_status"] != "cooldown" or d.action not in ("exhausted", "invalid", "expired")
    ):
        return
    if d.scope in ("account", "project") and (parent := row[d.scope + "_id"]):
        table = d.scope + "s"
        db.execute(
            f"""UPDATE {table} SET blocked_reason=?,blocked_until=? WHERE id=?
                   AND (blocked_reason IS NULL OR (blocked_until IS NOT NULL AND
                   (? IS NULL OR blocked_until<?)))""",
            (d.code, d.until, parent, d.until, d.until),
        )
        db.execute(
            f"UPDATE upstream_keys SET state_version=state_version+1 WHERE {d.scope}_id=?",
            (parent,),
        )
    elif d.scope == "endpoint" or (d.scope == "model" and c.model):
        restrictions = json.loads(row["restrictions_json"])
        restrictions[d.scope + ":" + (c.model if d.scope == "model" else c.endpoint)] = d.until
        db.execute(
            "UPDATE upstream_keys SET restrictions_json=?,state_version=state_version+1 WHERE id=?",
            (json.dumps(restrictions), key.id),
        )
    else:
        db.execute(
            """UPDATE upstream_keys SET health_status=?,cooldown_until=?,state_version=state_version+1,
                   verified=CASE WHEN ? IN ('invalid','expired') THEN 0 ELSE verified END WHERE id=?""",
            (d.action, d.until, d.action, key.id),
        )


def finish(store, c):
    if c.recorded:
        return
    now = int(time.time())
    metrics = counts(c.usage)
    key = c.key.id if c.key else None
    with store.transaction(True) as db:
        inserted = db.execute(
            """INSERT INTO request_logs VALUES(?,?,?,?,'openai',?,?,?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(request_id) DO NOTHING""",
            (
                c.id,
                c.user,
                c.token,
                key,
                c.endpoint,
                c.model,
                c.stream,
                c.status,
                c.outcome,
                c.decision.code if c.decision else None,
                c.upstream_id,
                int((time.monotonic() - c.clock) * 1000),
                *metrics,
                json.dumps(c.usage) if c.usage is not None else None,
                c.start,
            ),
        )
        if not inserted.rowcount:
            return
        if c.start <= now - 86400:
            db.execute("DELETE FROM request_logs WHERE request_id=?", (c.id,))
        db.execute(
            """INSERT INTO daily_usage VALUES(?,?,?,?,'openai',?,1,?,?,?,?,?)
                    ON CONFLICT DO UPDATE SET requests=requests+1,successes=successes+excluded.successes,
                    unknown_usage=unknown_usage+excluded.unknown_usage,input_tokens=input_tokens+excluded.input_tokens,
                    output_tokens=output_tokens+excluded.output_tokens,total_tokens=total_tokens+excluded.total_tokens""",
            (
                day(c.start),
                c.user,
                c.token,
                key or 0,
                c.model or "",
                c.outcome == "success",
                None in metrics,
                *(v or 0 for v in metrics),
            ),
        )
        observe(db, c, now)
    c.recorded = True


def cleanup(store):
    now = int(time.time())
    for table, column, bound in (
        ("request_logs", "created_at", now - 86400),
        ("daily_usage", "day_utc", day(now - 365 * 86400)),
        ("resource_bindings", "expires_at", now),
    ):
        while True:
            with store.transaction(True) as db:
                n = db.execute(
                    f"DELETE FROM {table} WHERE rowid IN (SELECT rowid FROM {table} WHERE {column}<=? LIMIT 500)",
                    (bound,),
                ).rowcount
            if n < 500:
                break


def summary(store, period="summary", column=None, value=None):
    today = day(time.time())
    start = {"today": today, "month": today[:7] + "-01"}.get(period, day(time.time() - 364 * 86400))
    sql = """SELECT ? AS since_utc,coalesce(sum(requests),0) AS requests, coalesce(sum(successes),0) AS successes,
        coalesce(sum(input_tokens),0) AS input_tokens,coalesce(sum(output_tokens),0) AS output_tokens,
        coalesce(sum(total_tokens),0) AS total_tokens,coalesce(sum(unknown_usage),0) AS unknown_usage
        FROM daily_usage WHERE day_utc>=?"""
    if column in ("model", "user_id", "key_group"):
        return store.query(sql + f" AND {column}=?", (start, start, value))
    return store.query(sql, (start, start))
