"""Import manually found groups and concursos from a CSV file."""
import csv
import io
from datetime import date, datetime
from pathlib import Path

from . import db

COLUNAS = ("link", "nome", "concurso", "orgao", "banca", "uf", "etapa",
           "fonte_oficial", "link_valido", "ultima_atividade", "origem")


def parse_date(text: str) -> date | None:
    if not text:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"data inválida: {text} (use DD/MM/AAAA)")


def parse_bool(text: str) -> bool | None:
    if not text:
        return None
    value = {"sim": True, "s": True, "nao": False, "n": False}.get(db.plain(text))
    if value is None:
        raise ValueError(f"link_valido deve ser sim ou não: {text}")
    return value


def read_rows(path):
    data = Path(path).read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252")  # Excel's plain "CSV" on Portuguese Windows
    header = text.split("\n", 1)[0]
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=";" if ";" in header else ",")
    fields = [(f or "").strip().lower() for f in reader.fieldnames or []]
    unknown = [f for f in fields if f not in COLUNAS]
    if unknown or not fields:
        raise ValueError(f"colunas desconhecidas: {', '.join(unknown) or '(arquivo vazio)'}")
    reader.fieldnames = fields
    for row in reader:
        yield reader.line_num, {k: (row.get(k) or "").strip() for k in COLUNAS}


def import_csv(conn, path, hoje=None) -> dict:
    """Each row is saved completely or not at all; bad rows are reported and skipped."""
    hoje = hoje or date.today()
    result = {"novos": 0, "existentes": 0, "concursos": 0, "erros": []}
    for line, row in read_rows(path):
        if not any(row.values()):
            continue
        conn.execute("SAVEPOINT linha")
        try:
            kind = _import_row(conn, row, hoje)
        except ValueError as exc:
            conn.execute("ROLLBACK TO linha")
            result["erros"].append((line, str(exc)))
        else:
            result[kind] += 1
        finally:
            conn.execute("RELEASE linha")
    return result


def _import_row(conn, row, hoje) -> str:
    concurso_id = None
    if row["concurso"]:
        concurso_id = db.save_concurso(conn, row["concurso"], row["uf"], row["etapa"], row["orgao"],
                                       row["banca"], row["fonte_oficial"], hoje)
        if not row["link"]:
            return "concursos"
    grupo_id, novo = db.save_grupo(conn, row["link"], row["nome"], row["origem"], concurso_id, hoje)
    atividade, valido = parse_date(row["ultima_atividade"]), parse_bool(row["link_valido"])
    if valido is None and atividade:
        valido = True  # seeing the activity means the link opened
    if valido is not None:
        db.save_check(conn, grupo_id, valido, atividade, hoje)
    return "novos" if novo else "existentes"
