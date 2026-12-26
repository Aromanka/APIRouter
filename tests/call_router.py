"""运行 python tests/call_router.py，向配置的网关发送一次推理请求。"""

import os
import sys
from pathlib import Path

import httpx
from dotenv import dotenv_values


def main():
    settings = dotenv_values(Path(__file__).resolve().parents[1] / ".env", interpolate=False)

    def setting(name, default=""):
        return (os.getenv(name, settings.get(name)) or default).strip()

    token = setting("ROUTER_TOKEN")
    if not token.startswith("rt-"):
        raise SystemExit("请将 ROUTER_TOKEN 设为网关签发的 rt- Token，勿使用上游 API Key")
    try:
        base = httpx.URL(setting("ROUTER_BASE_URL").rstrip("/"))
    except httpx.InvalidURL:
        raise SystemExit("ROUTER_BASE_URL 格式错误") from None
    if (
        base.scheme not in ("http", "https")
        or not base.host
        or base.userinfo
        or base.path != "/v1"
        or base.query
        or base.fragment
    ):
        raise SystemExit("请设置 ROUTER_BASE_URL，例如 http://服务器地址/v1")
    if base.scheme == "http":
        print("注意：HTTP 明文传输网关 Token 和对话内容。", file=sys.stderr)

    try:
        response = httpx.post(
            base.copy_with(path="/v1/chat/completions"),
            headers={"Authorization": f"Bearer {token}"},
            json={
                "model": setting("ROUTER_MODEL", "gpt-4o-mini"),
                "messages": [{"role": "user", "content": "你是什么模型？"}],
            },
            trust_env=False,
            follow_redirects=False,
            timeout=60,
        )
    except httpx.RequestError as exc:
        raise SystemExit(f"{type(exc).__name__}，请检查网关地址、网络和服务状态") from None

    if not response.is_success:
        raise SystemExit(f"HTTP {response.status_code}，请检查网关 Token、模型权限和上游状态")
    data = response.json()
    print(data["choices"][0]["message"]["content"])
    print("用量", data.get("usage"))


if __name__ == "__main__":
    main()
