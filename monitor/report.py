"""Weekly Excel report for the client, in Brazilian Portuguese."""
from collections import Counter
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import catalog, db
from .links import FACEBOOK, TELEGRAM, WHATSAPP

HEAD_FILL = PatternFill("solid", fgColor="1F4E78")
STATUS_FILL = {
    db.ATIVO: PatternFill("solid", fgColor="C6EFCE"),
    db.NAO_VERIFICADA: PatternFill("solid", fgColor="FFEB9C"),
    db.INATIVO: PatternFill("solid", fgColor="FFC7CE"),
}


def select(grupos, hoje: date) -> list[dict]:
    """Groups to report; the ones with a reason in "revisar" are not ready for the client. "novo" means never delivered in an earlier report.

    Unchecked groups are held back. Inactive ones appear only if already delivered,
    so the client learns that a link they have has died. Prep-course and study-material groups that the
    automatic search saved before a filter was improved are left out too; hand-picked ones stay.
    """
    shown = []
    for g in grupos:
        novo = g["entregue_em"] in (None, str(hoje))
        if g["status"] == db.PENDENTE or (g["status"] == db.INATIVO and novo):
            continue
        tipo = catalog.tipo(g["nome"], g["uid"])
        automatic = novo and g["origem"] == db.AUTOMATICO and g["revisao"] is None
        if automatic and (tipo in catalog.DESCARTADOS or catalog.outside_region(catalog.full_name(g["nome"], g["uid"]))):
            continue
        revisar = catalog.review_reason(tipo, g["concursos"], hoje) if automatic else g["revisao"] or None
        shown.append({**g, "novo": novo, "tipo": tipo, "revisar": revisar})
    order = {s: i for i, s in enumerate(db.STATUS)}
    shown.sort(key=lambda g: (g["status"] == db.INATIVO, catalog.TIPOS.index(g["tipo"]),
                              order[g["status"]], not g["novo"], g["id"]))
    return shown


def build(conn, folder, hoje=None, final=False, conferidos=False) -> tuple[Path, list[dict]]:
    """Write the report. "conferidos" keeps only manually approved groups and marks nothing as delivered."""
    if final and conferidos:
        raise ValueError("escolha final ou conferidos")
    hoje = hoje or date.today()
    todos = select(db.load_grupos(conn, hoje), hoje)
    if conferidos:
        todos = [g for g in todos if g["revisao"] == ""]
    grupos = [g for g in todos if not g["revisar"]]
    revisar = [g for g in todos if g["revisar"]]
    used = {c["id"] for g in grupos for c in g["concursos"]}
    concursos = [c for c in conn.execute("SELECT * FROM concursos ORDER BY uf, nome")
                 if c["id"] in used
                 or (not conferidos and c["etapa"] != db.A_CONFIRMAR and (c["validade"] or "9999") >= str(hoje))]

    wb = Workbook()
    _resumo(wb.active, grupos, concursos, hoje)
    _table(wb.create_sheet("Grupos"),
           [("Grupo", 38), ("Link", 44), ("Plataforma", 12), ("Tipo", 20), ("UF", 9), ("Concurso", 40), ("Etapa", 16),
            ("Status", 36), ("Última atividade", 16), ("Verificado em", 14), ("Novo", 8)],
           [[g["nome"], g["url"], g["plataforma"], g["tipo"], _join(g, "uf"), _join(g, "nome"), _join(g, "etapa"),
             g["status"], _date(g["ultima_atividade"]), _date(g["verificado_em"]),
             "Sim" if g["novo"] else "Não"] for g in grupos])
    if revisar and not final:  # for you, not for the client
        _table(wb.create_sheet("Revisar"),
               [("Grupo", 38), ("Link", 44), ("Concurso", 34), ("Etapa", 16), ("Motivo", 60)],
               [[g["nome"], g["url"], _join(g, "nome"), _join(g, "etapa"), g["revisar"]] for g in revisar])
    _table(wb.create_sheet("Concursos"),
           [("Concurso", 40), ("Órgão", 30), ("Banca", 18), ("UF", 8), ("Etapa", 16),
            ("Validade até", 13), ("Tipo de fonte", 14), ("Fonte", 50), ("Atualizado em", 14)],
           [[c["nome"], c["orgao"], c["banca"], c["uf"], c["etapa"],
             _date(c["validade"]), _source_kind(c["fonte_oficial"]), c["fonte_oficial"],
             _date(c["atualizado_em"])] for c in concursos])

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"grupos_concursos_{hoje}{'' if final else '_conferidos' if conferidos else '_rascunho'}.xlsx"
    wb.save(path)
    if final:  # only after the file was really written
        conn.executemany("UPDATE grupos SET entregue_em = ? WHERE id = ? AND entregue_em IS NULL",
                         [(str(hoje), g["id"]) for g in grupos])
    return path, grupos


def _source_kind(url) -> str:
    return "Nenhuma" if not url else "Oficial" if catalog.OFICIAL.match(url) else "Notícia"


def _join(grupo, field) -> str:
    return "; ".join(dict.fromkeys(c[field] for c in grupo["concursos"]))


def _date(text):
    return date.fromisoformat(text) if text else None


def _put(ws, row, col, value):
    if isinstance(value, str):
        value = ILLEGAL_CHARACTERS_RE.sub("", value)
    cell = ws.cell(row, col, value)
    if isinstance(value, str):
        cell.data_type = "s"  # a group named "=..." must stay text, not become a formula
    if isinstance(value, date):
        cell.number_format = "dd/mm/yyyy"
    return cell


def _header(ws, row, titles):
    for col, title in enumerate(titles, 1):
        cell = _put(ws, row, col, title)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = HEAD_FILL
        cell.alignment = Alignment(vertical="center", wrap_text=True)


def _table(ws, columns, rows):
    _header(ws, 1, [title for title, _ in columns])
    for col, (_, width) in enumerate(columns, 1):
        ws.column_dimensions[get_column_letter(col)].width = width
    for r, row in enumerate(rows, 2):
        for c, value in enumerate(row, 1):
            cell = _put(ws, r, c, value)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if isinstance(value, str) and value.startswith(("https://", "http://")):
                cell.hyperlink = value
                cell.font = Font(color="0563C1", underline="single")
            elif columns[c - 1][0] == "Status":
                cell.fill = STATUS_FILL[value]
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{len(rows) + 1}"


def _resumo(ws, grupos, concursos, hoje):
    ws.title = "Resumo"
    ws.sheet_view.showGridLines = False
    for col, width in zip("ABCDE", (34, 18, 26, 12, 12)):
        ws.column_dimensions[col].width = width
    _put(ws, 1, 1, "Monitoramento de grupos de concursos").font = Font(bold=True, size=14)
    _put(ws, 2, 1, f"Relatório de {hoje:%d/%m/%Y}")

    validos = [g for g in grupos if g["status"] != db.INATIVO]
    facts = [("Grupos com link válido", len(validos)),
             ("Novos nesta entrega", sum(g["novo"] for g in validos)),
             ("Concursos com etapa indicada", sum(c["etapa"] != db.A_CONFIRMAR for c in concursos))]
    for r, (label, value) in enumerate(facts, 4):
        _put(ws, r, 1, label)
        _put(ws, r, 2, value).font = Font(bold=True)

    shown = (db.ATIVO, db.NAO_VERIFICADA, db.INATIVO)
    titles = ["Ativo confirmado", "Atividade não verificada", "Inativo", "Total"]

    def block(row, title, keys, counts):
        _header(ws, row, [title, *titles])
        for key in keys:
            row += 1
            values = [counts[key, s] for s in shown]
            for col, value in enumerate([key, *values, sum(values)], 1):
                _put(ws, row, col, value)
        return row + 2

    row = block(8, "Plataforma", (TELEGRAM, WHATSAPP, FACEBOOK),
                Counter((g["plataforma"], g["status"]) for g in grupos))
    by_uf = Counter((uf, g["status"]) for g in grupos
                    for uf in ({c["uf"] for c in g["concursos"]} or {"Não identificada"}))
    keys = [k for k in (*db.UFS, "Não identificada") if any(uf == k for uf, _ in by_uf)]
    row = block(row, "UF (BR = nacional)", keys, by_uf)
    for note in ("Um grupo ligado a concursos de várias UFs é contado em cada uma delas.",
                 f"Ativo confirmado: atividade vista nos últimos {db.DIAS_ATIVO} dias."):
        _put(ws, row, 1, note).font = Font(italic=True, color="666666")
        row += 1
