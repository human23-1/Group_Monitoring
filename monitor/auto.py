"""Fully automatic search: the user gives only how many groups are wanted."""
import calendar
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from . import catalog, db, web
from .discover import find_links
from .links import FACEBOOK, WHATSAPP, normalize

QUERIES = (
    '{0} aprovados grupo "chat.whatsapp.com"',
    'site:t.me {0} aprovados',
    '{0} convocados nomeados grupo whatsapp telegram',
)
# Login walls, documents and official pages: nothing to gain beyond the search snippet.
SKIP_PAGE = re.compile(r"(instagram|facebook|tiktok|youtube|linkedin|x|twitter|reddit)\.com/|"
                       r"\.(gov|jus|mp|leg|def)\.br/|\.pdf\b", re.I)
STAGE_VALID_DAYS = 7
BATCH = 20  # WhatsApp links checked before a pause
BATCH_PAUSE = 30 * 60  # seconds
MAX_WAITING = 40  # with this many links waiting, stop searching and wait for WhatsApp
MAX_REFUSALS = 3  # give up for the day after this many refusals in one run
LINK_VALID_DAYS = 7  # do not open the same link again before this

_ETAPAS = {
    "Posse": re.compile(r"\bposse\b|empossa"),
    "Convocação": re.compile(r"\bconvoca|\bnomea|\bnomeia"),
    "Homologação": re.compile(r"\bhomolog"),
}
# "Convocação para a prova" and similar are earlier stages.
_ANTES = re.compile(r"convoca\w*\s+(\w+\s+){0,4}(provas?|taf|exames?|teste|heteroidentificacao|discursiva|pericia)\b")

# "Cobram nomeação", "prevê a convocação": wanted or planned, not done.
_AINDA_NAO = re.compile(r"\b(prev\w+|autoriz\w+|cobra\w*|ped\w+|solicit\w+|pode\w*|aguarda\w*|expectativa|dev\w+|sem|nao)\s+"
                        r"(\w+\s+){0,5}(nomea|convoca|posse|homolog)\w*")
# "Após a homologação, serão convocados": standard wording of every edital, about the future.
_FUTURO = re.compile(r"\b(apos|antes d[ae]|depois d[ae]|ate|a contar da( data)?( d[ae])?)\s+(\w+\s+){0,4}homolog\w*|"
                     r"\b(sera|serao|seja|sejam)\s+(\w+\s+){0,3}(homolog|convoca|nomea|empossa)\w*|"
                     r"\b(convocar|nomear|homologar|empossar)(a|ao)\b")
_GAZETTE = re.compile(r"\.pdf\b|diario|dodf|/doe|jornal|sinj", re.I)
_MESES = ("janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
          "novembro", "dezembro")
_VALIDADE = re.compile(r"\b(?:valid|vigen|prorrog)\w*[^.]{0,60}?\bate\s+(?:o dia\s+)?(?:(?P<dma>\d{1,2}/\d{1,2}/20\d\d)|"
                       rf"(?:(?P<dia>\d{{1,2}})o?\s+de\s+)?(?P<mes>{'|'.join(_MESES)})\s+(?:de\s+)?(?P<ano>20\d\d))")


class OutOfBudget(Exception):
    pass


def telegram_queries(ano: int) -> list[str]:
    """Telegram matches the beginning of words and returns few results, so many short searches work best."""
    words = ("aprovados", "convocados", "nomeados", "excedentes")
    topics = ("concurso", "prefeitura", "camara", "comissao", "cr", "pc", "pm", "pp", "gcm", "cbm", "bombeiro", "policia",
              "tj", "trt", "tre", "trf", "tse", "mp", "dpe", "tce", "tcm", "sefaz", "iss", "seduc", "see", "professor",
              "ses", "saude", "enfermagem", "acs", "detran", "inss", "ibge", "ebserh", "correios", "caixa", "banco",
              "cnu", "bloco", "if", "uf", "universidade", "agente", "delegado", "escrivao", "tecnico", "analista",
              "auditor", "soldado", "guarda", "curso de formacao")
    states = [uf.lower() for uf in catalog.ALVO] + [catalog.ESTADOS[uf] for uf in catalog.ALVO]
    cities = [c for uf in catalog.ALVO for c in catalog.CIDADES[uf].split("|")]
    years = [str(y) for y in range(ano, ano - 5, -1)]
    queries = ["rumo a nomeacao", "nomeacao", "nomeacao ja", "cadastro reserva", "comissao de aprovados", "quebra da clausula",
               "clausula de barreira", "futuros servidores", "aprovados e classificados"]
    queries += [f"aprovados {x}" for x in (*years, *topics, *states, *"abcdefghijlmnoprstuv")]
    queries += [f"{w} {x}" for w in words[1:] for x in ("concurso", *years, *states[:len(catalog.ALVO)])]
    queries += [f"aprovados {c}" for c in cities]
    queries += ["nomeacoes", "nomeacao concurso", "posse concurso", "rumo a posse", "remanescentes", "futuros servidores publicos",
                "aprovados no concurso", "aprovados do concurso", "comissao dos aprovados", "grupo dos aprovados",
                "classificados concurso", "cadastro de reserva", "pos prova", "pos-prova", "resultado final concurso",
                "homologado", "homologacao concurso", "convocacao concurso", "convocacoes", "novos servidores"]
    queries += [f"nomeacao {x}" for x in (*states[:len(catalog.ALVO)], *years)]
    queries += [f"concurso {x} {y}" for y in years[:3] for x in states[:len(catalog.ALVO)]]
    return list(dict.fromkeys(queries))


def _clock(moment: float) -> str:
    return datetime.fromtimestamp(moment).strftime("%d/%m %H:%M")


class Bot:
    def __init__(self, conn, api_key, hoje=None, max_searches=300, log=print, notify=None, telegram=None):
        """`notify(text)` is called when WhatsApp refuses requests, in addition to the log.
        `telegram` is a connected telegram.Reader, or None."""
        self.conn, self.key, self.log, self.notify = conn, api_key, log, notify
        self._hoje, self.telegram = hoje, telegram
        self.left = self.max_searches = max_searches
        self.seen_pages = set()
        self.batch_left = BATCH
        self.refusals = 0

    @property
    def hoje(self) -> date:
        return self._hoje or date.today()  # a run can last past midnight

    def run(self, wanted: int) -> int:
        """Save `wanted` new groups, pausing for WhatsApp when needed."""
        found, tried, orgaos = 0, set(), iter(self._order())
        for row in self.conn.execute("SELECT site, ate FROM pausas"):
            web.pause(row["site"], row["ate"])  # a restart does not cancel a pause
        with ThreadPoolExecutor(8) as self.pool:
            if self.telegram:
                found += self._search_telegram(wanted)
            while found < wanted:
                until = web.paused_until(web.WHATSAPP_HOST)
                waiting = [link for link in self._pending() if link.url not in tried]
                if not until and waiting:
                    batch = waiting[:BATCH]
                    self.log(f"[{found}/{wanted}] Checking {len(batch)} of {len(waiting)} waiting links ...")
                    found += self._save_all(batch, wanted - found)
                    if not web.paused_until(web.WHATSAPP_HOST):
                        tried.update(link.url for link in batch)  # failed for another reason: next run
                elif until and waiting and (orgaos is None or len(waiting) >= MAX_WAITING):
                    if self.refusals >= MAX_REFUSALS:
                        self.log("Stopped: WhatsApp refused several times. Continue tomorrow.")
                        break
                    self._sleep(until, len(waiting))
                elif orgaos is None:
                    break
                else:
                    orgao = next(orgaos, None)
                    if orgao is None:
                        orgaos = None
                        continue
                    self.log(f"[{found}/{wanted}] {orgao.sigla} ...")
                    try:
                        found += self._save_all(self._find(orgao), wanted - found)
                    except OutOfBudget:
                        self.log(f"Reached the limit of {self.max_searches} searches for one run.")
                        orgaos = None
                        continue
                    if found < wanted:
                        self.conn.execute(
                            "INSERT INTO orgaos (sigla, buscado_em) VALUES (?, ?) "
                            "ON CONFLICT (sigla) DO UPDATE SET buscado_em = excluded.buscado_em",
                            (orgao.sigla, str(self.hoje)))
                        self.conn.commit()
        return found

    def _search_telegram(self, wanted: int) -> int:
        """Telegram's own search: it finds groups Google does not show, and their activity is visible."""
        limit = str(self.hoje - timedelta(days=LINK_VALID_DAYS))
        recent = {r["texto"] for r in self.conn.execute("SELECT texto FROM buscas_telegram WHERE data > ?", (limit,))}
        queries = [q for q in telegram_queries(self.hoje.year) if q not in recent]
        found = 0
        if not queries:
            self.log("All Telegram searches were already done in the last 7 days.")
        for n, query in enumerate(queries, 1):
            results = self.telegram.search(query)
            if self.telegram.stopped:
                break
            if results or n % 10 == 0:
                self.log(f"[{found}/{wanted}] Telegram {n}/{len(queries)}: {query}")
            known = {r["url"] for r in self.conn.execute("SELECT url FROM links WHERE data > ?", (limit,))}
            new = [(link, web.Check(True, title)) for link, title in results if link.url not in known]
            new.sort(key=lambda pair: catalog.TIPOS.index(catalog.tipo(pair[1].name, pair[0].uid)))
            for link, check in new:
                if self.telegram.stopped:
                    return found  # activity could not be read: leave the rest for another run
                found += self._save(link, check)
                self._mark("visto", [link])
                if found >= wanted:
                    return found
            self.conn.execute("INSERT OR REPLACE INTO buscas_telegram VALUES (?, ?)", (query, str(self.hoje)))
            self.conn.commit()
        return found

    def _pending(self) -> list:
        return [normalize(r["url"]) for r in
                self.conn.execute("SELECT url FROM links WHERE situacao = 'pendente' ORDER BY data, rowid")]

    def _sleep(self, until: float, waiting: int) -> None:
        self.log(f"Everything else is done. Waiting until {_clock(until)} to check {waiting} WhatsApp links.\n"
                 "Keep this window open, or press Ctrl+C to stop; nothing is lost.")
        while (left := until - time.time()) > 0:
            time.sleep(min(left, 30))

    def _check_all(self, links) -> list:
        """Check links; WhatsApp ones only up to the current batch, the rest stay pending."""
        if not web.paused_until(web.WHATSAPP_HOST) and self.batch_left <= 0:
            self.batch_left = BATCH  # the pause after the last batch is over
        now, later = [], []
        for link in links:
            if link.platform == WHATSAPP and self.batch_left <= 0:
                later.append((link, None))
                continue
            self.batch_left -= link.platform == WHATSAPP
            now.append(link)
        before = len(web.refusals)
        checked = list(zip(now, self.pool.map(web.check, now)))
        if web.WHATSAPP_HOST in web.refusals[before:]:
            self._alert()
        elif self.batch_left <= 0 and not web.paused_until(web.WHATSAPP_HOST):
            web.pause(web.WHATSAPP_HOST, time.time() + BATCH_PAUSE)
            self.log(f"   WhatsApp batch finished; next one after {_clock(time.time() + BATCH_PAUSE)}.")
        return checked + later

    def _alert(self) -> None:
        self.refusals += 1
        self.batch_left = 0
        until = web.paused_until(web.WHATSAPP_HOST) or time.time()
        self.conn.execute("INSERT INTO pausas VALUES (?, ?) ON CONFLICT (site) DO UPDATE SET ate = excluded.ate",
                          (web.WHATSAPP_HOST, until))
        self.conn.commit()
        text = (f"WhatsApp is refusing the IP in use (too many requests).\n"
                f"Detected at {_clock(time.time())}. WhatsApp checks resume after {_clock(until)}.\n"
                f"No link is lost. Telegram continues.")
        self.log("\a\n" + "!" * 64 + f"\n  ALERT: {text}\n".replace("\n", "\n  ") + "\n" + "!" * 64 + "\n")
        if self.notify:
            self.notify(text)

    @property
    def searches(self) -> int:
        return self.max_searches - self.left

    def _order(self):
        """Never searched first, then the ones searched longest ago."""
        last = dict(self.conn.execute("SELECT sigla, buscado_em FROM orgaos WHERE buscado_em IS NOT NULL").fetchall())
        return sorted(catalog.ORGAOS, key=lambda o: last.get(o.sigla, ""))

    def _search(self, queries, **options) -> list[dict]:
        if self.left < len(queries):
            raise OutOfBudget
        self.left -= len(queries)
        jobs = [self.pool.submit(web.search, self.key, q, **options) for q in queries]
        return [item for job in jobs for item in job.result()]

    def _find(self, orgao) -> list:
        """Links found for one institution."""
        links, pages = {}, []
        for item in self._search([q.format(orgao.sigla) for q in QUERIES]):
            links |= find_links(f"{item['link']} {item.get('title')} {item.get('snippet', '')}")
            url = item["link"]
            if url and url not in self.seen_pages and not normalize(url) and not SKIP_PAGE.search(url):
                self.seen_pages.add(url)
                pages.append(url)
        for page in self.pool.map(web.fetch, pages):
            links |= find_links(page or "")
        limit = str(self.hoje - timedelta(days=LINK_VALID_DAYS))
        known = {r["url"] for r in self.conn.execute(
            "SELECT url FROM links WHERE situacao = 'pendente' OR data > ?", (limit,))}
        # Facebook cannot be read without logging in, so it is left to the manual search.
        return [link for link in links if link.platform != FACEBOOK and link.url not in known]

    def _save_all(self, links, wanted: int) -> int:
        """Check links and save up to `wanted` good ones, groups of aprovados first."""
        checked = self._check_all(links)
        good = [(link, c) for link, c in checked if c and c.valid]
        good.sort(key=lambda pair: catalog.TIPOS.index(catalog.tipo(pair[1].name, pair[0].uid)))
        # Everything starts as pending, so an interruption or a refusal never loses a link.
        self._mark("pendente", [link for link, c in checked if c is None or c.valid])
        self._mark("visto", [link for link, c in checked if c and not c.valid])
        found = 0
        for link, check in good:
            if found >= wanted:
                break
            found += self._save(link, check)
            self._mark("visto", [link])
        return found

    def _mark(self, situacao, links):
        self.conn.executemany(
            "INSERT INTO links VALUES (?, ?, ?) ON CONFLICT (url) DO UPDATE "
            "SET situacao = excluded.situacao, data = excluded.data",
            [(link.url, situacao, str(self.hoje)) for link in links])
        self.conn.commit()

    @property
    def pending(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM links WHERE situacao = 'pendente'").fetchone()[0]

    def _save(self, link, check) -> bool:
        """Save the group if it is useful. Returns True if it is new and ready for the client."""
        full = catalog.full_name(check.name, link.uid)
        edital = catalog.read_edital(full)
        if edital is None:
            return False
        tipo = catalog.tipo(check.name, link.uid)
        if self.telegram and not check.last_activity and tipo not in catalog.DESCARTADOS:
            check = check._replace(last_activity=self.telegram.last_activity(link))
        reason = None
        if tipo in catalog.DESCARTADOS:
            reason = tipo
        elif catalog.outside_region(full):
            reason = "other state"
        elif catalog.early_stage(full):
            reason = "exam not finished yet"
        elif catalog.too_old(full, self.hoje.year):
            reason = "old concurso"
        elif check.last_activity and self.hoje - check.last_activity > timedelta(days=db.DIAS_ATIVO):
            reason = f"inactive since {check.last_activity:%d/%m/%Y}"
        if reason:
            self.log(f"   skipped  {check.name}  ({reason})")
            return False
        grupo, novo = db.save_grupo(self.conn, link.url, check.name, db.AUTOMATICO, self._concurso(edital), self.hoje)
        db.save_check(self.conn, grupo, True, check.last_activity, self.hoje)
        self.conn.commit()
        concursos = [dict(r) for r in self.conn.execute(
            "SELECT c.* FROM concursos c JOIN grupo_concurso gc ON gc.concurso_id = c.id WHERE gc.grupo_id = ?", (grupo,))]
        review = catalog.review_reason(tipo, concursos, self.hoje)
        label = "known " if not novo else "review" if review else "SAVED "
        self.log(f"   {label}   {check.name}  [{tipo}, {concursos[0]['etapa']}]  {link.url}")
        return novo and not review

    def _concurso(self, edital) -> int:
        etapa, fonte, validade = self._stage(edital)
        return db.save_concurso(self.conn, edital.nome, edital.orgao.uf, etapa, edital.orgao.nome, None, fonte,
                                self.hoje, validade)

    def _stage(self, edital) -> tuple[str, str | None, str | None]:
        """Stage, source page and end of validity of one concurso; remembered for a week."""
        if not edital.especifico or (edital.ano or 0) > self.hoje.year:
            return db.A_CONFIRMAR, None, None
        key = "edital:" + edital.nome
        row = self.conn.execute("SELECT * FROM orgaos WHERE sigla = ?", (key,)).fetchone()
        if row and row["etapa_em"] > str(self.hoje - timedelta(days=STAGE_VALID_DAYS)):
            return row["etapa"], row["fonte"], row["validade"]
        if self.left < 2:
            return db.A_CONFIRMAR, None, None  # not remembered, so the next run looks it up
        items = self._search([f"concurso {edital.nome} homologado nomeação",
                              f"concurso {edital.nome} validade prorrogada"])
        etapa, fonte = read_stage(edital, items, self.hoje)
        validade = read_validity(edital, items, self.hoje)
        self.conn.execute(
            "INSERT OR REPLACE INTO orgaos (sigla, etapa, fonte, etapa_em, validade) VALUES (?, ?, ?, ?, ?)",
            (key, etapa, fonte, str(self.hoje), str(validade) if validade else None))
        self.conn.commit()
        return etapa, fonte, str(validade) if validade else None

    def reclassify(self) -> None:
        """Apply the current rules to groups that were saved automatically, without opening their links."""
        # Groups rejected by older rules get a new chance.
        self.conn.execute("DELETE FROM links WHERE situacao = 'visto' AND url LIKE 'https://t.me/%'")
        self.conn.execute("DELETE FROM buscas_telegram")
        for o in catalog.ORGAOS:  # older versions guessed one stage for a whole institution
            self.conn.execute("UPDATE concursos SET etapa = ?, fonte_oficial = NULL WHERE nome = ? AND orgao = ?",
                              (db.A_CONFIRMAR, o.sigla, o.nome))
        rows = self.conn.execute("SELECT id, nome, url FROM grupos WHERE origem = ? AND revisao IS NULL", (db.AUTOMATICO,)).fetchall()
        with ThreadPoolExecutor(8) as self.pool:
            for g in rows:
                uid = normalize(g["url"]).uid
                edital = catalog.read_edital(catalog.full_name(g["nome"], uid))
                discarded = catalog.tipo(g["nome"], uid) in catalog.DESCARTADOS
                if edital is None or discarded or catalog.outside_region(catalog.full_name(g["nome"], uid)):
                    continue  # hidden from the report by its type
                concurso = self._concurso(edital)
                self.conn.execute("DELETE FROM grupo_concurso WHERE grupo_id = ?", (g["id"],))
                self.conn.execute("INSERT INTO grupo_concurso VALUES (?, ?)", (g["id"], concurso))
                self.conn.commit()
                etapa = self.conn.execute("SELECT etapa FROM concursos WHERE id = ?", (concurso,)).fetchone()[0]
                self.log(f"  {g['nome']}  ->  {edital.nome}  [{etapa}]")


def _about(edital, items, hoje):
    """Results about exactly this concurso, once each, as (item, simplified text)."""
    seen = set()
    for item in items:
        text = f"{item.get('title', '')} {item.get('snippet', '')}"
        published = f"{item.get('date', '')} {item['link']}"
        if item.get("title") in seen or not edital.described_by(text, hoje, published):
            continue
        seen.add(item.get("title"))
        yield item, db.plain(text)


def _done(text: str) -> str:
    """Remove phrases about steps that are only wanted, planned or earlier."""
    for pattern in (_ANTES, _AINDA_NAO, _FUTURO):
        text = pattern.sub(" ", text)
    return text


def read_stage(edital, items, hoje) -> tuple[str, str | None]:
    """Stage and source page. Needs an official page, a headline naming
    this concurso and the stage, or two results; otherwise "A confirmar"."""
    pages, headlines = {etapa: [] for etapa in _ETAPAS}, set()
    for item, text in _about(edital, items, hoje):
        clean, title = _done(text), item.get("title") or ""
        for etapa, pattern in _ETAPAS.items():
            if pattern.search(clean):
                pages[etapa].append(item["link"])
                if edital.named_in(title) and pattern.search(_done(db.plain(title))):
                    headlines.add(etapa)
    etapa = max(pages, key=lambda e: len(pages[e]))
    urls = pages[etapa]
    # Gazettes and other PDFs cover many subjects, so one alone proves little.
    official = next((url for url in urls if catalog.OFICIAL.match(url) and not _GAZETTE.search(url)), None)
    if not official and len(urls) < 2 and etapa not in headlines:
        return db.A_CONFIRMAR, None
    readable = [url for url in urls if url]
    news = [url for url in readable if not SKIP_PAGE.search(url)]  # rather than a social network post
    return etapa, official or next(iter(news + readable), None)


def read_validity(edital, items, hoje) -> date | None:
    """Latest "valid until" date mentioned for this concurso."""
    found = []
    for _, text in _about(edital, items, hoje):
        for m in _VALIDADE.finditer(text):
            if m["dma"]:
                dia, mes, ano = map(int, m["dma"].split("/"))
            else:
                mes, ano = _MESES.index(m["mes"]) + 1, int(m["ano"])
                dia = int(m["dia"] or calendar.monthrange(ano, mes)[1])
            try:
                found.append(date(ano, mes, dia))
            except ValueError:
                pass  # impossible date in the page
    # A concurso stays valid beyond its own year; without a known year, only a recent date is plausible.
    first = edital.ano + 1 if edital.ano else hoje.year - 1
    return max((d for d in found if d.year >= first), default=None)
