import json
import re
from urllib.parse import parse_qsl

import httpx
from starlette.datastructures import Headers, UploadFile
from starlette.formparsers import MultiPartParser

from ..core.errors import Rejected
from .errors import classify

ORIGIN = "https://api.openai.com"
MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,255}")
ENDPOINTS = {
    "/v1/models": "get",
    "/v1/models/{model}": "get",
    "/v1/responses": "json",
    "/v1/chat/completions": "json",
    "/v1/embeddings": "json",
    "/v1/images/generations": "json",
    "/v1/images/edits": "either",
    "/v1/images/variations": "form",
    "/v1/audio/speech": "json",
    "/v1/audio/transcriptions": "form",
    "/v1/audio/translations": "form",
}
FORBIDDEN = {
    "api_key",
    "access_token",
    "authorization",
    "organization",
    "organization_id",
    "project",
    "project_id",
    "openai_organization",
    "openai_project",
    "openai_api_key",
    "base_url",
    "proxy",
}
RESOURCES = {
    "file_id",
    "file_ids",
    "vector_store_id",
    "vector_store_ids",
    "conversation",
    "conversation_id",
    "container_id",
    "assistant_id",
    "thread_id",
    "prompt_id",
    "image_file",
    "previous_response_id",
    "response_id",
    "upload_id",
    "audio_id",
    "video_id",
}


def field_name(name):
    return name.lower().replace("-", "_")


def check_references(obj, parent=""):
    if isinstance(obj, list):
        for item in obj:
            check_references(item, parent)
    if not isinstance(obj, dict):
        return
    if obj.get("type") in (
        "item_reference",
        "file_search",
        "computer_reference",
        "container_reference",
    ):
        raise Rejected(404, "resource_not_found")
    for key, value in obj.items():
        if value is None or key in ("metadata", "parameters", "arguments", "schema", "properties"):
            continue
        if (
            field_name(key) in RESOURCES
            or (key == "id" and parent != "tool_calls")
            or (key == "container" and isinstance(value, str) and value != "auto")
            or (key == "voice" and isinstance(value, dict) and "id" in value)
        ):
            raise Rejected(404, "resource_not_found")
        check_references(value, key)


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def invalid_constant(value):
    raise ValueError


class CompleteForm(MultiPartParser):
    complete = False

    def on_end(self):
        self.complete = True


async def inspect_form(content_type, body):
    async def chunks():
        for offset in range(0, len(body), 65536):
            yield body[offset : offset + 65536]
        yield b""

    parser = CompleteForm(
        Headers({"content-type": content_type}),
        chunks(),
        max_files=64,
        max_fields=256,
        max_part_size=len(body),
    )
    try:
        form = await parser.parse()
        if not parser.complete:
            raise ValueError
        metadata = {}
        for key, value in form.multi_items():
            parts = re.split(r"[\[\].]+", field_name(key))
            if any(part in RESOURCES | FORBIDDEN | {"id"} for part in parts):
                raise Rejected(404, "resource_not_found")
            if key in ("model", "stream"):
                if key in metadata or isinstance(value, UploadFile):
                    raise ValueError
                metadata[key] = value
        if "stream" in metadata:
            metadata["stream"] = {"true": True, "false": False}[metadata["stream"].lower()]
        return metadata
    finally:
        for f in parser._files_to_close_on_error:
            f.close()


class OpenAI:
    name = "openai"
    classify_error = staticmethod(classify)

    def resolve(self, raw, method):
        path = raw.decode("ascii", "replace")
        model = None
        template = path
        if path.startswith("/v1/models/"):
            model = path[len("/v1/models/") :]
            if not MODEL.fullmatch(model) or model.startswith(("sk-", "rt-")):
                raise Rejected(404, "not_found")
            template = "/v1/models/{model}"
        if template not in ENDPOINTS:
            raise Rejected(404, "not_found")
        if method != ("GET" if ENDPOINTS[template] == "get" else "POST"):
            raise Rejected(405, "method_not_allowed")
        return template, model

    async def inspect(self, ctx, request, body):
        try:
            query = request.scope["query_string"].decode("ascii")
            for key, _ in parse_qsl(
                query, keep_blank_values=True, errors="strict", max_num_fields=256
            ):
                parts = re.split(r"[\[\].]+", field_name(key))
                if any(p in FORBIDDEN | RESOURCES | {"id", "model", "stream"} for p in parts):
                    raise Rejected(400, "invalid_query")
            if "#" in query or any(ord(ch) < 33 for ch in query):
                raise ValueError
            fmt = ENDPOINTS[ctx.endpoint]
            if fmt == "get":
                if body:
                    raise ValueError
                return
            if (
                len(request.headers.getlist("content-type")) != 1
                or request.headers.get("content-encoding", "identity") != "identity"
            ):
                raise Rejected(415, "unsupported_media_type")
            content_type = request.headers["content-type"]
            mime = content_type.partition(";")[0].strip().lower()
            if mime == "application/json" and fmt in ("json", "either"):
                obj = json.loads(
                    body.decode("utf8"), object_pairs_hook=unique, parse_constant=invalid_constant
                )
            elif mime == "multipart/form-data" and fmt in ("form", "either"):
                obj = await inspect_form(content_type, body)
            else:
                raise Rejected(415, "unsupported_media_type")
            if not isinstance(obj, dict) or any(field_name(k) in FORBIDDEN for k in obj):
                raise ValueError
            ctx.model = obj.get("model")
            if ctx.model is not None and (
                not isinstance(ctx.model, str)
                or not MODEL.fullmatch(ctx.model)
                or ctx.model.startswith(("sk-", "rt-"))
            ):
                ctx.model = None
                raise ValueError
            stream = obj.get("stream", False)
            if type(stream) is not bool:
                raise ValueError
            ctx.stream = stream
            ctx.store = obj.get("store") is not False
            if ctx.endpoint == "/v1/responses":
                ctx.previous = obj.pop("previous_response_id", None)
                if ctx.previous is not None and (
                    not isinstance(ctx.previous, str) or not MODEL.fullmatch(ctx.previous)
                ):
                    raise Rejected(404, "resource_not_found")
            check_references(obj)
        except Rejected:
            raise
        except Exception:  # noqa: BLE001 - never expose parser diagnostics or request data
            raise Rejected(400, "invalid_request") from None

    def prepare(self, req, body, secret):
        headers = {"authorization": "Bearer " + secret, "accept-encoding": "identity"}
        for name in ("accept", "content-type", "openai-beta", "idempotency-key"):
            if name in req.headers:
                headers[name] = req.headers[name]
        url = httpx.URL(
            ORIGIN + req.scope["raw_path"].decode("ascii"), query=req.scope["query_string"] or None
        )
        return httpx.Request(req.method, url, headers=headers, content=body)

    def extract(self, ctx, event):
        if not isinstance(event, dict):
            return
        obj = event.get("response", event) if ctx.endpoint == "/v1/responses" else event
        if not isinstance(obj, dict):
            return
        if isinstance(obj.get("usage"), dict):
            ctx.usage = obj["usage"]
        if ctx.endpoint == "/v1/responses" and ctx.store and obj.get("store") is not False:
            resource = obj.get("id")
            if (
                isinstance(resource, str)
                and resource.startswith("resp_")
                and MODEL.fullmatch(resource)
            ):
                return resource
