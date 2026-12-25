import json
import logging
import re
import time

import anyio
import httpx
from starlette.datastructures import Headers
from starlette.requests import ClientDisconnect
from starlette.responses import JSONResponse, Response

from ..core.errors import Rejected
from ..providers.errors import Decision, retry_seconds
from ..routing.sequential import choose
from ..transport.streaming import decode, events
from .usage import Call, bind, finish
from .users import authenticate

log = logging.getLogger("apirouter")
SENSITIVE = re.compile(
    r"(?i)(sk-|rt-[\w-]{10}|bearer\s|api[ _-]?key|org[-_]|proj[-_]|organization|account|@|project[_ :])"
)


def failure(status, code, headers=None):
    message = (
        "No upstream resources available."
        if code == "no_available_key"
        else code.replace("_", " ").capitalize() + "."
    )
    return JSONResponse(
        {
            "error": {
                "message": message,
                "code": code,
                "type": "service_unavailable" if status == 503 else "gateway_error",
            }
        },
        status,
        headers=headers,
    )


async def body_bytes(request, limit):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise Rejected(413, "body_too_large")
        data.extend(chunk)
    return bytes(data)


def safe_headers(response, c):
    result = {"x-router-request-id": c.id}
    rid = response.headers.get("x-request-id", "")
    if re.fullmatch(r"[\w.-]{1,128}", rid, re.ASCII) and not SENSITIVE.search(rid):
        result["x-request-id"] = c.upstream_id = rid
    retry = retry_seconds(response.headers, int(time.time()))
    if retry is not None and "retry-after" in response.headers:
        result["retry-after"] = str(retry)
    return result


async def upstream_failure(provider, response, c, headers):
    raw = await response.aread()
    try:
        payload = json.loads(raw)
        error = payload.get("error") if isinstance(payload, dict) else {}
    except (ValueError, RecursionError):
        error = {}
    if not isinstance(error, dict):
        error = {}
    d = c.decision = provider.classify_error(
        response.status_code, error, response.headers, c, int(time.time())
    )
    c.status = d.status
    c.outcome = "failed"
    if (
        d.status in (400, 404, 409, 422)
        and d.code == "upstream_error"
        and error
        and not SENSITIVE.search(json.dumps(error, ensure_ascii=False))
        and set(error) <= {"code", "message", "param", "type"}
    ):
        return JSONResponse({"error": error}, d.status, headers)
    return failure(d.status, d.code, headers)


class Gateway(Response):
    """Own the upstream response until the last downstream byte or disconnect."""

    def __init__(self, request, provider, endpoint, model):
        super().__init__()
        self.request = request
        self.provider = provider
        self.c = Call(endpoint=endpoint, model=model)
        self.state = request.app.state
        self.store = self.state.store
        self.bound = None
        self.started = False
        self.recorded = False

    def identify(self, token):
        with self.store.transaction() as db:
            self.c.user, self.c.token = authenticate(db, self.state.users, token, int(time.time()))

    def select(self, token):
        self.store.vault.check()
        with self.store.transaction() as db:
            now = int(time.time())
            self.c.user, self.c.token = authenticate(db, self.state.users, token, now)
            self.c.key, encrypted = choose(db, self.c, now)
        return self.store.vault.open(encrypted)

    async def record(self):
        if self.recorded or not self.c.token:
            return
        self.recorded = True
        with anyio.CancelScope(shield=True):
            try:
                await self.state.sql(finish, self.store, self.c)
            except Exception:  # noqa: BLE001 - telemetry cannot replace a completed result
                log.warning("Statistics unavailable for %s", self.c.id)

    async def inspect_response(self, event):
        resource = self.provider.extract(self.c, event)
        if resource and resource != self.bound:
            try:
                await self.state.sql(bind, self.store, self.c, resource)
                self.bound = resource
            except Exception:  # noqa: BLE001 - unknown references remain inaccessible
                log.warning("Resource binding failed for %s", self.c.id)

    async def stream(self, response, headers, send, sse):
        c = self.c
        c.stream = True
        self.started = True
        await send(
            {"type": "http.response.start", "status": c.status, "headers": Headers(headers).raw}
        )
        complete = not sse
        failed = False
        chunks = response.aiter_bytes()
        async for packet in events(chunks) if sse else chunks:
            if sse:
                event = decode(packet)
                if event == "[DONE]":
                    complete = True
                if isinstance(event, dict):
                    kind = event.get("type")
                    if kind in (
                        "response.completed",
                        "response.incomplete",
                        "speech.audio.done",
                        "transcript.text.done",
                        "image_generation.completed",
                        "image_edit.completed",
                    ):
                        complete = True
                    if (
                        kind in ("error", "response.failed")
                        or event.get("error")
                        or (
                            isinstance(event.get("response"), dict)
                            and event["response"].get("error")
                        )
                    ):
                        failed = True
                        packet = b'event: error\ndata: {"error":{"code":"upstream_error"}}\n\n'
                    else:
                        await self.inspect_response(event)
            await send({"type": "http.response.body", "body": packet, "more_body": True})
        c.outcome = "failed" if failed else "success" if complete else "interrupted"
        await send({"type": "http.response.body", "body": b""})

    async def forward(self, body, token, send):
        secret = await self.state.sql(self.select, token)
        req = self.request
        outbound = self.provider.prepare(req, body, secret)
        response = await self.state.client.send(outbound, stream=True)
        c = self.c
        try:
            safe = safe_headers(response, c)
            if not response.is_success:
                result = await upstream_failure(self.provider, response, c, safe)
            else:
                c.status = response.status_code
                content = response.headers.get("content-type", "application/octet-stream")
                if SENSITIVE.search(content):
                    content = "application/octet-stream"
                safe["content-type"] = content
                media = content.partition(";")[0].lower()
                if (
                    media == "text/event-stream"
                    or media.startswith("audio/")
                    or media == "application/octet-stream"
                ):
                    await self.stream(response, safe, send, media == "text/event-stream")
                    return
                raw = await response.aread()
                if media == "application/json" and raw:
                    try:
                        event = json.loads(raw)
                    except (ValueError, RecursionError):
                        raise Rejected(502, "invalid_upstream_response") from None
                    if isinstance(event, dict) and event.get("error"):
                        raise Rejected(502, "upstream_error")
                    await self.inspect_response(event)
                c.outcome = "success"
                result = Response(raw, c.status, safe)
            # Commit a rejection before the caller can submit a follow-up request.
            if not response.is_success:
                await self.record()
            self.started = True
            await result(req.scope, req.receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await response.aclose()

    async def process(self, send):
        request = self.request
        auth = request.headers.getlist("authorization")
        parts = auth[0].split() if len(auth) == 1 else []
        if len(parts) != 2 or parts[0].lower() != "bearer":
            raise Rejected(401, "invalid_token")
        token = parts[1]
        if request.method != "GET":
            await self.state.sql(self.identify, token)
        body = await body_bytes(request, self.state.cfg.server.max_body_bytes)
        await self.provider.inspect(self.c, request, body)

        # Only one consumer of ASGI receive, after the entire upload.
        async def disconnect(scope):
            while True:
                if (await request.receive())["type"] == "http.disconnect":
                    scope.cancel()
                    return

        error = None
        async with anyio.create_task_group() as group:
            group.start_soon(disconnect, group.cancel_scope)
            try:
                await self.forward(body, token, send)
            except Exception as exc:  # noqa: BLE001 - re-raise outside the task group
                error = exc
            finally:
                group.cancel_scope.cancel()
        if error:
            raise error

    async def __call__(self, scope, receive, send):
        c = self.c
        try:
            try:
                await self.process(send)
                return
            except ClientDisconnect:
                return
            except Rejected as exc:
                status, code = exc.status, exc.code
            except httpx.TimeoutException:
                status, code = 504, "upstream_timeout"
            except httpx.HTTPError:
                status, code = 502, "upstream_unavailable"
            except Exception:  # noqa: BLE001 - fail closed without logging raw exceptions
                status, code = 503, "gateway_unavailable"
                log.warning("Gateway failure for %s", c.id)
            c.decision = Decision(status, code)
            if self.started:
                c.outcome = "interrupted"
                raise RuntimeError("Upstream stream interrupted") from None
            c.status = status
            c.outcome = "unknown" if status == 504 else "rejected" if not c.key else "failed"
            await failure(status, code, {"x-router-request-id": c.id})(scope, receive, send)
        finally:
            await self.record()
