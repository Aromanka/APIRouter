import runpy
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest


@pytest.fixture
def client_script(monkeypatch, tmp_path):
    for name in ("ROUTER_BASE_URL", "ROUTER_TOKEN", "ROUTER_MODEL"):
        monkeypatch.delenv(name, raising=False)
    main = runpy.run_path(str(Path(__file__).with_name("call_router.py")))["main"]
    monkeypatch.setitem(main.__globals__, "__file__", str(tmp_path / "tests/call_router.py"))
    return main


def test_single_call(client_script, tmp_path, monkeypatch, capsys):
    (tmp_path / ".env").write_text(
        "ROUTER_BASE_URL=http://192.0.2.1/v1/\nROUTER_TOKEN=rt-file\nROUTER_MODEL=test\n"
    )
    monkeypatch.setenv("ROUTER_TOKEN", "rt-session")
    with patch("httpx.post") as post:
        post.return_value = httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})
        client_script()
        post.assert_called_once()
        assert str(post.call_args.args[0]) == "http://192.0.2.1/v1/chat/completions"
        options = post.call_args.kwargs
        assert options["headers"]["Authorization"] == "Bearer rt-session"
        assert options["json"]["model"] == "test"
        assert not options["follow_redirects"] and not options["trust_env"]
    out, err = capsys.readouterr()
    assert "OK" in out and "rt-session" not in out + err


@pytest.mark.parametrize(
    "token,url", [("", "http://192.0.2.1/v1"), ("sk-test", "http://192.0.2.1/v1"), ("rt-test", "")]
)
def test_invalid_settings_never_send(client_script, monkeypatch, token, url):
    monkeypatch.setenv("ROUTER_TOKEN", token)
    monkeypatch.setenv("ROUTER_BASE_URL", url)
    with patch("httpx.post") as post, pytest.raises(SystemExit):
        client_script()
    post.assert_not_called()
