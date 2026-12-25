"""Offline smoke benchmark. Run explicitly with pytest -s tests/bench_local.py."""

import asyncio
import json
import math
import platform
import sqlite3
import time
from collections import defaultdict
from uuid import uuid4

import httpx
import pytest

from apirouter.main import create_app
from apirouter.services import keys, usage, users


def p95_ms(values):
    ordered = sorted(values)
    return round(ordered[math.ceil(0.95 * len(ordered)) - 1] * 1000, 2)


def measure_worker(app):
    """Measure queueing, synchronous work and event-loop resumption without logging arguments."""
    timings = defaultdict(list)
    submit = app.state.sql

    async def measured(operation, *args):
        submitted = time.perf_counter()

        def invoke():
            begin = time.perf_counter()
            result = operation(*args)
            return result, begin, time.perf_counter()

        result, begin, end = await submit(invoke)
        resumed = time.perf_counter()
        name = operation.__name__
        timings[name + "_queue"].append(begin - submitted)
        timings[name + "_work"].append(end - begin)
        timings[name + "_resume"].append(resumed - end)
        return result

    app.state.sql = measured
    return timings


@pytest.mark.parametrize("rate", [None, 50])
async def test_concurrency(setup, rate):
    g = setup
    keys.import_keys(g.db, [f"sk-fake-benchmark-{i:04}" for i in range(98)])
    team = {name: user.model_dump(mode="json") for name, user in users.read_users(g.root).items()}
    tokens = [g.tokens[0], g.tokens[2]]
    with g.db.transaction(True) as db:
        for i in range(98):
            uid = str(uuid4())
            team[f"test{i}"] = {"id": uid, "enabled": True}
            tokens.append(users.issue(db, g.db.vault, uid, "test"))
    (g.root / "users.yaml").write_text(json.dumps({"users": team}), encoding="utf8")
    calls = 0
    waits = {}

    async def fake(request):
        nonlocal calls
        calls += 1
        before = time.perf_counter()
        await asyncio.sleep(0.02)
        waits[request.headers["idempotency-key"]] = time.perf_counter() - before
        return httpx.Response(200, json={"data": []})

    app = create_app(g.root, httpx.MockTransport(fake))
    durations = []
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://localhost") as http,
    ):

        async def run(index, token):
            for count in range(4):
                key = f"{index}-{count}"
                if rate:
                    await asyncio.sleep(
                        max(0, start + (index + count * 100) / rate - time.perf_counter())
                    )
                before = time.perf_counter()
                response = await http.get(
                    "/v1/models",
                    headers={"Authorization": "Bearer " + token, "Idempotency-Key": key},
                )
                assert response.status_code == 200
                elapsed = time.perf_counter() - before
                durations.append((elapsed, elapsed - waits[key]))

        await http.get("/v1/models", headers={**g.auth(0), "Idempotency-Key": "warmup"})
        timings = measure_worker(app)
        start = time.perf_counter()
        await asyncio.gather(*(run(i, token) for i, token in enumerate(tokens)))
        elapsed = time.perf_counter() - start
    assert calls == 401 and usage.summary(g.db)[0]["requests"] == 401
    print(
        json.dumps(
            {
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
                "requests": 400,
                "max_concurrency": 100,
                "target_rps": rate,
                "rps": round(400 / elapsed, 1),
                "p95_ms": p95_ms(x[0] for x in durations),
                "p95_minus_mock_ms": p95_ms(x[1] for x in durations),
                "worker_p95_ms": {name: p95_ms(values) for name, values in timings.items()},
            }
        )
    )
