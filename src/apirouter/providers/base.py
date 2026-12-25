from typing import Protocol

import httpx

from .errors import Decision


class Provider(Protocol):
    name: str

    def resolve(self, raw: bytes, method: str) -> tuple[str, str | None]: ...

    async def inspect(self, ctx, request, body: bytes) -> None: ...

    def prepare(self, request, body: bytes, credential: str) -> httpx.Request: ...

    def classify_error(self, status, error, headers, ctx, now) -> Decision: ...

    def extract(self, ctx, event) -> str | None: ...
