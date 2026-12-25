import time
from datetime import date

import pytest
from openpyxl import load_workbook

from monitor import catalog, db, report, web
from monitor.auto import BATCH_PAUSE, Bot, read_stage, read_validity
from monitor.links import normalize

HOJE = date(2026, 12, 28)


@pytest.mark.parametrize("title, sigla", [
    ("🚓 PCDF Adm. - APROVADOS", "PCDF"), ("PC-DF aprovados", "PCDF"), ("Polícia Civil Distrito Federal", "PCDF"),
    ("APROVADOS TJSP SBC 2025", "TJSP"), ("Aprovados SEDF", "SEDF"), ("Aprovados SEDUC/CE", "SEDUC-CE"),
    ("Prefeitura de Goiânia - convocados", "Prefeitura de Goiânia"), ("CNU aprovados", "CNU"),
    ("Polícia Penal - Goiás", "PPGO"), ("Polícia Penal", None), ("POLÍCIA CIVIL INSCREVA-SE", None),
    ("Aprovados TJPA 2019", None), ("PCGOX", None), (None, None),
])
def test_find_orgao(title, sigla):
    found = catalog.find_orgao(title)
    assert (found and found.sigla) == sigla


def test_catalog_has_no_duplicates():
    assert len({o.sigla for o in catalog.ORGAOS}) == len(catalog.ORGAOS)
    assert {o.uf for o in catalog.ORGAOS} == set(db.UFS)


@pytest.mark.parametrize("nome, expected", [
    ("PCDF Adm. - APROVADOS", catalog.APROVADOS), ("PPGO Curso de Formação", catalog.APROVADOS),
    ("Concurso TJSP 2025", catalog.CANDIDATOS), ("Escrevente TJSP | MeuCurso", catalog.CURSO),
    ("PROJETO ESCREVENTE TJ/SP", catalog.CURSO), ("PM BA - FOCUS CONCURSOS", catalog.CURSO), ("TJ-SP Pacotaço 2024", catalog.MATERIAL),
    ("Aprovados PDF rateio", catalog.MATERIAL),
    ("PCBA IMPRENSA - 1", catalog.FORA), ("APOIO JURÍDICO PMMA", catalog.FORA), ("Alô INSS - Grupo VIP", catalog.FORA),
    ("PCGO https://drive.google.com/x", catalog.MATERIAL),
])
def test_tipo(nome, expected):
    assert catalog.tipo(nome) == expected


@pytest.mark.parametrize("nome, expected", [
    ("Delegado PCDF - Inscrições até dia 25/05", True), ("PCGO Pré-edital | Turma", True),
    ("Futuros policiais PPGO", True), ("Concurso PCDF", False), ("Aprovados PCDF rumo à posse", False),
])
def test_early_stage(nome, expected):
    assert catalog.early_stage(nome) is expected


def test_too_old():
    assert catalog.too_old("TJSP 2019", 2026) and not catalog.too_old("TJSP 2019/2025", 2026)
    assert not catalog.too_old("TJSP 2020", 2026) and not catalog.too_old("TJSP", 2026)


@pytest.mark.parametrize("title, outside", [
    ("CONCURSO IBGE RJ 2026 - PSS", True), ("APM aprovados ibge ACRE", True), ("Aprovados TJAA TRT MT", True),
    ("TRT4 RS - CONCURSO 2026", True), ("Aprovados TRF-6 TI", True), ("TRF2 - APROVADOS", True),
    ("Comissão de aprovados TRF 4", True), ("Aprovados PCMG", True), ("Aprovados TRF 1", False),
    ("Aprovados na Policia Judicial/TRT-PB", False), ("Concurso Banco do Brasil", False), ("CNU 2 ANS", False),
    ("CADASTRO RESERVA DO INSS", False), ("OFICIAL - Quebra da Cláusula 13.7 - PCPR", True), ("EBSERH NACIONAL", False),
    ("Aprovados TRT 2 e TRT 4", False), ("PF 2025 - Aprovados do Ceará", False),
])
def test_outside_region(title, outside):
    assert catalog.outside_region(title) is outside


@pytest.mark.parametrize("title, uf", [
    ("APROVADOS ITUMBIARA", "GO"), ("Aprovados Câmara de Anápolis 2024", "GO"), ("CONCURSO TCM-SP - RUMO À NOMEAÇÃO", "SP"),
    ("CONCURSO CGDF - RUMO À NOMEAÇÃO", "DF"), ("APROVADOS - IFRN - 2024", "RN"), ("Aprovados PMESP 2021", "SP"),
    ("Concurso PF - Aprovados do Ceará", "CE"),
])
def test_state_is_read_from_the_name(title, uf):
    assert catalog.read_edital(title).orgao.uf == uf


@pytest.mark.parametrize("title, expected", [
    ("CLASSIFICADOS GOIÂNIA", catalog.FORA), ("CLASSIFICADOS E EMPREGOS NATAL-RN", catalog.FORA),
    ("Classificados PCPB", catalog.APROVADOS), ("Classificados concurso Natal", catalog.APROVADOS),
    ("Classificados PSS IBGE Goiânia/GO", catalog.APROVADOS),
])
def test_classified_ads_are_not_aprovados(title, expected):
    assert catalog.tipo(title) == expected


def test_telegram_username_helps():
    assert catalog.tipo("Estudos PMPI", "@aprovadospmpi") == catalog.CANDIDATOS
    assert catalog.read_edital("CONCURSOS - EBSERH NACIONAL").orgao.uf == "BR"
    name = catalog.full_name("CONCURSOS NACIONAL", "@aprovados_ebserh2023")
    assert catalog.read_edital(name).nome == "EBSERH 2023" and catalog.tipo("x", "@aprovadospcdf") == catalog.APROVADOS
    assert catalog.find_orgao(catalog.full_name("spam", "@k_pcdf5aab")) is None


def item(title, link=""):
    return {"link": link, "title": title, "snippet": ""}


@pytest.mark.parametrize("title, nome", [
    ("PCDF Adm. - APROVADOS | Gestores e Analistas", "PCDF Administrativo"), ("PCBA 2022", "PCBA 2022"),
    ("Aprovados PCRN 21", "PCRN 2021"), ("CNU 2 - Ministério da Defesa", "CNU 2025"), ("PC-BA", "PCBA"),
    ("APROVADOS TJSP SBC 2025", "TJSP 2025"), ("Classificados PSS IBGE", "IBGE Temporário (PSS)"),
])
def test_read_edital(title, nome):
    assert catalog.read_edital(title).nome == nome


def stage(title, *items):
    return read_stage(catalog.read_edital(title), list(items), HOJE)


OFFICIAL = "https://www.df.gov.br/x"
UNKNOWN = (db.A_CONFIRMAR, None)


def test_stage_needs_evidence_about_the_exact_concurso():
    adm = "PCDF Adm aprovados"
    assert stage(adm, item("PCDF administrativo 2026: resultado homologado", OFFICIAL)) == ("Homologação", OFFICIAL)
    assert stage(adm, item("PCDF convoca agentes 2026", OFFICIAL)) == UNKNOWN              # other career
    assert stage(adm, item("PCDF administrativo homologado em 2016", OFFICIAL)) == UNKNOWN  # older concurso
    assert stage("PCBA 2022", item("PCBA 2026 convoca", OFFICIAL)) == UNKNOWN               # other year
    assert stage("PCBA 2022", item("TJBA 2022 convoca", OFFICIAL)) == UNKNOWN               # other institution


def test_cnu_editions_are_not_mixed():
    assert stage("CNU 2", item("CNU 1 convoca aprovados; CNU 2 em 2025", OFFICIAL)) == UNKNOWN
    assert stage("CNU 2", item("CPNU 2: publicadas 500 nomeações, governo convoca", OFFICIAL)) == ("Convocação", OFFICIAL)


def in_snippet(text, link):
    return {"link": link, "title": text[:3], "snippet": text}


def test_publication_year_and_gazettes_prove_nothing():
    gazette = "https://diariooficial.rn.gov.br/12021-03-27.pdf"
    assert stage("PCRN 21", {**item("PCRN convoca aprovados", gazette), "date": "27 de mar. de 2021"}) == UNKNOWN
    assert stage("PCRN 21", in_snippet("Diário: PCRN 2021 convoca", gazette)) == UNKNOWN


def test_headline_is_enough():
    link = "https://news.example/"
    assert stage("PCDF Adm", {**item("Concurso PCDF Administrativo: resultado final homologado!", link),
                              "date": "15 de jan. de 2026"}) == ("Homologação", link)


def test_one_mention_is_weak_evidence_and_two_are_enough():
    a, b = in_snippet("PCBA 2022 nomeia 712", "https://a.example/"), in_snippet("Em 2022 PCBA convoca aprovados", "")
    assert stage("PCBA 2022", a) == UNKNOWN
    assert stage("PCBA 2022", a, a) == UNKNOWN
    assert stage("PCBA 2022", a, b) == ("Convocação", "https://a.example/")


@pytest.mark.parametrize("text", ["convoca para as provas", "candidatos cobram nomeação", "prevê a nomeação de 150",
                                  "sem data de convocação", "após a sua homologação, convocará os aprovados",
                                  "o resultado será homologado"])
def test_wanted_or_earlier_steps_are_not_a_stage(text):
    assert stage("PCBA 2022", item(f"PCBA 2022 {text}", OFFICIAL)) == UNKNOWN


@pytest.mark.parametrize("text, expected", [
    ("validade prorrogada até outubro de 2026", date(2026, 10, 31)), ("válido até 11 de outubro de 2026", date(2026, 10, 11)),
    ("validade do concurso vai até 05/03/2027", date(2027, 3, 5)), ("inscrições até 10 de maio de 2026", None),
    ("certidão válida até 18/04/2021", None),
])
def test_read_validity(text, expected):
    assert read_validity(catalog.read_edital("PCRN 21"), [item(f"PCRN 2021 {text}")], HOJE) == expected


@pytest.mark.parametrize("tipo, etapa, validade, needs_review", [
    (catalog.APROVADOS, db.A_CONFIRMAR, None, False), (catalog.CANDIDATOS, "Convocação", None, False),
    (catalog.CANDIDATOS, db.A_CONFIRMAR, None, True), (catalog.APROVADOS, "Convocação", "2026-10-11", True),
    (catalog.APROVADOS, "Convocação", "2027-10-11", False),
])
def test_review_reason(tipo, etapa, validade, needs_review):
    assert bool(catalog.review_reason(tipo, [{"etapa": etapa, "validade": validade, "nome": "X", "orgao": "X"}], HOJE)) is needs_review


@pytest.fixture
def net(monkeypatch):
    """Fake internet: five links appear in every search."""
    checks = {
        "t.me/aaa_curso": web.Check(True, "Mentoria PCDF"),
        "t.me/aaa_velho": web.Check(True, "PCDF turma", date(2026, 10, 1)),
        "t.me/aaa_outro": web.Check(True, "Receitas"),
        "t.me/aaa_geral": web.Check(True, "Concurso PCDF"),
        "t.me/aaa_aprov": web.Check(True, "PCDF aprovados", date(2026, 12, 27)),
    }
    by_link = {normalize(k): v for k, v in checks.items()}
    queries = []

    def search(key, q):
        queries.append(q)
        return [] if q.startswith("concurso ") else [item(" ".join(checks))]
    monkeypatch.setattr(web, "search", search)
    monkeypatch.setattr(web, "check", by_link.get)
    return queries


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """No pause left from another test, and a fake clock so that waiting takes no time."""
    now = [1_800_000_000.0]
    monkeypatch.setattr(time, "time", lambda: now[0])
    monkeypatch.setattr(time, "sleep", lambda s: now.__setitem__(0, now[0] + max(s, 0)))
    web._paused.clear()
    web.refusals.clear()
    return now


def names(conn):
    return [g["nome"] for g in db.load_grupos(conn, HOJE)]


def test_run_stops_at_the_number_and_takes_aprovados_first(net):
    with db.connect(":memory:") as conn:
        assert Bot(conn, "k", HOJE, log=lambda *_: None).run(1) == 1
        assert names(conn) == ["PCDF aprovados"]


def test_run_filters_and_respects_the_budget(net):
    with db.connect(":memory:") as conn:
        bot = Bot(conn, "k", HOJE, max_searches=10, log=lambda *_: None)
        assert bot.run(50) == 1 and bot.searches == len(net) <= 10
        assert names(conn) == ["PCDF aprovados", "Concurso PCDF"]
        # the next run continues with institutions not searched yet
        first = bot._order()[0]
        assert first.sigla not in [r[0] for r in conn.execute("SELECT sigla FROM orgaos WHERE buscado_em IS NOT NULL")]
        assert Bot(conn, "k", HOJE, max_searches=10, log=lambda *_: None).run(50) == 0  # no duplicates


WA = [f"https://chat.whatsapp.com/AbCdEfGhIjKlMnOpQr{i:04}" for i in range(50)]


@pytest.fixture
def whatsapp(monkeypatch):
    """Fake internet: PCDF search gives 50 WhatsApp links. `refuse` lists the check numbers answered with 429."""
    state = {"refuse": set(), "checks": []}

    def search(key, q):
        return [item(" ".join(WA))] if q.startswith("PCDF aprovados") else []

    def check(link):
        if web.paused_until(web.WHATSAPP_HOST):
            return None
        state["checks"].append((time.time(), link.url))
        if len(state["checks"]) in state["refuse"]:
            web._refused(web.WHATSAPP_HOST, None)
            return None
        return web.Check(True, "PCDF aprovados")
    monkeypatch.setattr(web, "search", search)
    monkeypatch.setattr(web, "check", check)
    monkeypatch.setattr(catalog, "ORGAOS", catalog.ORGAOS[:2])
    return state


def test_batches_with_pauses(whatsapp, clock):
    start = clock[0]
    with db.connect(":memory:") as conn:
        assert Bot(conn, "k", HOJE, log=lambda *_: None).run(100) == 50
    times = [t - start for t, _ in whatsapp["checks"]]
    assert [times.count(t) for t in sorted(set(times))] == [20, 20, 10]
    assert max(times) == 2 * BATCH_PAUSE
    assert len({url for _, url in whatsapp["checks"]}) == 50  # each link opened once


def test_refusal_alerts_waits_and_continues(whatsapp, clock):
    start, alerts, whatsapp["refuse"] = clock[0], [], {3}
    with db.connect(":memory:") as conn:
        assert Bot(conn, "k", HOJE, log=lambda *_: None, notify=alerts.append).run(100) == 50
    assert len(alerts) == 1 and "refusing" in alerts[0]
    later = [t for t, _ in whatsapp["checks"] if t > start]
    assert min(later) >= start + web.REFUSED_PAUSE


def test_gives_up_after_repeated_refusals_and_restart_keeps_the_pause(whatsapp):
    whatsapp["refuse"] = set(range(1, 100))
    with db.connect(":memory:") as conn:
        bot = Bot(conn, "k", HOJE, log=lambda *_: None)
        assert bot.run(5) == 0 and bot.refusals == 3 and bot.pending == 50
        web._paused.clear()  # as after closing the program
        checks = len(whatsapp["checks"])
        again = Bot(conn, "k", HOJE, log=lambda *_: None)
        again.refusals = 3
        again.run(5)
        assert len(whatsapp["checks"]) == checks


def test_refused_site_is_not_contacted_again(monkeypatch):
    calls = []

    class Refusal:
        status_code, headers = 429, {}
        __enter__ = lambda self: self
        __exit__ = lambda self, *a: None
    monkeypatch.setattr(web.requests, "get", lambda url, **k: calls.append(url) or Refusal())
    assert web.fetch("https://slow.example/1") is None and web.fetch("https://slow.example/2") is None
    assert calls == ["https://slow.example/1"] and web.refusals == ["slow.example"]


def test_old_concurso_without_known_validity_goes_to_review():
    c = {"etapa": "Convocação", "validade": None, "nome": "PCRN 2021", "orgao": "X"}
    assert "2021" in catalog.review_reason(catalog.APROVADOS, [c], HOJE)


def test_future_concurso_has_no_stage(net):
    with db.connect(":memory:") as conn:
        bot = Bot(conn, "k", HOJE, log=lambda *_: None)
        assert bot._stage(catalog.read_edital("CONCURSO PF 2027")) == UNKNOWN + (None,) and not net
    c = {"etapa": "Homologação", "validade": None, "nome": "PF 2027", "orgao": "X"}
    assert "2027" in catalog.review_reason(catalog.APROVADOS, [c], HOJE)


def test_reclassify_moves_groups_to_the_exact_concurso(monkeypatch, tmp_path):
    monkeypatch.setattr(web, "search", lambda key, q: [item("PCBA 2022 nomeia 712", "https://www.ba.gov.br/1")])
    with db.connect(":memory:") as conn:
        old = db.save_concurso(conn, "PCBA", "BA", "Posse")
        for i, nome in enumerate(("PCBA 2022", "PC-BA", "PCBA IMPRENSA")):
            gid, _ = db.save_grupo(conn, f"t.me/grupo_{i}", nome, db.AUTOMATICO, old)
            db.save_check(conn, gid, True, None, HOJE)
        Bot(conn, "k", HOJE, log=lambda *_: None).reclassify()
        shown = report.select(db.load_grupos(conn, HOJE), HOJE)
        assert [(g["nome"], g["concursos"][0]["etapa"], bool(g["revisar"])) for g in shown] == [
            ("PCBA 2022", "Convocação", False), ("PC-BA", db.A_CONFIRMAR, True)]
        # the review sheet is only in the draft
        for final in (False, True):
            path, main = report.build(conn, tmp_path, HOJE, final)
            assert ("Revisar" in load_workbook(path).sheetnames) is not final and len(main) == 1
