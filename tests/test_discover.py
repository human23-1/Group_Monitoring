from datetime import date

import pytest

from monitor import db, web
from monitor.discover import default_alias, discover, find_links, is_relevant
from monitor.links import normalize

HOJE = date(2026, 12, 28)
WA = "AbCdEfGhIjKlMnOpQrStUv"


def tg(title, extra):
    return f'<meta property="og:title" content="{title}"><div class="tgme_page_extra">{extra}</div>'


@pytest.fixture
def pages(monkeypatch):
    store = {}
    monkeypatch.setattr(web, "fetch", store.get)
    return store


def test_find_links():
    text = (f'<a href="https://t.me/s/Grupo_A?x=1&amp;y=2">x</a> "https:\\/\\/chat.whatsapp.com\\/{WA}" '
            "t.me/grupo_a https://wa.me/5511999999999 https://chat.me/abcde https://fast.me/abcde")
    assert [link.uid for link in find_links(text)] == ["@grupo_a", WA]


@pytest.mark.parametrize("title, alias, uf, expected", [
    ("Aprovados POLÍCIA PENAL GO", "policia penal", "GO", True),
    ("Polícia Penal - Goiás 2024", "policia penal", "GO", True),
    ("Polícia Penal", "policia penal", "GO", True),
    ("Polícia Penal MG", "policia penal", "GO", False),
    ("Polícia Penal Minas Gerais", "policia penal", "GO", False),
    ("Estratégia Concursos", "policia penal", "GO", False),
    ("Aprovados TJSP", "TJ-SP", "SP", True),
    ("Aprovados TJ/SP", "TJ-SP", "SP", True),
    ("Trtx", "TRT", "BR", False),
    (None, "TRT", "BR", False),
])
def test_relevance(title, alias, uf, expected):
    assert is_relevant(title, [alias], uf) is expected


def test_default_alias():
    assert default_alias("Concurso Polícia Penal GO 2024", "GO") == "policia penal"


def test_checks(pages):
    pages["https://t.me/canal_x"] = tg("Canal", "23 811 subscribers")
    pages["https://t.me/s/canal_x"] = '<time datetime="2026-12-10T12:00:00+00:00"><time datetime="2026-12-20T12:00:00+00:00">'
    pages["https://t.me/grupo_x"] = tg("Grupo", "1 200 members, 30 online")
    pages["https://t.me/pessoa_x"] = tg("Fulano", "@pessoa_x")
    pages[f"https://chat.whatsapp.com/{WA}"] = '<meta property="og:title" content="" />'
    check = lambda url: web.check(normalize(url))
    assert check("t.me/canal_x") == (True, "Canal", date(2026, 12, 20))
    assert check("t.me/grupo_x") == (True, "Grupo", None)
    assert check("t.me/pessoa_x").valid is False
    assert check(f"chat.whatsapp.com/{WA}").valid is False
    assert check("t.me/sem_rede") is None  # a network problem is not a dead link


def test_discover(pages, monkeypatch):
    pages["https://t.me/ppgo_grupo"] = tg("Polícia Penal GO", "50 members")
    pages["https://t.me/ppmg_grupo"] = tg("Polícia Penal MG", "50 members")
    pages["https://blog.example/post"] = "t.me/ppgo_grupo t.me/ppmg_grupo t.me/nao_abre"
    results = [{"link": "https://blog.example/post", "title": "Post"},
               {"link": "https://www.facebook.com/groups/ppgo/posts/1", "title": "Alguém da Polícia Penal GO?"},
               {"link": "https://www.facebook.com/groups/ppgo/", "title": "Polícia Penal GO aprovados"},
               {"link": "", "title": "x", "snippet": f"Polícia Penal GO: https://chat.whatsapp. com/{WA}"}]
    pages[f"https://chat.whatsapp.com/{WA}"] = '<meta property="og:title" content="Polícia Penal GO 2" />'
    monkeypatch.setattr(web, "search", lambda key, q: results)
    with db.connect(":memory:") as conn:
        run = lambda: discover(conn, "Polícia Penal GO 2024", "go", "Convocação", api_key="k",
                               hoje=HOJE, log=lambda *_: None)
        assert (run(), run()) == (3, 0)
        assert [(g["uid"], g["status"]) for g in db.load_grupos(conn, HOJE)] == [
            ("@ppgo_grupo", db.NAO_VERIFICADA), ("ppgo", db.PENDENTE), (WA, db.NAO_VERIFICADA)]
        names = [r["nome"] for r in conn.execute("SELECT nome FROM grupos WHERE uid = 'ppgo'")]
        assert names == ["Polícia Penal GO aprovados"]  # not the title of a post


def test_page_can_be_a_channel_that_links_to_groups(pages):
    pages["https://t.me/ppgo_canal"] = tg("PPGO canal", "50 subscribers")
    pages["https://t.me/s/ppgo_canal"] = f"Entre: https://chat.whatsapp.com/{WA}"
    pages[f"https://chat.whatsapp.com/{WA}"] = '<meta property="og:title" content="PPGO aprovados" />'
    with db.connect(":memory:") as conn:
        assert discover(conn, "PPGO", "GO", "Posse", pages=["t.me/ppgo_canal"], hoje=HOJE,
                        log=lambda *_: None) == 2


@pytest.mark.parametrize("link, shown, expected", [
    ("https://a.br/x", "a.br", "https://a.br/x"),
    ("https://www.google.com/goto?url=C", "https://t.me › canal_x", "https://t.me/canal_x"),
    ("https://www.google.com/goto?url=C", "https://chat.whatsapp.com › ...", ""),
    ("https://www.google.com/goto?url=C", "https://a.br › blog", ""),
    ("https://www.google.com/goto?url=C", "2 comentários", ""),
])
def test_real_url(link, shown, expected):
    assert web.real_url({"link": link, "displayedLink": shown}) == expected
