import math
import re
from dataclasses import dataclass
from email.utils import parsedate_to_datetime


@dataclass
class Decision:
    status: int
    code: str
    action: str | None = None
    scope: str = "key"
    until: int | None = None


def retry_seconds(headers, now):
    value = headers.get("retry-after", "")
    if re.fullmatch(r"[0-9]{1,9}", value):
        return int(value)
    if value:
        try:
            return max(0, math.ceil(parsedate_to_datetime(value).timestamp() - now))
        except (ValueError, TypeError, OverflowError, OSError):
            pass
    delays = []
    for kind in ("requests", "tokens"):
        value = headers.get("x-ratelimit-reset-" + kind, "")
        if re.fullmatch(r"(?:[0-9]{1,8}(?:\.[0-9]+)?(?:ms|s|m|h))+", value):
            delays.append(
                sum(
                    float(n) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[u]
                    for n, u in re.findall(r"([\d.]+)(ms|s|m|h)", value)
                )
            )
    return math.ceil(max(delays)) if delays else None


def classify(status, error, headers, ctx, now):
    code = error.get("code") or error.get("type")
    if not isinstance(code, str):
        code = ""
    scope = error.get("scope")
    scope = "account" if scope == "organization" else scope
    if scope not in ("account", "project", "key", "model", "endpoint"):
        scope = "key"
    delay = retry_seconds(headers, now)
    if status == 401:
        action = {
            "invalid_api_key": "invalid",
            "api_key_expired": "expired",
            "expired_api_key": "expired",
        }.get(code)
        return Decision(502, "upstream_authentication_failed", action)
    if status in (403, 429) and code in (
        "insufficient_quota",
        "billing_hard_limit_reached",
        "usage_limit_reached",
        "project_quota_exceeded",
        "organization_quota_exceeded",
    ):
        if code.startswith("project_"):
            scope = "project"
        elif code.startswith("organization_"):
            scope = "account"
        return Decision(
            status,
            "insufficient_quota",
            "exhausted",
            scope,
            now + delay if delay is not None else None,
        )
    if status == 429:
        return Decision(
            429, "rate_limit_exceeded", "cooldown", scope, now + (60 if delay is None else delay)
        )
    if status == 403:
        # A regional refusal does not establish a problem with this credential.
        if "unsupported_country_region_territory" in (code, error.get("type")):
            return Decision(403, "unsupported_country_region_territory")
        if (
            code in ("model_not_allowed", "model_access_denied", "model_permission_denied")
            and ctx.model
        ):
            return Decision(403, "model_not_allowed", "restrict", "model")
        if code in ("endpoint_not_allowed", "endpoint_access_denied", "endpoint_permission_denied"):
            return Decision(403, "endpoint_not_allowed", "restrict", "endpoint")
    if (
        status == 404
        and code in ("previous_response_not_found", "response_not_found")
        and ctx.previous
    ):
        return Decision(404, "resource_not_found", "expire_resource")
    if 300 <= status < 400:
        return Decision(502, "unexpected_redirect")
    return Decision(status, "upstream_error")
