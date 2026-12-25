import asyncio

from fastapi import FastAPI, Request
from starlette.responses import JSONResponse

from ..core.errors import Rejected
from ..providers.base import Provider
from ..services.gateway import Gateway, failure


def register(app: FastAPI, root, provider: Provider):
    @app.api_route(
        "/{path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD", "TRACE"],
    )
    async def handle(request: Request):
        raw = request.scope.get("raw_path", b"")
        if raw in (b"/health/live", b"/health/ready"):
            if (
                request.method != "GET"
                or not request.client
                or request.client.host not in ("127.0.0.1", "::1")
            ):
                return failure(404, "not_found")
            if raw.endswith(b"ready"):
                try:
                    await asyncio.to_thread(app.state.store.check)
                    if not all((root / file).is_file() for file in ("config.yaml", "users.yaml")):
                        raise ValueError
                except Exception:  # noqa: BLE001 - health probes disclose no details
                    return failure(503, "not_ready")
            return JSONResponse({"status": "ok"})
        try:
            endpoint, model = provider.resolve(raw, request.method)
        except Rejected as exc:
            return failure(exc.status, exc.code)
        return Gateway(request, provider, endpoint, model)
