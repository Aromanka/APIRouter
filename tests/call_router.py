"""手动运行 python tests/call_router.py，通过 SSH 隧道发送一次推理请求。"""

import os

import httpx


def main():
    token = os.getenv("ROUTER_TOKEN", "").strip()
    if not token:
        raise SystemExit("请设置 ROUTER_TOKEN，填写服务器签发的网关 Token")

    try:
        response = httpx.post(
            "http://127.0.0.1:18081/v1/chat/completions",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "model": os.getenv("ROUTER_MODEL", "gpt-4o-mini"),
                "messages": [{"role": "user", "content": "你好，请用一句话介绍自己。"}],
            },
            trust_env=False,
            timeout=60,
        )
    except httpx.RequestError as exc:
        raise SystemExit(f"{type(exc).__name__}，请检查 SSH 隧道和网关状态") from None

    if not response.is_success:
        raise SystemExit(f"HTTP {response.status_code}，请检查网关 Token、模型权限和上游状态")
    data = response.json()
    print(data["choices"][0]["message"]["content"])
    print("用量", data.get("usage"))


if __name__ == "__main__":
    main()
