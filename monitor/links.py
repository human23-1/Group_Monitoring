"""Turn any group link into one canonical (platform, uid, url).

The uid is what prevents duplicates, so every spelling of a link must produce the same one.
Links that point to a person (wa.me, t.me/+phone) are rejected: no personal data is stored.
"""
import re
from typing import NamedTuple
from urllib.parse import parse_qs, urlsplit

TELEGRAM, WHATSAPP, FACEBOOK = "Telegram", "WhatsApp", "Facebook"

_TG_HOSTS = {"t.me", "telegram.me", "telegram.dog"}
_TG_RESERVED = {
    "share", "addstickers", "addemoji", "addtheme", "addlist", "proxy", "socks", "login",
    "setlanguage", "contact", "boost", "invoice", "giftcode", "confirmphone", "joinchat",
}
_FB_RESERVED = {"feed", "discover", "joins", "create", "search", "notifications"}


class GroupLink(NamedTuple):
    platform: str
    uid: str
    url: str


def normalize(raw: str) -> GroupLink | None:
    """Return the canonical link, or None if it is not a supported public group/channel."""
    raw = (raw or "").strip().strip("<>()[]\"'").rstrip(".,;!")
    if not raw:
        return None
    if "://" not in raw:
        raw = "https://" + raw
    try:
        parts = urlsplit(raw)
        host = (parts.hostname or "").lower().removeprefix("www.")
    except ValueError:
        return None
    path = [p for p in parts.path.split("/") if p]
    query = parse_qs(parts.query)

    if parts.scheme.lower() == "tg":
        if host == "resolve":
            return _telegram_name(query.get("domain", [""])[0])
        if host == "join":
            return _telegram_invite(query.get("invite", [""])[0])
        return None
    if host in _TG_HOSTS:
        return _telegram(path)
    if host.endswith(".t.me"):
        return _telegram_name(host.removesuffix(".t.me"))
    if host == "chat.whatsapp.com" or (parts.scheme.lower() == "whatsapp" and host == "chat"):
        return _whatsapp(path, query)
    if host == "whatsapp.com" and len(path) >= 2 and path[0].lower() == "channel":
        code = path[1]
        if re.fullmatch(r"[A-Za-z0-9]{10,}", code):
            return GroupLink(WHATSAPP, "channel:" + code, f"https://whatsapp.com/channel/{code}")
        return None
    if host in {"facebook.com", "fb.com"} or host.endswith(".facebook.com"):
        return _facebook(path)
    return None


def _telegram(path: list[str]) -> GroupLink | None:
    if not path:
        return None
    first = path[0]
    if first.startswith("+"):
        return _telegram_invite(first[1:])
    if first.lower() == "joinchat":
        return _telegram_invite(path[1]) if len(path) > 1 else None
    if first.lower() == "s":  # t.me/s/name is the web preview of t.me/name
        return _telegram_name(path[1]) if len(path) > 1 else None
    return _telegram_name(first)


def _telegram_name(name: str) -> GroupLink | None:
    name = name.lower()  # usernames are case-insensitive
    if not re.fullmatch(r"[a-z][a-z0-9_]{3,31}", name):
        return None
    if name in _TG_RESERVED or name.endswith("bot"):
        return None
    return GroupLink(TELEGRAM, "@" + name, f"https://t.me/{name}")


def _telegram_invite(code: str) -> GroupLink | None:
    # All-digit codes are phone numbers, i.e. a person.
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,}", code) or code.isdigit():
        return None
    return GroupLink(TELEGRAM, "+" + code, f"https://t.me/+{code}")


def _whatsapp(path: list[str], query: dict) -> GroupLink | None:
    if path and path[0].lower() == "invite":
        path = path[1:]
    code = path[0] if path else query.get("code", [""])[0]
    if not re.fullmatch(r"[A-Za-z0-9_-]{18,}", code):
        return None
    return GroupLink(WHATSAPP, code, f"https://chat.whatsapp.com/{code}")


def _facebook(path: list[str]) -> GroupLink | None:
    if len(path) < 2 or path[0].lower() != "groups":
        return None
    slug = path[1].lower()
    if slug in _FB_RESERVED or not re.fullmatch(r"[\w.\-]+", slug):
        return None
    return GroupLink(FACEBOOK, slug, f"https://www.facebook.com/groups/{slug}")
