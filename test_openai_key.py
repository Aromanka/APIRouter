"""Check access to the official OpenAI models endpoint."""

import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

def main():
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        print("Set OPENAI_API_KEY before running this script.", file=sys.stderr)
        return 1

    request = Request(
        "https://api.openai.com/v1/models",
        headers={"Authorization": f"Bearer {api_key}"},
        method="GET",
    )

    try:
        with urlopen(request, timeout=15) as response:
            models = json.load(response)["data"]
    except HTTPError as error:
        hints = {
            401: "Authentication failed. Check the API key.",
            403: "Access denied. Check project and key permissions.",
            429: "Check rate limits and project quota.",
        }
        print(f"HTTP {error.code}. {hints.get(error.code, 'Request failed.')}", file=sys.stderr)
        return 1
    except (URLError, TimeoutError):
        print("Connection failed or timed out. Check network access.", file=sys.stderr)
        return 1
    except (ValueError, KeyError, TypeError):
        print("Unexpected response from the models endpoint.", file=sys.stderr)
        return 1

    print(f"Success. The API key can list models ({len(models)} returned).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
