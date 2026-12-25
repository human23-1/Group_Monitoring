from datetime import date, timedelta

import pytest
from openpyxl import load_workbook

from monitor import db, report
from monitor.importer import import_csv
from monitor.links import normalize

HOJE = date(2026, 12, 28)
WA = "AbCdEfGhIjKlMnOpQrStUv"


@pytest.fixture
def conn():
    with db.connect(":memory:") as c:
        yield c


def ago(days):
    return HOJE - timedelta(days=days)


@pytest.mark.parametrize("raw, uid", [
    ("https://t.me/AprovadosTJSP", "@aprovadostjsp"),
    ("t.me/s/aprovadostjsp?before=10", "@aprovadostjsp"),
    ("https://telegram.me/aprovadostjsp/123", "@aprovadostjsp"),
    ("https://aprovadostjsp.t.me", "@aprovadostjsp"),
    ("tg://resolve?domain=AprovadosTJSP", "@aprovadostjsp"),
    ("https://t.me/joinchat/AAAAAEabcDEF123456", "+AAAAAEabcDEF123456"),
    ("https://t.me/+AAAAAEabcDEF123456", "+AAAAAEabcDEF123456"),
    (f"https://chat.whatsapp.com/{WA}?mode=ac_t", WA),
    (f"chat.whatsapp.com/invite/{WA}.", WA),
    (f"whatsapp://chat?code={WA}", WA),
    ("https://www.whatsapp.com/channel/0029VaAbCdEfGh", "channel:0029VaAbCdEfGh"),
    ("https://m.facebook.com/groups/ConcursoGO/permalink/1/", "concursogo"),
])
def test_same_group_same_uid(raw, uid):
    found = normalize(raw)
    assert found.uid == uid
    assert normalize(found.url) == found


@pytest.mark.parametrize("raw", [
    "", "https://example.com/x", "https://wa.me/5511999999999", "https://t.me/+5511999999999",
    "https://t.me/share/url?url=x", "https://t.me/c/123/4", "https://t.me/some_bot",
    "https://facebook.com/groups/feed", "https://facebook.com/someone", "http://[bad",
    "https://eviltelegram.me/abcde", "https://notfacebook.com/groups/abc",
])
def test_rejected(raw):
    assert normalize(raw) is None


def test_duplicate_updates_and_keeps_discovery_date(conn):
    a = db.save_concurso(conn, "TJ-SP Escrevente 2025", "SP", "homologacao", hoje=ago(9))
    b = db.save_concurso(conn, "TRT 2025", "BR", "Posse", hoje=HOJE)
    first, new = db.save_grupo(conn, "t.me/Grupo_TJ", "Old", concurso_id=a, hoje=ago(9))
    again, new2 = db.save_grupo(conn, "https://t.me/s/grupo_tj", "Name", concurso_id=b, hoje=HOJE)
    assert (new, new2) == (True, False) and first == again
    [g] = db.load_grupos(conn, HOJE)
    assert g["descoberto_em"] == str(ago(9)) and g["nome"] == "Name" and len(g["concursos"]) == 2


def test_concurso_stage_change_drops_old_source(conn):
    a = db.save_concurso(conn, "Polícia Civil 2025", "GO", "Homologação", fonte_oficial="https://do.go")
    assert a == db.save_concurso(conn, "policia  civil 2025", "go", "Homologação")
    assert conn.execute("SELECT fonte_oficial FROM concursos").fetchone()[0] == "https://do.go"
    db.save_concurso(conn, "Polícia Civil 2025", "GO", "Convocação")
    assert tuple(conn.execute("SELECT etapa, fonte_oficial FROM concursos").fetchone()) == ("Convocação", None)


def status_after(conn, *checks):
    gid, _ = db.save_grupo(conn, "t.me/grupo_x", hoje=ago(99))
    for when, valid, last in checks:
        db.save_check(conn, gid, valid, last, when)
    return db.load_grupos(conn, HOJE)[0]["status"]


@pytest.mark.parametrize("checks, expected", [
    ([], db.PENDENTE),
    ([(HOJE, True, None)], db.NAO_VERIFICADA),
    ([(HOJE, True, ago(30))], db.ATIVO),
    ([(HOJE, True, ago(31))], db.INATIVO),
    ([(HOJE, False, None)], db.INATIVO),
    ([(ago(7), True, ago(8)), (HOJE, True, None)], db.ATIVO),            # evidence kept
    ([(ago(40), True, ago(41)), (HOJE, True, None)], db.NAO_VERIFICADA),  # evidence expired
    ([(ago(1), True, ago(2)), (HOJE, False, None)], db.INATIVO),
])
def test_status(conn, checks, expected):
    assert status_after(conn, *checks) == expected


@pytest.mark.parametrize("encoding", ["utf-8-sig", "cp1252"])
def test_import(conn, tmp_path, encoding):
    f = tmp_path / "g.csv"
    f.write_text(
        "link;nome;concurso;uf;etapa;link_valido;ultima_atividade\n"
        "t.me/grupo_a;Grupo A;Saúde 2025;DF;Convocação;;20/12/2026\n"
        "t.me/s/Grupo_A;;;;;;\n"
        f"https://chat.whatsapp.com/{WA};B;Saúde 2025;DF;Convocação;não;\n"
        ";;Só concurso 2025;SP;Posse;;\n"
        "t.me/grupo_c;C;Outro 2025;RJ;Posse;;\n"
        "t.me/grupo_d;D;Novo 2025;SP;Posse;;31/12/2026\n", encoding=encoding)
    r = import_csv(conn, f, HOJE)
    assert (r["novos"], r["existentes"], r["concursos"]) == (2, 1, 1)
    assert [line for line, _ in r["erros"]] == [6, 7]
    # a failed row leaves nothing behind
    assert conn.execute("SELECT COUNT(*) FROM concursos").fetchone()[0] == 2
    assert [g["status"] for g in db.load_grupos(conn, HOJE)] == [db.ATIVO, db.INATIVO]


def test_report(conn, tmp_path):
    c = db.save_concurso(conn, "Saúde 2025", "DF", "Posse")
    ids = {}
    for name in ("ativo", "morto", "pendente"):
        ids[name], _ = db.save_grupo(conn, f"t.me/grupo_{name}", f"={name}\x07", concurso_id=c)
    db.save_check(conn, ids["ativo"], True, ago(1), HOJE)
    db.save_check(conn, ids["morto"], False, hoje=HOJE)

    draft, _ = report.build(conn, tmp_path, HOJE)
    assert "rascunho" in draft.name
    assert conn.execute("SELECT COUNT(entregue_em) FROM grupos").fetchone()[0] == 0

    for _ in range(2):  # repeating the final report on the same day keeps "Novo"
        path, _ = report.build(conn, tmp_path, HOJE, final=True)
        ws = load_workbook(path)["Grupos"]
        rows = list(ws.iter_rows(min_row=2, values_only=True))
        assert len(rows) == 1 and rows[0][0] == "=ativo" and rows[0][-1] == "Sim"
        assert ws["A2"].data_type == "s"  # text, not a formula

    # next week: the delivered group died, so the client is told, and it is not new
    later = HOJE + timedelta(days=7)
    db.save_check(conn, ids["ativo"], False, hoje=later)
    _, shown = report.build(conn, tmp_path, later, final=True)
    assert [(g["status"], g["novo"]) for g in shown] == [(db.INATIVO, False)]


def test_report_leaves_out_prep_courses_found_automatically(conn):
    for i, origem in enumerate(("busca automática", "manual")):
        gid, _ = db.save_grupo(conn, f"t.me/grupo_{i}", "PM BA - Focus Concursos", origem)
        db.save_check(conn, gid, True, None, HOJE)
    assert [g["origem"] for g in report.select(db.load_grupos(conn, HOJE), HOJE)] == ["manual"]


def test_manual_check_wins_over_the_automatic_rules(conn, tmp_path):
    concurso = db.save_concurso(conn, "PF 2025", "BR", "Homologação", hoje=HOJE)
    for i, revisao in enumerate(("", "Etapa ainda é o TAF", None)):
        gid, _ = db.save_grupo(conn, f"t.me/aprovados_{i}", f"Aprovados PF {i}", db.AUTOMATICO, concurso, HOJE)
        db.save_check(conn, gid, True, HOJE, HOJE)
        conn.execute("UPDATE grupos SET revisao = ? WHERE id = ?", (revisao, gid))
    _, main = report.build(conn, tmp_path, HOJE, conferidos=True)
    assert [g["nome"] for g in main] == ["Aprovados PF 0"]
    assert not conn.execute("SELECT 1 FROM grupos WHERE entregue_em IS NOT NULL").fetchone()
    _, main = report.build(conn, tmp_path, HOJE, final=True)
    assert [g["nome"] for g in main] == ["Aprovados PF 0", "Aprovados PF 2"]
