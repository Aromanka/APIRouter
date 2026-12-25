import json
import re

DELIMITER = re.compile(b"\r\n\r\n|\n\n|\r\r|\r\n\n|\n\r\n")


async def events(chunks):
    pending = bytearray()
    async for chunk in chunks:
        start = max(0, len(pending) - 3)
        pending.extend(chunk)
        while match := DELIMITER.search(pending, start):
            packet = bytes(pending[: match.end()])
            del pending[: match.end()]
            start = 0
            yield packet
        if len(pending) > 32 * 1024 * 1024:
            raise ValueError("Oversized event")
    if pending:
        yield bytes(pending)


def decode(packet):
    payload = b"\n".join(
        line[5:].lstrip(b" ") for line in packet.splitlines() if line.startswith(b"data:")
    )
    if payload.strip() == b"[DONE]":
        return "[DONE]"
    try:
        return json.loads(payload)
    except (ValueError, RecursionError):
        return None
