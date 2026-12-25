"""Simple text menu, started by START.bat."""
import os
import shutil
import subprocess

from . import web
from .__main__ import ROOT, main, save_setting, setting

MENU = """
========================================
  CONCURSO GROUP MONITOR
========================================
  1. FIND GROUPS (you only type how many)
  2. Search one concurso (advanced)
  3. Check all saved links again
  4. Show totals
  5. Create DRAFT Excel report
  6. Create FINAL Excel report (Monday)
  7. Open reports folder
  8. Set up keys (opens .env in Notepad)
  9. Set proxy (saved in .env)
  10. Connect Telegram (once)
  0. Exit
"""
ETAPAS = {"1": "Homologação", "2": "Convocação", "3": "Posse"}


def ask(text: str) -> str:
    return input(text).strip()


def edit_keys():
    env = ROOT / ".env"
    if not env.exists():
        shutil.copy(ROOT / ".env.example", env)
    subprocess.Popen(["notepad.exe", str(env)])
    print("Fill in the keys in Notepad, save, and close it.")


def set_proxy():
    current = setting("PROXY")
    print(f"Current proxy: {current.split(':')[0] if current else 'none'}")
    proxy = ask("New proxy as host:port:user:password (OFF = no proxy, Enter = keep): ")
    if not proxy:
        return
    if proxy.upper() == "OFF":
        proxy = ""
    try:
        web.set_proxy(proxy)
        web.check_proxy()
    except ValueError as exc:
        print(f"Not saved: {exc}")
        return
    save_setting("PROXY", proxy)
    print("Proxy works and was saved." if proxy else "Proxy removed.")


def ask_count() -> int | None:
    count = ask("How many new groups to find? [Enter = 50]: ") or "50"
    if count.isdecimal() and int(count) > 0:
        return int(count)
    print("The number of groups must be 1 or more.")
    return None


def find_groups():
    count = ask_count()
    if count is None:
        return
    print("\nWorking. This can take minutes or hours, with pauses for WhatsApp.\nKeep this window open. Ctrl+C stops it; saved groups are kept.\n")
    if main(["auto", str(count), "--popup"]) == 0:
        print("\nCreating the draft Excel report...")
        main(["report"])


def search():
    concurso = ask("Concurso (example: Polícia Penal GO 2024): ")
    uf = ask("State (DF, GO, SP, AL, BA, CE, MA, PB, PE, PI, RN, SE, or BR = national): ")
    etapa = ETAPAS.get(ask("Stage: 1 = Homologação, 2 = Convocação, 3 = Posse: "))
    if not (concurso and uf and etapa):
        print("Name, state and stage are required.")
        return
    count = ask_count()
    if count is None:
        return
    args = ["discover", f"--uf={uf}", f"--etapa={etapa}", f"--limit={count}"]
    aliases = ask("Other names, separated by commas (example: PPGO, PP GO) [optional]: ")
    args += [f"--alias={a.strip()}" for a in aliases.split(",") if a.strip()]
    fonte = ask("Official page proving the stage [optional]: ")
    if fonte:
        args.append(f"--fonte={fonte}")
    has_key = bool(setting("SERPER_API_KEY"))
    page = ask("Page or channel to scan too [optional]: " if has_key
               else "No Serper key yet, so give a page or channel to scan: ")
    if page:
        args.append(f"--page={page}")
    print("\nSearching. This can take a few minutes. Ctrl+C stops it.\n")
    main([*args, "--", concurso])


def final_report():
    print("This marks the groups as delivered. They will not be 'Novo' in later reports.")
    if ask("Type YES to continue: ").upper() == "YES":
        main(["report", "--final"])
    else:
        print("Cancelled.")


def open_reports():
    folder = ROOT / "relatorios"
    folder.mkdir(exist_ok=True)
    os.startfile(folder)


ACTIONS = {
    "1": find_groups, "2": search, "3": lambda: main(["check"]), "4": lambda: main(["status"]),
    "5": lambda: main(["report"]), "6": final_report, "7": open_reports, "8": edit_keys,
    "10": lambda: main(["telegram-login"]),
    "9": set_proxy,
}


def run():
    while True:
        print(MENU)
        try:
            choice = ask("Choose a number: ")
        except (EOFError, KeyboardInterrupt):
            return
        if choice == "0":
            return
        action = ACTIONS.get(choice)
        if not action:
            print("Please type a number from the menu.")
            continue
        try:
            action()
        except KeyboardInterrupt:
            print("\nStopped. Groups already saved are kept.")
        except SystemExit:  # argparse already printed what was wrong
            pass
        except Exception as exc:  # keep the window open and show the problem
            print(f"Error: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    run()
