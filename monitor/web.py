"""Everything that touches the internet: Serper search, page download, public link previews."""
import html
import re
import threading
import time
from datetime import date, datetime
from typing import NamedTuple
from urllib.parse import quote, urlsplit

import requests

from .links import FACEBOOK, TELEGRAM, GroupLink, normalize

MAX_BYTES = 3_000_000
DELAY = 0.7  # seconds between requests to the same site
WHATSAPP_HOST = "whatsapp.com"
SLOWER = {WHATSAPP_HOST: 4.0}  # WhatsApp soon refuses faster visitors
REFUSED_PAUSE = 3 * 3600  # seconds to leave a site alone after "too many requests"
PAGE_SECONDS = 10
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept-Language": "pt-BR,pt;q=0.9"}


class Check(NamedTuple):
    valid: bool
    name: str | None = None
    last_activity: date | None = None


_next_slot: dict[str, float] = {}
_paused: dict[str, float] = {}  # site -> time (epoch) when it may be contacted again
refusals: list[str] = []  # sites that answered "too many requests", in order
_proxies: dict[str, str] | None = None  # None = direct connection


def set_proxy(text: str) -> None:
    """Visit pages through "host:port:user:password" or "host:port"; "" means a direct connection."""
    global _proxies
    if not text:
        _proxies = None
        return
    host, port, *login = (text.strip() + ("" if ":" in text else ":")).split(":", 3)
    if not re.fullmatch(r"[\w.-]+", host) or not port.isdecimal() or not 0 < int(port) < 65536 \
            or len(login) not in (0, 2) or not all(login):
        raise ValueError("the proxy must look like host:port:user:password")  # never show the password
    auth = ":".join(quote(part, safe="") for part in login) + "@" if login else ""
    url = f"http://{auth}{host}:{port}"
    _proxies = {"http": url, "https": url}


def check_proxy() -> None:
    """Raise ValueError if the proxy does not work, instead of reporting every link as unreadable."""
    if _proxies is None:
        return
    try:
        requests.get("https://t.me/", headers=HEADERS, timeout=20, proxies=_proxies, stream=True).close()
    except requests.RequestException as exc:
        raise ValueError(f"the proxy does not work ({type(exc).__name__}): check PROXY in .env") from None


def _host(url: str) -> str:
    host = urlsplit(url).netloc.lower()
    return WHATSAPP_HOST if host.endswith(WHATSAPP_HOST) else host


def pause(host: str, until: float) -> None:
    _paused[host] = max(until, _paused.get(host, 0))


def paused_until(host: str) -> float | None:
    until = _paused.get(host, 0)
    return until if until > time.time() else None


def _refused(host: str, retry_after: str | None) -> None:
    asked = int(retry_after) if (retry_after or "").isdecimal() else 0
    with _lock:
        if not paused_until(host):
            refusals.append(host)
        pause(host, time.time() + max(asked, REFUSED_PAUSE))
_lock = threading.Lock()


def _wait_turn(url: str) -> None:
    """Different sites can be read at the same time, but each one only every DELAY seconds."""
    host = _host(url)
    with _lock:
        now = time.monotonic()
        slot = max(now, _next_slot.get(host, 0))
        _next_slot[host] = slot + SLOWER.get(host, DELAY)
    time.sleep(slot - now)


def search(api_key: str, query: str) -> list[dict]:
    """Google results through Serper, as dicts with link, title and snippet."""
    body = {"q": query, "gl": "br", "hl": "pt-br", "num": 10}
    try:
        r = requests.post("https://google.serper.dev/search", timeout=30,
                          headers={"X-API-KEY": api_key}, json=body)
    except requests.RequestException as exc:
        raise ValueError(f"could not reach Serper ({type(exc).__name__})") from None
    if r.status_code in (401, 403):
        raise ValueError("Serper refused the key: check SERPER_API_KEY in .env")
    if not r.ok:
        raise ValueError(f"Serper error {r.status_code}: {r.text[:200]}")
    return [{**item, "link": real_url(item)} for item in r.json().get("organic", [])]


def real_url(item: dict) -> str:
    """Result address, or "" if unknown.

    Google often hides it behind a google.com/goto page that we do not try to open. For group links
    the visible breadcrumb ("https://t.me › name") is the full address; for other pages it is not.
    """
    url = item.get("link", "")
    if "google.com/goto" not in url:
        return url
    shown = item.get("displayedLink", "").replace(" › ", "/")
    return shown if "..." not in shown and normalize(shown) else ""


def fetch(url: str) -> str | None:
    """HTML of a public page, or None if it is unavailable or not HTML."""
    host = _host(url)
    if paused_until(host):
        return None
    _wait_turn(url)
    if paused_until(host):  # refused while this request was waiting
        return None
    try:
        with requests.get(url, headers=HEADERS, timeout=PAGE_SECONDS, stream=True,
                          proxies=_proxies) as r:
            if r.status_code == 429:
                _refused(host, r.headers.get("Retry-After"))
            if r.status_code != 200 or "html" not in r.headers.get("Content-Type", ""):
                return None
            body, end = b"", time.monotonic() + PAGE_SECONDS
            for chunk in r.iter_content(65536):
                body += chunk
                if len(body) > MAX_BYTES or time.monotonic() > end:
                    break
        return body.decode("utf-8", "replace")
    except requests.RequestException:
        return None


def _og_title(page: str) -> str:
    m = re.search(r'<meta property="og:title" content="([^"]*)"', page)
    return html.unescape(m[1]).strip() if m else ""


def check(link: GroupLink) -> Check | None:
    """Look at the public preview, without joining. None means "could not tell"."""
    if link.platform == FACEBOOK:
        return None  # login wall: manual check only
    page = fetch(link.url)
    if page is None:
        return None
    if link.platform == TELEGRAM:
        return _check_telegram(link, page)
    if "og:title" not in page:
        return None
    name = _og_title(page)  # WhatsApp leaves it empty for a dead invite
    return Check(bool(name), name or None)


def _check_telegram(link: GroupLink, page: str) -> Check | None:
    if "og:title" not in page:
        return None
    extra = re.search(r'<div class="tgme_page_extra">([^<]*)', page)
    if not extra or not re.search(r"\d.*(member|subscriber)", extra[1]):
        return Check(False)  # does not exist, or is a person's account
    last = None
    if link.uid.startswith("@") and "subscriber" in extra[1]:
        times = re.findall(r'<time[^>]*datetime="([^"]+)"', fetch(link.url.replace("t.me/", "t.me/s/")) or "")
        if times:
            last = max(datetime.fromisoformat(t).astimezone().date() for t in times)
    return Check(True, _og_title(page) or None, last)
