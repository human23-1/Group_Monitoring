from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from telethon import errors

from monitor import db, report, telegram, web
from monitor.auto import Bot, telegram_queries
from monitor.links import normalize
from monitor.telegram import Reader

GROUP = normalize("t.me/aprovados_x")


@pytest.fixture
def reader(tmp_path):
    telegram.DELAY = 0
    r = Reader(tmp_path / "s", "1", "h", log=lambda *_: None)
    r.calls = []

    def answer(result):
        async def get_messages(uid, limit):
            r.calls.append(uid)
            if isinstance(result, Exception):
                raise result
            return result
        r.client.get_messages = get_messages
        return r
    yield answer
    r.loop.close()


class FakeTelegram:
    def __init__(self, results, last):
        self.results, self.last, self.stopped, self.queries = results, last, False, []

    def search(self, query):
        self.queries.append(query)
        return [(normalize("t.me/" + name), title) for name, title in self.results.get(query, [])]

    def last_activity(self, link):
        return self.last


def message(day, action=None):
    return SimpleNamespace(date=datetime(2026, 12, day, 15, tzinfo=timezone.utc), action=action)


def test_date_ignores_service_messages(reader):
    assert reader([message(20, "joined"), message(18), message(17)]).last_activity(GROUP) == date(2026, 12, 18)


def test_unknown(reader):
    assert reader([]).last_activity(GROUP) is None
    assert reader(ValueError("no such user")).last_activity(GROUP) is None


def test_invites_and_other_sites_are_not_opened(reader):
    r = reader([message(20)])
    assert r.last_activity(normalize("t.me/+AAAAAEabcDEF123456")) is None
    assert r.last_activity(normalize("whatsapp.com/channel/0029VaAbCdEfGh")) is None
    assert r.calls == []


def test_stops_when_telegram_asks_to_wait(reader):
    r = reader(errors.FloodWaitError(request=None, capture=60))
    assert r.last_activity(GROUP) is None and r.last_activity(GROUP) is None
    assert len(r.calls) == 1


@pytest.mark.parametrize("days, saved", [(3, 1), (90, 0)])
def test_bot_uses_the_date(days, saved):
    hoje = date(2026, 12, 28)
    with db.connect(":memory:") as conn:
        bot = Bot(conn, "k", hoje, log=lambda *_: None, telegram=FakeTelegram({}, hoje - timedelta(days=days)))
        bot._stage = lambda edital: ("Convocação", None, None)
        assert bot._save(GROUP, web.Check(True, "PCDF aprovados")) == saved
        assert [g["status"] for g in db.load_grupos(conn, hoje)] == [db.ATIVO] * saved


def test_telegram_is_searched_first_and_remembered(monkeypatch):
    hoje = date(2026, 12, 28)
    google = []
    monkeypatch.setattr(web, "search", lambda key, q: google.append(q) or [])
    results = {"rumo a nomeacao": [("aprovadospcdf", "@aprovados.pcdf2025"), ("mentoria_pcdf", "Mentoria PCDF"),
                                      ("tjes_aprov", "Aprovados TJ-ES"), ("macaiba_x", "Aprovados Macaíba/ RN 2022")]}
    with db.connect(":memory:") as conn:
        tg = FakeTelegram(results, hoje)
        assert Bot(conn, "k", hoje, log=lambda *_: None, telegram=tg).run(1) == 1
        assert not any("whatsapp" in q for q in google)  # Google was not needed to find groups
        for expected in (len(telegram_queries(2026)), 0):  # finishes the list once, then repeats nothing
            again = FakeTelegram(results, hoje)
            Bot(conn, "k", hoje, max_searches=0, log=lambda *_: None, telegram=again).run(9)
            assert len(again.queries) == expected
        rows = {g["nome"]: g for g in report.select(db.load_grupos(conn, hoje), hoje)}
        assert set(rows) == {"@aprovados.pcdf2025", "Aprovados Macaíba/ RN 2022"}
        assert rows["@aprovados.pcdf2025"]["concursos"][0]["nome"] == "PCDF 2025"
        assert rows["Aprovados Macaíba/ RN 2022"]["concursos"][0]["uf"] == "RN"


def test_search_result_is_read_without_another_lookup(reader):
    r = reader([message(20)])
    chat = SimpleNamespace(username="Aprovados_X", title="T")

    class Client:
        get_messages = staticmethod(r.client.get_messages)

        async def __call__(self, request):
            return SimpleNamespace(chats=[chat, SimpleNamespace(username=None, title="private")])
    r.client = Client()
    assert r.search("x") == [(GROUP, "T")]
    assert r.last_activity(GROUP) == date(2026, 12, 20) and r.calls == [chat]
