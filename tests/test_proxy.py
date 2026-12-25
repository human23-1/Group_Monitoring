import pytest
import requests

from monitor import __main__ as cli
from monitor import menu, web


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(web, "_proxies", None)
    monkeypatch.delenv("PROXY", raising=False)
    file = tmp_path / ".env"
    file.write_text("SERPER_API_KEY=abc\nPROXY=old.example:1\n", encoding="utf-8")
    return file


@pytest.mark.parametrize("text, url", [
    ("1.2.3.4:80:user:pass", "http://user:pass@1.2.3.4:80"),
    ("1.2.3.4:80:user:p@s:s", "http://user:p%40s%3As@1.2.3.4:80"),
    ("proxy.example:80", "http://proxy.example:80"),
])
def test_format(text, url):
    web.set_proxy(text)
    assert web._proxies == {"http": url, "https": url}


@pytest.mark.parametrize("text", ["abc", "1.2.3.4", "1.2.3.4:x", "1.2.3.4:99999", "1.2.3.4:80:secret", "1.2.3.4:80:secret:"])
def test_bad_format_does_not_show_the_login(text):
    with pytest.raises(ValueError) as error:
        web.set_proxy(text)
    assert "secret" not in str(error.value)


def test_pages_are_read_through_the_proxy(monkeypatch):
    used = []

    def get(url, **options):
        used.append(options["proxies"])
        raise requests.ConnectionError
    monkeypatch.setattr(web.requests, "get", get)
    web.set_proxy("1.2.3.4:80")
    assert web.fetch("https://proxied.example/") is None
    assert used == [{"http": "http://1.2.3.4:80", "https": "http://1.2.3.4:80"}]


def answer(monkeypatch, text):
    monkeypatch.setattr("builtins.input", lambda _: text)
    menu.set_proxy()


def test_menu_saves_only_a_working_proxy(monkeypatch, env):
    def broken(*args, **options):
        raise requests.exceptions.ProxyError
    monkeypatch.setattr(web.requests, "get", broken)
    before = env.read_text(encoding="utf-8")
    answer(monkeypatch, "1.2.3.4:80:u:p")
    assert env.read_text(encoding="utf-8") == before

    monkeypatch.setattr(web, "check_proxy", lambda: None)
    answer(monkeypatch, "1.2.3.4:80:u:p")
    assert env.read_text(encoding="utf-8") == "SERPER_API_KEY=abc\nPROXY=1.2.3.4:80:u:p\n"
    answer(monkeypatch, "off")
    assert cli.setting("PROXY") == "" and cli.setting("SERPER_API_KEY") == "abc"


def test_broken_proxy_stops_the_command(monkeypatch, tmp_path, capsys):
    def broken(*args, **options):
        raise requests.exceptions.ProxyError
    monkeypatch.setattr(web.requests, "get", broken)
    assert cli.main(["--db", str(tmp_path / "t.db"), "check"]) == 1
    assert "proxy does not work" in capsys.readouterr().out
