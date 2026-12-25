import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from ..core.errors import Rejected


@dataclass(frozen=True)
class Candidate:
    id: int
    version: int
    priority: int


class Strategy(Protocol):
    def select(self, candidates: Iterable[Candidate]) -> Candidate: ...


class Sequential:
    def select(self, candidates):
        # SQLite supplies priority order via idx_key_order. Stop at the first eligible row.
        for candidate in candidates:
            return candidate
        raise Rejected(503, "no_available_key")


DEFAULT_STRATEGY = Sequential()


def choose(db, ctx, now, strategy: Strategy = DEFAULT_STRATEGY):
    bound = None
    if ctx.previous:
        row = db.execute(
            """SELECT upstream_key_id FROM resource_bindings WHERE provider='openai'
           AND resource_type='response' AND resource_id=? AND user_id=? AND (expires_at IS NULL OR expires_at>?)""",
            (ctx.previous, ctx.user, now),
        ).fetchone()
        if not row:
            raise Rejected(404, "resource_not_found")
        bound = row[0]
    rows = db.execute(
        """SELECT k.id,k.state_version,k.priority,k.restrictions_json FROM upstream_keys k
          LEFT JOIN accounts a ON k.account_id=a.id LEFT JOIN projects p ON k.project_id=p.id
          WHERE k.provider='openai' AND k.management_status='enabled'
          AND (k.expires_at IS NULL OR k.expires_at>?)
          AND (k.health_status IN ('unknown','healthy') OR
               (k.health_status IN ('cooldown','exhausted') AND k.cooldown_until<=?))
          AND (a.blocked_reason IS NULL OR a.blocked_until<=?)
          AND (p.blocked_reason IS NULL OR p.blocked_until<=?)
          AND (? IS NULL OR k.id=?) ORDER BY k.priority DESC,k.id ASC""",
        (now, now, now, now, bound, bound),
    )

    def eligible():
        for row in rows:
            restrictions = json.loads(row["restrictions_json"])
            if any(
                scope in restrictions and (restrictions[scope] is None or restrictions[scope] > now)
                for scope in ("model:" + (ctx.model or ""), "endpoint:" + ctx.endpoint)
            ):
                continue
            yield Candidate(row["id"], row["state_version"], row["priority"])

    key = strategy.select(eligible())
    encrypted = db.execute(
        "SELECT encrypted_key FROM upstream_keys WHERE id=?", (key.id,)
    ).fetchone()[0]
    return key, encrypted
