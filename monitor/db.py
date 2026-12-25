"""SQLite storage. Status is always derived from evidence, never stored, so it cannot go stale."""
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

from .links import normalize

UFS = ("DF", "GO", "SP", "AL", "BA", "CE", "MA", "PB", "PE", "PI", "RN", "SE", "BR")  # BR = nacional
ETAPAS = ("Homologação", "Convocação", "Posse")
AUTOMATICO = "busca automática"  # origin of groups the bot found by itself
A_CONFIRMAR = "A confirmar"  # used by the automatic search when the evidence is weak
DIAS_ATIVO = 30

ATIVO = "Ativo confirmado"
NAO_VERIFICADA = "Link válido, atividade não verificada"
INATIVO = "Inativo"
PENDENTE = "Pendente de verificação"
STATUS = (ATIVO, NAO_VERIFICADA, INATIVO, PENDENTE)

SCHEMA = """
CREATE TABLE IF NOT EXISTS concursos (
    id INTEGER PRIMARY KEY,
    chave TEXT NOT NULL UNIQUE,
    nome TEXT NOT NULL,
    orgao TEXT, banca TEXT,
    uf TEXT NOT NULL,
    etapa TEXT NOT NULL,
    fonte_oficial TEXT,
    atualizado_em TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS grupos (
    id INTEGER PRIMARY KEY,
    plataforma TEXT NOT NULL,
    uid TEXT NOT NULL,
    url TEXT NOT NULL,
    nome TEXT,
    origem TEXT,
    descoberto_em TEXT NOT NULL,
    link_valido INTEGER,
    verificado_em TEXT,
    ultima_atividade TEXT,
    atividade_vista_em TEXT,
    entregue_em TEXT,
    UNIQUE (plataforma, uid)
);
CREATE TABLE IF NOT EXISTS grupo_concurso (
    grupo_id INTEGER NOT NULL REFERENCES grupos(id) ON DELETE CASCADE,
    concurso_id INTEGER NOT NULL REFERENCES concursos(id) ON DELETE CASCADE,
    PRIMARY KEY (grupo_id, concurso_id)
);
CREATE TABLE IF NOT EXISTS orgaos (
    sigla TEXT PRIMARY KEY,
    buscado_em TEXT,
    etapa TEXT, fonte TEXT, etapa_em TEXT
);
CREATE TABLE IF NOT EXISTS links (
    url TEXT PRIMARY KEY,
    situacao TEXT NOT NULL,  -- "pendente" (could not be checked yet) or "visto"
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pausas (
    site TEXT PRIMARY KEY,
    ate REAL NOT NULL  -- epoch seconds
);
CREATE TABLE IF NOT EXISTS buscas_telegram (
    texto TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS verificacoes (
    id INTEGER PRIMARY KEY,
    grupo_id INTEGER NOT NULL REFERENCES grupos(id) ON DELETE CASCADE,
    verificado_em TEXT NOT NULL,
    link_valido INTEGER NOT NULL,
    ultima_atividade TEXT
);
"""


@contextmanager
def connect(path):
    """Open the database; commit on success, roll back on error, always close."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(SCHEMA)
        for table in ("concursos", "orgaos"):  # column added after the first version
            if "validade" not in {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN validade TEXT")
        # Manual check: NULL = not checked, '' = approved, any text = the reason to hold the group back.
        if "revisao" not in {r["name"] for r in conn.execute("PRAGMA table_info(grupos)")}:
            conn.execute("ALTER TABLE grupos ADD COLUMN revisao TEXT")
        with conn:
            yield conn
    finally:
        conn.close()


def plain(text: str) -> str:
    """Lowercase, without accents or repeated spaces."""
    text = unicodedata.normalize("NFKD", text)
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).lower().split())


def save_concurso(conn, nome, uf, etapa, orgao=None, banca=None, fonte_oficial=None, hoje=None,
                  validade=None) -> int:
    """Insert or update a concurso. Empty values never erase existing ones."""
    nome = " ".join((nome or "").split())
    uf = (uf or "").strip().upper()
    etapa = {plain(e): e for e in (*ETAPAS, A_CONFIRMAR)}.get(plain(etapa or ""))
    if not nome:
        raise ValueError("concurso sem nome")
    if uf not in UFS:
        raise ValueError(f"UF inválida: {uf or '(vazia)'}")
    if etapa is None:
        raise ValueError("etapa deve ser Homologação, Convocação ou Posse")
    row = conn.execute(
        """INSERT INTO concursos (chave, nome, orgao, banca, uf, etapa, fonte_oficial, atualizado_em, validade)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT (chave) DO UPDATE SET
               orgao = COALESCE(excluded.orgao, orgao),
               banca = COALESCE(excluded.banca, banca),
               -- a source proves one stage only: drop it when the stage changes
               fonte_oficial = CASE WHEN etapa = excluded.etapa
                   THEN COALESCE(excluded.fonte_oficial, fonte_oficial)
                   ELSE excluded.fonte_oficial END,
               etapa = excluded.etapa,
               validade = COALESCE(excluded.validade, validade),
               atualizado_em = excluded.atualizado_em
           RETURNING id""",
        (f"{plain(nome)}|{uf}", nome, orgao or None, banca or None, uf, etapa,
         fonte_oficial or None, str(hoje or date.today()), str(validade) if validade else None),
    ).fetchone()
    return row["id"]


def save_grupo(conn, link, nome=None, origem=None, concurso_id=None, hoje=None) -> tuple[int, bool]:
    """Insert a group, or update the existing one. Returns (id, is_new)."""
    found = normalize(link)
    if found is None:
        raise ValueError(f"link não suportado: {link or '(vazio)'}")
    old = conn.execute(
        "SELECT id FROM grupos WHERE plataforma = ? AND uid = ?", (found.platform, found.uid)
    ).fetchone()
    if old:
        grupo_id = old["id"]
        conn.execute(
            "UPDATE grupos SET nome = COALESCE(?, nome), origem = COALESCE(origem, ?) WHERE id = ?",
            (nome or None, origem or None, grupo_id),
        )
    else:
        grupo_id = conn.execute(
            "INSERT INTO grupos (plataforma, uid, url, nome, origem, descoberto_em) VALUES (?, ?, ?, ?, ?, ?)",
            (found.platform, found.uid, found.url, nome or None, origem or None, str(hoje or date.today())),
        ).lastrowid
    if concurso_id is not None:
        conn.execute("INSERT OR IGNORE INTO grupo_concurso VALUES (?, ?)", (grupo_id, concurso_id))
        # A concurso with a known stage replaces an automatic "A confirmar" guess.
        conn.execute(
            """DELETE FROM grupo_concurso WHERE grupo_id = ?1 AND concurso_id <> ?2
               AND (SELECT etapa FROM concursos WHERE id = ?2) <> ?3
               AND concurso_id IN (SELECT id FROM concursos WHERE etapa = ?3)""",
            (grupo_id, concurso_id, A_CONFIRMAR))
    return grupo_id, old is None


def save_check(conn, grupo_id, link_valido: bool, ultima_atividade: date | None = None, hoje=None):
    """Record a check. If activity could not be seen this time, earlier evidence is kept."""
    hoje = hoje or date.today()
    if ultima_atividade and ultima_atividade > hoje:
        raise ValueError("última atividade está no futuro")
    atividade = str(ultima_atividade) if ultima_atividade else None
    conn.execute(
        "INSERT INTO verificacoes (grupo_id, verificado_em, link_valido, ultima_atividade) VALUES (?, ?, ?, ?)",
        (grupo_id, str(hoje), int(link_valido), atividade),
    )
    conn.execute("UPDATE grupos SET link_valido = ?, verificado_em = ? WHERE id = ?",
                 (int(link_valido), str(hoje), grupo_id))
    if atividade:
        conn.execute("UPDATE grupos SET ultima_atividade = ?, atividade_vista_em = ? WHERE id = ?",
                     (atividade, str(hoje), grupo_id))


def status(grupo, hoje: date) -> str:
    if grupo["link_valido"] is None:
        return PENDENTE
    if not grupo["link_valido"]:
        return INATIVO
    if not grupo["ultima_atividade"]:
        return NAO_VERIFICADA
    ultima = date.fromisoformat(grupo["ultima_atividade"])
    limite = timedelta(days=DIAS_ATIVO)
    if hoje - ultima <= limite:
        return ATIVO
    # Inactive only if the group was already quiet when we looked; otherwise the evidence just expired.
    vista = date.fromisoformat(grupo["atividade_vista_em"])
    return INATIVO if vista - ultima > limite else NAO_VERIFICADA


def load_grupos(conn, hoje: date) -> list[dict]:
    """All groups with their status and linked concursos."""
    concursos = {}
    for row in conn.execute(
        """SELECT gc.grupo_id, c.* FROM grupo_concurso gc
           JOIN concursos c ON c.id = gc.concurso_id ORDER BY c.uf, c.nome"""
    ):
        concursos.setdefault(row["grupo_id"], []).append(dict(row))
    return [
        {**dict(g), "status": status(g, hoje), "concursos": concursos.get(g["id"], [])}
        for g in conn.execute("SELECT * FROM grupos ORDER BY id")
    ]
