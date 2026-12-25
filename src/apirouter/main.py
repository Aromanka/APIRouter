import asyncio
import logging
import signal
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from .api.routes import register
from .core.config import config_at, config_dir
from .db.engine import Store
from .providers.openai import OpenAI
from .services.usage import cleanup
from .services.users import Snapshot
from .tasks.maintenance import start
from .transport.client import client


def create_app(root=None, transport=None):
    root = Path(root or config_dir())
    cfg = config_at(root)
    provider = OpenAI()

    @asynccontextmanager
    async def lifespan(app):
        store = Store(cfg)
        users = Snapshot(root)
        with store.service_lock():
            await asyncio.to_thread(store.check, True)
            await asyncio.to_thread(cleanup, store)
            loop = asyncio.get_running_loop()
            use_signals = (
                hasattr(signal, "SIGHUP") and threading.current_thread() is threading.main_thread()
            )
            if use_signals:
                users.install_signal(loop)
            async with client(cfg, transport) as http, store.worker() as sql:
                app.state.sql = sql
                app.state.client = http
                app.state.users = users
                app.state.store = store
                app.state.cfg = cfg
                tasks = start(cfg, store, users)
                try:
                    yield
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    if use_signals:
                        loop.remove_signal_handler(signal.SIGHUP)

    app = FastAPI(
        lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False
    )

    register(app, root, provider)
    return app


def serve(root):
    import uvicorn

    cfg = config_at(root)
    logging.basicConfig(level=cfg.logging.level)
    for name in ("httpx", "httpcore", "python_multipart", "multipart"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    server = cfg.server
    uvicorn.run(
        create_app(root),
        host=server.host,
        port=server.port,
        access_log=False,
        proxy_headers=False,
        timeout_graceful_shutdown=server.shutdown_grace_seconds,
        workers=1,
    )
