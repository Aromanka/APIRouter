import asyncio
import json
import time
from datetime import date, datetime, timedelta, timezone

import httpx
from filelock import FileLock

from ..providers.openai import ORIGIN
from ..transport.client import client

REPORTS = (
    "usage/completions",
    "usage/embeddings",
    "usage/images",
    "usage/audio_speeches",
    "usage/audio_transcriptions",
    "costs",
)


async def fetch(http, admin_key, start):
    rows = {}
    for report in REPORTS:
        params = {"start_time": start, "end_time": start + 86400, "bucket_width": "1d"}
        cursors = set()
        while True:
            req = httpx.Request(
                "GET",
                ORIGIN + "/v1/organization/" + report,
                params=params,
                headers={"Authorization": "Bearer " + admin_key},
            )
            response = await http.send(req)
            response.raise_for_status()
            page = response.json()
            if not isinstance(page.get("data"), list) or not isinstance(page.get("has_more"), bool):
                raise TypeError("Invalid report page")
            for bucket in page["data"]:
                if bucket["start_time"] != start or bucket["end_time"] != start + 86400:
                    raise ValueError("Unexpected report interval")
                for result in bucket["results"]:
                    dimensions = {
                        "category": report,
                        **{
                            k: v
                            for k, v in result.items()
                            if k.endswith("_id")
                            or k
                            in ("model", "line_item", "size", "source", "batch", "service_tier")
                        },
                    }
                    group = json.dumps(dimensions, sort_keys=True, separators=(",", ":"))
                    rows[group] = ("costs" if report == "costs" else "usage", json.dumps(result))
            if not page.get("has_more"):
                break
            cursor = page["next_page"]
            if not cursor or cursor in cursors:
                raise ValueError("Invalid report cursor")
            cursors.add(cursor)
            params["page"] = cursor
    return rows


def save(store, account, start, rows):
    with store.transaction(True) as db:
        db.execute(
            "DELETE FROM official_usage WHERE account_id=? AND bucket_start=?", (account, start)
        )
        db.executemany(
            "INSERT INTO official_usage VALUES(?,?,?,?,?,?,?)",
            [
                (account, report, start, start + 86400, group, metrics, int(time.time()))
                for group, (report, metrics) in rows.items()
            ],
        )


async def sync(store, cfg, identifier=None, when=None, transport=None):
    today = datetime.now(timezone.utc).date()
    target = date.fromisoformat(when) if when else today - timedelta(days=1)
    if target >= today:
        raise ValueError("Only completed UTC dates")
    start = int(datetime.fromisoformat(target.isoformat()).replace(tzinfo=timezone.utc).timestamp())
    results = []
    with FileLock(str(store.path) + ".sync.lock", timeout=0):
        accounts = await asyncio.to_thread(
            store.query,
            "SELECT id,admin_key_enc FROM accounts WHERE (? IS NULL OR id=?)",
            (identifier, identifier),
        )
        async with client(cfg, transport) as http:
            for row in accounts:
                state = "skipped"
                if row["admin_key_enc"]:
                    try:
                        rows = await fetch(http, store.vault.open(row["admin_key_enc"]), start)
                        await asyncio.to_thread(save, store, row["id"], start, rows)
                        state = "ok"
                    except Exception:  # noqa: BLE001 - isolate reporting failures by account
                        state = "failed"
                results.append({"id": row["id"], "date": str(target), "status": state})
    return results
