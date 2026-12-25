"""Find groups for one concurso: search, collect links, check each one, keep the relevant ones."""
import html
import re
from datetime import date

from . import db, web
from .catalog import ESTADOS, alias_pattern, states_named
from .links import FACEBOOK, GroupLink, normalize

LINK_RE = re.compile(
    r"(?<![\w.\-])(?:https?://)?(?:www\.|m\.|web\.|pt-br\.)?"
    r"(?:t\.me|telegram\.(?:me|dog)|chat\.whatsapp\.com|whatsapp\.com/channel|facebook\.com/groups)"
    r"/[^\s\"'<>\\)\]]+", re.I)

QUERIES = (
    'site:t.me {0}',
    '{0} aprovados grupo telegram "t.me"',
    '{0} aprovados grupo "chat.whatsapp.com"',
    '{0} grupo whatsapp convocados aprovados',
    'site:facebook.com/groups {0} aprovados',
)


def find_links(text: str) -> dict[GroupLink, None]:
    """Supported group links in a page, unique and in order."""
    text = html.unescape(text).replace("\\/", "/").replace("whatsapp. com", "whatsapp.com")
    found = (normalize(m) for m in LINK_RE.findall(text))
    return dict.fromkeys(link for link in found if link)


def default_alias(concurso: str, uf: str) -> str:
    """Concurso name without year and state: "Polícia Penal GO 2024" -> "policia penal"."""
    words = re.findall(r"[a-z0-9]+", db.plain(concurso))
    drop = {uf.lower(), "concurso", *ESTADOS.get(uf, "").split()}
    kept = [w for w in words if w not in drop and not re.fullmatch(r"(19|20)\d\d", w)]
    return " ".join(kept or words)


def is_relevant(title: str | None, aliases, uf: str) -> bool:
    """The group name must mention the concurso and must not name a different state."""
    if not title:
        return False
    text = db.plain(title).replace("_", " ")
    if not any(re.search(alias_pattern(a), text) for a in aliases if db.plain(a)):
        return False
    if uf == "BR":
        return True
    named = states_named(title)
    return not named or uf in named


def discover(conn, concurso, uf, etapa, aliases=(), fonte=None, api_key=None, pages=(), limit=50,
             hoje=None, log=print) -> int:
    """Save relevant groups and return how many are new. Without api_key only `pages` are scanned."""
    hoje = hoje or date.today()
    concurso_id = db.save_concurso(conn, concurso, uf, etapa, fonte_oficial=fonte, hoje=hoje)
    conn.commit()  # do not hold a write lock while waiting for the network
    uf = uf.strip().upper()
    aliases = [a for a in aliases if a.strip()] or [default_alias(concurso, uf)]
    seen_pages, seen_links, unnamed, novos = set(), set(), set(), 0

    for origem, title, links in _candidates(aliases, uf, api_key, pages, seen_pages, log):
        for link in links:
            if link in seen_links:
                continue
            if link.platform == FACEBOOK and title is None and link not in unnamed:
                unnamed.add(link)  # keep looking: a later result may give the group's name
                log(f"  unchecked  {link.url}")
            if link in unnamed and title is None:
                continue
            seen_links.add(link)
            result = web.check(link)
            if result and not result.valid:
                log(f"  dead       {link.url}")
                continue
            # Facebook cannot be previewed, so its search result title is the only name available.
            name = result.name if result else (title if link.platform == FACEBOOK else None)
            if not is_relevant(name, aliases, uf):
                log(f"  {'other     ' if name else 'unchecked '} {link.url}  {name or ''}")
                continue
            grupo_id, novo = db.save_grupo(conn, link.url, name, origem, concurso_id, hoje)
            if result:
                db.save_check(conn, grupo_id, True, result.last_activity, hoje)
            conn.commit()  # an interrupted search keeps what it already found
            novos += novo
            log(f"  {'SAVED     ' if novo else 'known     '} {link.url}  {name}  "
                f"[last activity: {(result and result.last_activity) or 'unknown'}]")
            if novos >= limit:
                return novos
    return novos


def _candidates(aliases, uf, api_key, pages, seen, log):
    """Yield (source url, title, links) from the given pages and then from search results."""
    for url in pages:
        yield from _scan(url, None, "", seen, log)
    if not api_key:
        return
    place = "" if uf == "BR" else f" {uf}"
    for alias in aliases:
        for template in QUERIES:
            query = template.format(alias + place)
            log(f"Search: {query}")
            for item in web.search(api_key, query):
                url, title = item["link"], item.get("title")
                text = f"{title} {item.get('snippet', '')}"
                if not url:
                    yield f"Google: {query}", None, find_links(text)
                    continue
                # Only the result for a Facebook group's own page is titled with the group's name.
                is_group_page = re.search(r"facebook\.com/groups/[^/]+/?$", url)
                yield from _scan(url, title if is_group_page else None, text, seen, log)


def _scan(url, title, text, seen, log):
    if url in seen:
        return
    seen.add(url)
    links = find_links(f"{url} {text}")
    own = normalize(url)
    if own is None:
        source = url
    elif own.uid.startswith("@"):  # public channels often post links to related groups
        source = own.url.replace("t.me/", "t.me/s/")
    else:
        source = None
    if source:
        page = web.fetch(source)
        if page is not None:
            links |= find_links(page)
        elif own is None:
            log(f"  unreadable {url}")
    yield url, title, links


def recheck(conn, hoje=None, log=print, activity=None) -> None:
    """Check every stored Telegram and WhatsApp link again."""
    hoje = hoje or date.today()
    for g in conn.execute("SELECT id, url FROM grupos WHERE plataforma <> ? ORDER BY id", (FACEBOOK,)).fetchall():
        link = normalize(g["url"])
        result = web.check(link)
        if activity and result and result.valid and not result.last_activity:
            result = result._replace(last_activity=activity(link))
        if result is None:
            log(f"  could not check {g['url']}")
            continue
        db.save_check(conn, g["id"], result.valid, result.last_activity, hoje)
        conn.commit()
        log(f"  {'ok  ' if result.valid else 'dead'} {g['url']}  {result.last_activity or ''}")
