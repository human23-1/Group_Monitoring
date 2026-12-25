"""Institutions the bot searches on its own, and rules that read a group's name."""
import re
from dataclasses import dataclass, field, replace
from datetime import date

from .db import A_CONFIRMAR, plain

ESTADOS = {
    "AC": "acre", "AL": "alagoas", "AP": "amapa", "AM": "amazonas", "BA": "bahia", "CE": "ceara",
    "DF": "distrito federal", "ES": "espirito santo", "GO": "goias", "MA": "maranhao",
    "MT": "mato grosso", "MS": "mato grosso do sul", "MG": "minas gerais", "PA": "estado do para",
    "PB": "paraiba", "PR": "parana", "PE": "pernambuco", "PI": "piaui", "RJ": "rio de janeiro",
    "RN": "rio grande do norte", "RS": "rio grande do sul", "RO": "rondonia", "RR": "roraima",
    "SC": "santa catarina", "SP": "sao paulo", "SE": "sergipe", "TO": "tocantins",
}
ALVO = ("DF", "GO", "SP", "BA", "PE", "CE", "MA", "PB", "RN", "AL", "PI", "SE")

# (siglas, name): repeated for every target state.
_ESTADUAIS = (
    (("PC",), "Polícia Civil"), (("PM",), "Polícia Militar"), (("PP",), "Polícia Penal"),
    (("TJ",), "Tribunal de Justiça"), (("SEDUC", "SEE", "SE"), "Secretaria de Educação"),
    (("SES", "SESA", "SESAB", "SESAP", "SESAU"), "Secretaria de Saúde"),
    (("SEFAZ",), "Secretaria da Fazenda"), (("CBM", "BM"), "Corpo de Bombeiros"),
    (("MP", "MPE"), "Ministério Público"), (("DPE", "DP"), "Defensoria Pública"),
    (("TCE", "TC"), "Tribunal de Contas"), (("DETRAN",), "Detran"),
)
_NACIONAIS = (
    ("CNU", "Concurso Nacional Unificado", ("CNU", "CPNU", "Concurso Nacional Unificado")),
    ("INSS", "INSS", ("INSS",)),
    ("PRF", "Polícia Rodoviária Federal", ("PRF", "Polícia Rodoviária Federal")),
    ("PF", "Polícia Federal", ("PF", "Polícia Federal")),
    ("Correios", "Correios", ("Correios",)),
    ("Banco do Brasil", "Banco do Brasil", ("Banco do Brasil",)),
    ("Caixa", "Caixa Econômica Federal", ("Concurso Caixa", "Caixa Econômica", "CEF")),
    ("EBSERH", "EBSERH", ("EBSERH",)),
    ("IBGE", "IBGE", ("IBGE",)),
    ("TSE Unificado", "Justiça Eleitoral (TSE Unificado)", ("TSE", "TRE", "TSE Unificado")),
    ("TRT", "Tribunais Regionais do Trabalho", ("TRT",)),
    ("TRF", "Tribunais Regionais Federais", ("TRF",)),
    ("MPU", "Ministério Público da União", ("MPU",)),
)
_CAPITAIS = {
    "GO": "Goiânia", "SP": "São Paulo", "BA": "Salvador", "PE": "Recife", "CE": "Fortaleza",
    "MA": "São Luís", "PB": "João Pessoa", "RN": "Natal", "AL": "Maceió", "PI": "Teresina", "SE": "Aracaju",
}


OFICIAL = re.compile(r"https?://[^/]*\.(gov|jus|mp|leg|def)\.br/")


def simplify(text: str) -> str:
    """Lowercase without accents, with "pcdf2021" and "a_b" split into words."""
    return re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", plain(text).replace("_", " "))


def alias_pattern(alias: str) -> str:
    """"PC DF" matches PCDF, PC-DF, PC/DF..., but only as whole words."""
    words = map(re.escape, re.findall(r"[a-z0-9]+", plain(alias)))
    return r"(?<![a-z0-9])" + r"[^a-z0-9]*".join(words) + r"(?![a-z0-9])"


def states_named(title: str) -> set[str]:
    text = plain(title)
    # "SE" is also a common word ("INSCREVA-SE"), so Sergipe must be written in full.
    named = {t for t in re.findall(r"\b[A-Z]{2}\b", title) if t in ESTADOS and t != "SE"}
    return named | {uf for uf, name in ESTADOS.items() if re.search(rf"\b{name}\b", text)}


CIDADES = {
    "GO": "goiania|anapolis|itumbiara|trindade|catalao|jatai|luziania|rio verde|formosa|aparecida de goiania",
    "SP": "campinas|guarulhos|osasco|santos|sorocaba|ribeirao preto|sao jose dos campos|sao bernardo|santo andre|jundiai",
    "BA": "salvador|feira de santana|vitoria da conquista|camacari|ilheus|juazeiro", "SE": "aracaju",
    "PE": "recife|olinda|caruaru|petrolina|jaboatao", "CE": "fortaleza|caucaia|sobral|juazeiro do norte|maracanau",
    "MA": "sao luis|imperatriz", "PB": "joao pessoa|campina grande", "RN": "natal|mossoro|parnamirim|macaiba",
    "AL": "maceio|arapiraca", "PI": "teresina|parnaiba|oeiras", "DF": "brasilia",
}
# Regional courts: number -> states.
_TRT = ("RJ", "SP", "MG", "RS", "BA", "PE", "CE", "PA AP", "PR", "DF TO", "AM RR", "SC", "PB", "RO AC", "SP", "MA",
        "ES", "GO", "AL", "SE", "RN", "PI", "MT", "MS")
_TRF = ("DF GO BA MA PI", "RJ ES", "SP MS", "RS SC PR", "AL CE PB PE RN SE", "MG")


# Abbreviations that are followed by a state: PCPR, IFRN, TCM-SP. Free endings would find RO in "CADASTRO".
_SIGLA_UF = re.compile(r"\b(?:PC|PM|PP|CBM|BM|GCM|TJ|TRT|TRE|MP|MPE|DP|DPE|TCE|TCM|TC|CG|CGE|PG|PGE|PGM|SES|SESA|SESAU|SEDUC|"
                       r"SEE|SEFAZ|SEAP|SEMAD|DETRAN|CRA|CRM|CREA|CRC|COREN|IF|UF|UE|ALE|AL|CL|IP|ISS|DER|CET)[-/ ]?([A-Z]{2})\b")


def regions(title: str) -> set[str]:
    """States a group is about: by name, by city, by an ending such as IFRN or TCM-SP, or by court number."""
    text, found = simplify(title), states_named(title)
    found |= {uf for uf, cities in CIDADES.items() if re.search(rf"\b({cities})\b", text)}
    found |= {uf for uf in _SIGLA_UF.findall(title) if uf in ESTADOS}
    for court, table in (("trt", _TRT), ("trf", _TRF)):
        for n in re.findall(rf"\b{court}[ -]*(\d+)\b", text):
            if 1 <= int(n) <= len(table):
                found |= set(table[int(n) - 1].split())
    return found


def outside_region(title: str) -> bool:
    """The name points only to states the client did not ask for."""
    found = regions(title)
    return bool(found) and not found & set(ALVO)


@dataclass(frozen=True)
class Orgao:
    sigla: str
    nome: str
    uf: str
    aliases: tuple[str, ...]             # enough on their own
    nome_com_uf: tuple[str, ...] = field(default=())  # count only if the title also names the state

    def matches(self, title: str) -> bool:
        text = simplify(title)
        if any(re.search(alias_pattern(a), text) for a in self.aliases):
            return True
        return self.uf in states_named(title) and any(
            re.search(alias_pattern(n), text) for n in self.nome_com_uf)


def _build() -> list[Orgao]:
    national = [Orgao(s, n, "BR", a) for s, n, a in _NACIONAIS]
    states = []
    for siglas, nome in _ESTADUAIS:
        for uf in ALVO:
            # The bare "SE" abbreviation is only used in the Federal District (SEDF).
            used = [s for s in siglas if s != "SE" or uf == "DF"]
            extra = ("PMESP",) if siglas[0] == "PM" and uf == "SP" else ()
            main = "SE" if uf == "DF" and "SE" in siglas else siglas[0]
            shown = f"{main}{uf}" if len(main) == 2 else f"{main}-{uf}"
            states.append(Orgao(shown, f"{nome} - {uf}", uf, tuple(f"{s} {uf}" for s in used) + extra, (nome,)))
    cities = [Orgao(f"Prefeitura de {c}", f"Prefeitura de {c}", uf,
                    (f"Prefeitura de {c}", f"Prefeitura {c}", f"Pref {c}")) for uf, c in _CAPITAIS.items()]
    # Mix the three lists so that even a short run covers different kinds of concursos.
    mixed = []
    while national or states or cities:
        mixed += states[:6] + national[:1] + cities[:1]
        states, national, cities = states[6:], national[1:], cities[1:]
    return mixed


ORGAOS = _build()


def find_orgao(title: str | None) -> Orgao | None:
    return next((o for o in ORGAOS if o.matches(title)), None) if title else None


APROVADOS, CANDIDATOS = "Aprovados", "Candidatos / geral"
CURSO, MATERIAL = "Curso preparatório", "Material de estudo"
FORA = "Fora do objetivo"
TIPOS = (APROVADOS, CANDIDATOS, CURSO, MATERIAL, FORA)
DESCARTADOS = (CURSO, MATERIAL, FORA)

_FORA = re.compile(r"\bimprensa\b|\bjornal|\bnoticias?\b|juridic|advoca|\balo\b|beneficio|aposentad|consignad|emprestimo|\bempregos?\b|\banuncios?\b")

_MATERIAL = re.compile(r"drive\.google|mega\.nz|rateio|pacot|\bpacks?\b|apostila|\bpdfs?\b|\bmateria(l|is)\b|\bvend(a|as|o)\b")
_CURSO = re.compile(r"\b(meu)?curso\b(?! de formacao)|cursinho|mentoria|\bprofa?\b|professora?\b|simulad|questoes|"
                    r"estrategia|direcao|\bgran\b|\bprojeto\b|\baulas?\b|preparatorio|play\b|"
                    # prep companies
                    r"\bfocus\b|qconcursos|alfacon|nova concursos|tec concursos|\bcers\b|damasio|"
                    r"folha dirigida|projeto caveira|metodo policial|\bmege\b|central de concursos")
_APROVADOS = re.compile(r"aprovad|convocad|nomead|nomeac|empossad|\bposse\b|classificad|excedente|"
                        r"cadastro (de )?reserva|remanescente|homologad|curso de formacao")


_NO_USERNAME = re.compile(r"(aprovad[oa]s?|concursos?|convocad[oa]s?|nomead[oa]s?|excedentes?)")


def full_name(nome: str | None, uid: str = "") -> str:
    """Title plus what the Telegram username adds: @aprovadospcdf -> "aprovados pcdf"."""
    if uid.startswith("@") and _NO_USERNAME.search(uid):
        return f"{nome or ''} | {_NO_USERNAME.sub(r' \1 ', uid[1:])}"
    return nome or ""


def tipo(nome: str | None, uid: str = "") -> str:
    """Kind of group, judged from its name (and Telegram username)."""
    text = simplify(full_name(nome, uid))
    if _FORA.search(text):
        return FORA
    # "Classificados" is also the word for classified ads.
    if re.search(r"classificad", text) and not re.search(r"concurso|aprovad|convocad|nomea|\bpss\b|edital", text) \
            and find_orgao(full_name(nome, uid)) is None:
        return FORA
    if _MATERIAL.search(text):
        return MATERIAL
    if _CURSO.search(text) or (uid.startswith("@") and re.search(r"direcao|estrategia|focus|cursos?$", uid)):
        return CURSO
    if re.search(r"\bestudos?\b", plain(nome or "")):
        return CANDIDATOS  # a study group, whatever its username says
    return APROVADOS if _APROVADOS.search(text) else CANDIDATOS


_INICIO = re.compile(r"\binscric|\binscreva|\b(pre|pos)[ -]?edital|\brumo a|\bfutur[oa]s?\b|edital (aberto|publicado|previsto)")


def early_stage(nome: str) -> bool:
    """The name is about preparing for an exam that has not finished yet."""
    text = plain(nome)
    return bool(_INICIO.search(text)) and not _APROVADOS.search(text)


def too_old(nome: str, ano: int) -> bool:
    """Exam, results and 2+2 years of validity: after about six years a concurso is over."""
    anos = [int(a) for a in re.findall(r"(?<!\d)20[0-3]\d(?!\d)", nome)]
    return bool(anos) and max(anos) < ano - 6


# Career words, most specific first; the first one found in the name is used.
_CARGOS = tuple((nome, re.compile(regex)) for nome, regex in (
    ("Administrativo", r"\badm\b|administrativ|\bgestor"),
    ("Oficial de Justiça", r"oficia(l|is) de justica"),
    ("Agente de Custódia", r"custodia"),
    ("Delegado", r"\bdelegad"), ("Escrivão", r"\bescriva"), ("Investigador", r"\binvestigador"),
    ("Perito", r"\bperit[oa]"), ("Papiloscopista", r"papiloscop"), ("Escrevente", r"\bescrevente"),
    ("Tecnologista", r"\btecnologista"), ("Professor", r"\bprofessor|\bdocente|magisterio"),
    ("Enfermeiro", r"\benferm"), ("Médico", r"\bmedic[oa]s?\b"), ("Auditor", r"\bauditor"),
    ("Soldado", r"\bsoldado|\bpracas?\b|\bcfsd\b"), ("Oficial", r"\bcfo\b|\boficiais\b"),
    ("Temporário (PSS)", r"\bpss\b|temporari|processo seletivo simplificado"),
    ("Analista", r"\banalista"), ("Agente", r"\bagentes?\b"), ("Técnico", r"\btecnicos?\b"),
))
_CNU = {"1": 2024, "2": 2025}  # edition -> year
_CNU_EDICAO = re.compile(r"\b(?:cp?nu|unificado)[ -]*([12])\b")


@dataclass(frozen=True)
class Edital:
    """One concurso as far as a group's name identifies it."""
    orgao: Orgao
    cargo: str | None
    ano: int | None

    @property
    def nome(self) -> str:
        return " ".join(str(p) for p in (self.orgao.sigla, self.cargo, self.ano) if p)

    @property
    def especifico(self) -> bool:
        """The institution alone is not enough: it can have several concursos at the same time."""
        return bool(self.cargo or self.ano)

    def named_in(self, title: str) -> bool:
        clean = plain(title)
        return (self.orgao.matches(title) and (not self.cargo or bool(dict(_CARGOS)[self.cargo].search(clean)))
                and (not self.ano or str(self.ano) in clean))

    def described_by(self, text: str, hoje: date, published: str = "") -> bool:
        """Is this search result about this concurso, and not another one of the same institution?"""
        if not self.orgao.matches(text):
            return False
        clean = plain(text)
        if self.cargo and not dict(_CARGOS)[self.cargo].search(clean):
            return False
        anos = {int(a) for a in re.findall(r"(?<!\d)20[0-3]\d(?!\d)", clean)}
        if self.orgao.sigla == "CNU" and self.ano:
            # A page about one edition often mentions the other, so the edition itself must match.
            return {_CNU[e] for e in _CNU_EDICAO.findall(clean)} == {self.ano}
        if self.ano:
            return self.ano in anos
        # Without a year in the group's name, only recent news counts. (With one, the publication date
        # proves nothing: a 2021 page is not about the 2021 concurso.)
        clean = f"{clean} {plain(published)}"
        anos |= {int(a) for a in re.findall(r"(?<!\d)20[0-3]\d(?!\d)", clean)}
        return bool(re.search(r"\bha \d+ (minuto|hora|dia|semana|mes)", clean)) or max(anos, default=0) >= hoje.year - 1


ORGAO_DESCONHECIDO = "Órgão a identificar"


def read_edital(title: str | None) -> Edital | None:
    orgao = find_orgao(title)
    if orgao is None:
        # For example a smaller city: worth a look if it is about aprovados in a target state.
        ufs = regions(title or "") & set(ALVO)
        if len(ufs) != 1 or tipo(title) != APROVADOS:
            return None
        name = " ".join(title.split(" | ")[0].split())[:60]
        return Edital(Orgao(name, ORGAO_DESCONHECIDO, ufs.pop(), ()), None, None)
    if orgao.uf == "BR" and len(ufs := regions(title) & set(ALVO)) == 1:
        orgao = replace(orgao, uf=ufs.pop())  # a national institution, but a group for one state
    text = simplify(title)
    cargo = next((nome for nome, regex in _CARGOS if regex.search(text)), None)
    anos = [int(a) for a in re.findall(r"(?<!\d)20[0-3]\d(?!\d)", text)]
    ano = max(anos, default=None)
    if ano is None and orgao.sigla == "CNU" and (m := _CNU_EDICAO.search(text)):
        ano = _CNU[m[1]]
    if ano is None:  # "Aprovados PCRN 21"
        for alias in orgao.aliases:
            if m := re.search(alias_pattern(alias) + r"[ /-]*(1[5-9]|2\d)(?!\d)", text):
                ano = 2000 + int(m[1])
                break
    return Edital(orgao, cargo, ano)


def review_reason(tipo: str, concursos: list[dict], hoje: date) -> str | None:
    """Why an automatically found group needs a person's opinion, or None if it can go to the client."""
    if concursos and all(c["validade"] and c["validade"] < str(hoje) for c in concursos):
        fim = date.fromisoformat(max(c["validade"] for c in concursos))
        return f"Validade do concurso pode ter terminado em {fim:%d/%m/%Y}"
    anos = [int(a) for c in concursos for a in re.findall(r"\b20\d\d$", c["nome"])]
    if anos and max(anos) > hoje.year:
        return f"Concurso de {max(anos)}: ainda não aconteceu"
    if anos and max(anos) < hoje.year - 4 and not any(c["validade"] for c in concursos):
        return f"Concurso de {max(anos)}: confira se ainda está válido"
    if tipo != APROVADOS and all(c["etapa"] == A_CONFIRMAR for c in concursos):
        return "O nome não indica aprovados e a etapa não foi confirmada"
    return None
