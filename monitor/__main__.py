import argparse
import ctypes
import os
import sqlite3
import sys
import threading
from collections import Counter
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from . import db, report, web
from .auto import Bot
from .discover import discover, recheck
from .importer import import_csv

ROOT = Path(__file__).resolve().parent.parent
META_SEMANAL = 50
SESSION = ROOT / "data" / "telegram.session"  # gives access to the account: never share


def setting(name: str) -> str:
    """Read a key from the environment or from .env."""
    if os.environ.get(name):
        return os.environ[name]
    env = ROOT / ".env"
    for line in env.read_text(encoding="utf-8-sig").splitlines() if env.exists() else ():
        key, _, value = line.partition("=")
        if key.strip() == name:
            return value.strip().strip("\"'")
    return ""


def save_setting(name: str, value: str) -> None:
    """Write a key to .env, keeping every other line."""
    env = ROOT / ".env"
    lines = env.read_text(encoding="utf-8-sig").splitlines() if env.exists() else []
    kept = [line for line in lines if line.partition("=")[0].strip() != name]
    env.write_text("\n".join([*kept, f"{name}={value}"]) + "\n", encoding="utf-8")
    os.environ.pop(name, None)  # VS Code loads .env into its terminals; do not keep the old value


def use_proxy() -> None:
    """Apply PROXY from .env and stop early if it does not work."""
    proxy = setting("PROXY")
    web.set_proxy(proxy)
    web.check_proxy()
    print(f"Proxy: {proxy.split(':')[0]}" if proxy else "Proxy: none (direct connection)")


def popup(text: str) -> None:
    """Windows message box that does not stop the bot."""
    if sys.platform == "win32":
        flags = 0x30 | 0x1000  # warning icon, stay on top
        threading.Thread(target=ctypes.windll.user32.MessageBoxW,
                         args=(None, text, "Concurso Group Monitor", flags), daemon=True).start()


@contextmanager
def telegram_reader():
    """Yield a connected telegram.Reader, or None without keys or login."""
    reader = make_reader() if SESSION.exists() else None
    if reader is None:
        yield None
        return
    try:
        try:
            ready = reader.connect()
        except (OSError, sqlite3.Error) as exc:  # no network, or session open in another window
            print(f"Telegram dates are off for this run ({type(exc).__name__}).")
            ready = False
        yield reader if ready else None
    finally:
        reader.close()


def make_reader():
    api_id, api_hash = setting("TELEGRAM_API_ID"), setting("TELEGRAM_API_HASH")
    if not (api_id.isdecimal() and api_hash):
        return None
    from .telegram import Reader
    return Reader(SESSION, api_id, api_hash)


def telegram_login() -> int:
    reader = make_reader()
    if reader is None:
        raise ValueError("TELEGRAM_API_ID and TELEGRAM_API_HASH are missing in .env")
    SESSION.parent.mkdir(exist_ok=True)
    try:
        if not reader.connect():
            reader.login()
        print("Telegram is connected. Group dates will be read automatically.")
    finally:
        reader.close()
    return 0


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="monitor")
    parser.add_argument("--db", default=ROOT / "data" / "monitor.db")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("import", help="import groups/concursos from a CSV file")
    p.add_argument("csv")
    p = sub.add_parser("auto", help="find this many new groups, choosing the concursos automatically")
    p.add_argument("count", type=int)
    p.add_argument("--max-searches", type=int, default=300, help="most Serper searches to use in one run")
    p.add_argument("--popup", action="store_true", help="also show alerts in a Windows message box")
    sub.add_parser("reclassify", help="apply the current rules to groups already saved")
    p = sub.add_parser("discover", help="find groups for one concurso")
    p.add_argument("concurso", help='for example "Polícia Penal GO 2024"')
    p.add_argument("--uf", required=True)
    p.add_argument("--etapa", required=True, help="Homologação, Convocação or Posse")
    p.add_argument("--alias", action="append", default=[], help="other name used in group titles; repeatable")
    p.add_argument("--fonte", help="official page that proves the stage")
    p.add_argument("--page", action="append", default=[], help="also scan this web page; repeatable")
    p.add_argument("--limit", type=int, default=50, help="stop after this many new groups")
    sub.add_parser("telegram-login", help="connect your Telegram account (once)")
    sub.add_parser("check", help="check all stored links again")
    p = sub.add_parser("report", help="create the Excel report (draft unless --final)")
    p.add_argument("--final", action="store_true", help="mark these groups as delivered to the client")
    p.add_argument("--out", default=ROOT / "relatorios")
    sub.add_parser("status", help="show totals")
    args = parser.parse_args(argv)

    try:
        if args.cmd == "telegram-login":
            return telegram_login()
        with db.connect(args.db) as conn:
            return _run(conn, args)
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}")
        if isinstance(exc, PermissionError):
            print("If the report is open in Excel, close it and try again.")
        return 1


def _run(conn, args) -> int:
    hoje = date.today()
    if args.cmd == "import":
        r = import_csv(conn, args.csv, hoje)
        print(f"New groups: {r['novos']} | already known: {r['existentes']} | "
              f"concurso-only rows: {r['concursos']} | errors: {len(r['erros'])}")
        for line, message in r["erros"]:
            print(f"  line {line}: {message}")
        return 1 if r["erros"] else 0

    if args.cmd == "auto":
        key = setting("SERPER_API_KEY")
        if not key:
            raise ValueError("SERPER_API_KEY is missing in .env")
        if args.count < 1:
            raise ValueError("the number of groups must be 1 or more")
        use_proxy()
        with telegram_reader() as reader:
            if reader is None:
                print("Telegram is not connected: searching only through Google (menu option 10 connects it).")
            bot = Bot(conn, key, max_searches=args.max_searches, notify=popup if args.popup else None,
                      telegram=reader)
            novos = bot.run(args.count)
        print(f"\nNew groups saved: {novos} of {args.count} | Serper searches used: {bot.searches}")
        print(f"Links kept for the next run: {bot.pending}")

    if args.cmd == "discover":
        key = setting("SERPER_API_KEY")
        if not key and not args.page:
            raise ValueError("SERPER_API_KEY is missing in .env (or give a page with --page)")
        if not key:
            print("No SERPER_API_KEY: scanning only the given pages.")
        use_proxy()
        novos = discover(conn, args.concurso, args.uf, args.etapa, args.alias, args.fonte,
                         key, args.page, args.limit, hoje)
        print(f"New groups saved: {novos}")

    if args.cmd == "check":
        use_proxy()
        with telegram_reader() as reader:
            recheck(conn, hoje, activity=reader and reader.last_activity)

    if args.cmd == "reclassify":
        key = setting("SERPER_API_KEY")
        if not key:
            raise ValueError("SERPER_API_KEY is missing in .env")
        bot = Bot(conn, key)
        bot.reclassify()
        print(f"Serper searches used: {bot.searches}")

    if args.cmd == "report":
        path, grupos = report.build(conn, args.out, hoje, args.final)
        novos = Counter(g["status"] for g in grupos if g["novo"])
        print(f"Saved: {path}")
        print(f"New groups: {novos.total()} of {META_SEMANAL} (confirmed active: {novos[db.ATIVO]})")
        waiting = sum(1 for g in report.select(db.load_grupos(conn, hoje), hoje) if g["revisar"])
        print(f"For you to review: {waiting}" + (" (sheet Revisar)" if waiting and not args.final else ""))

    totals = Counter(g["status"] for g in db.load_grupos(conn, hoje))
    for name in db.STATUS:
        print(f"  {name}: {totals[name]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
