import asyncio
import logging

from ..services.usage import cleanup
from .sync import sync

log = logging.getLogger("apirouter")


async def periodic(interval, task):
    while True:
        await asyncio.sleep(interval)
        try:
            await task()
        except Exception:  # noqa: BLE001 - keep the next scheduled run active
            log.warning("Maintenance failed: %s", task.__name__)


def start(cfg, store, users):
    async def reload_users():
        await asyncio.to_thread(users.poll)

    async def clean():
        await asyncio.to_thread(cleanup, store)

    async def backup():
        await asyncio.to_thread(store.backup)

    async def reports():
        results = await sync(store, cfg)
        if any(row["status"] == "failed" for row in results):
            log.warning("Official report sync incomplete")

    tasks = [
        periodic(0.5, reload_users),
        periodic(cfg.storage.cleanup_interval_minutes * 60, clean),
    ]
    if cfg.backup.enabled:
        tasks.append(periodic(cfg.backup.interval_hours * 3600, backup))
    if cfg.sync.enabled:
        tasks.append(periodic(cfg.sync.interval_hours * 3600, reports))
    return [asyncio.create_task(task) for task in tasks]
