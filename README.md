# Monitor de grupos de concursos

Finds and tracks public groups for Brazilian concursos and produces a weekly Excel file.

**Built so far:** database, duplicate prevention, CSV import, Excel report,
group discovery, and checks of public Telegram and WhatsApp previews.
Last-message dates of public Telegram groups work after connecting an account (menu option 10)

## Easy way

Double-click `START.bat`, choose 1 and type how many groups you want. The bot picks the concursos,
finds their stage, searches, filters and creates the draft Excel file. The first run installs what is needed.

## Setup (PowerShell)

    py -3.12 -m venv .venv
    .venv\Scripts\python -m pip install -r requirements.txt

Copy `.env.example` to `.env` and fill in the keys. Never share `.env`.

## Proxy

Choose 9 in the menu and paste `host:port:user:password`; it is tested and saved in `.env` as `PROXY=...`.
You can also write that line yourself. One HTTP proxy is used for all pages, Telegram and WhatsApp checks;
Serper searches go direct. If the proxy does not work at the start, the bot stops instead of using your own IP.
The waiting times for WhatsApp stay the same with a proxy.

## Commands

    .venv\Scripts\python -m monitor import my_file.csv   # add groups/concursos
    .venv\Scripts\python -m monitor discover "Polícia Penal GO 2024" --uf GO --etapa Convocação --alias PPGO --limit 3
    .venv\Scripts\python -m monitor check                # check all stored links again
    .venv\Scripts\python -m monitor status               # totals
    .venv\Scripts\python -m monitor report               # draft, safe to repeat
    .venv\Scripts\python -m monitor report --final       # the file you send on Monday
    .venv\Scripts\python -m pytest                       # tests

`--final` marks the groups as delivered, so they are no longer "Novo" in later reports.

`discover` searches with Serper when the key is in `.env`; `--page URL` also scans a page or channel you
choose, and works without the key. `--alias` adds other names used in group titles. `--fonte` is the official
page proving the stage. Use `--db data/teste.db` before the command name to test without touching real data.
Output: SAVED = kept, other = different subject, dead = link does not work, unchecked = check by hand.

## How the automatic search decides

- With Telegram connected, its own search comes first: many short searches, each repeated at most once a week.
  Only public groups and channels appear there. Google (mostly WhatsApp links) is used if the number is not reached.

- Institutions come from `monitor/catalog.py`; each run continues with those searched longest ago.
- The exact concurso (institution + career + year) is read from the group's name, such as "PCDF Administrativo" or
  "PCBA 2022". An institution alone is never given a stage.
- The stage needs an official page, a headline naming that concurso, or two results about it. Otherwise it is
  "A confirmar". Phrases such as "cobram nomeação" or "após a homologação" do not count.
- Groups go to the sheet "Revisar" (draft only, not in the final file) when the name does not say aprovados and the
  stage is unknown, or when the concurso may have expired. To approve one, import its link with `concurso`, `uf` and `etapa`.
- `python -m monitor reclassify` applies the current rules to groups saved earlier.
- Skipped: groups that name only other states (IBGE RJ, TRT-MT, TRF 4), prep courses, study material, press, legal-support and benefits groups, exams not finished yet, groups more than 4 years old, channels quiet for
  30 days, dead links, names that match no institution. Facebook is only covered by the advanced search.
- WhatsApp refuses visitors who ask too often. The bot waits 4 seconds between links, pauses 30 minutes after
  every 20, and opens each link at most once a week. If refused, it shows an alert, leaves WhatsApp alone for 3 hours,
  continues with Telegram, and then resumes. After 3 refusals in one run it stops. Unchecked links are kept.
- `python -m monitor auto 20 --max-searches 100` limits the Serper searches used in one run (default 300).

## Telegram connection

Option 10 asks for your phone number, the code Telegram sends to your app, and your two-step password if you have one.
Type them only in that window. The login is stored in `data/telegram.session`; anyone with this file can use your
account, so never share it. The bot reads only the date of the last message in public groups: it does not join, write
or store messages. To disconnect, end the session in Telegram under Settings > Devices.

## CSV columns

Start from `modelo_importacao.csv`. Fill `link`, `concurso`, or both; the rest can be empty unless noted.

- `uf`, `etapa`: required with `concurso`. UF is DF, GO, SP, AL, BA, CE, MA, PB, PE, PI, RN, SE, or BR (nacional). Etapa is Homologação, Convocação or Posse.
- `fonte_oficial`: official page proving the stage. The report shows it as Oficial, Notícia or Nenhuma.
- `link_valido`: sim / não, after opening the link.
- `ultima_atividade`: DD/MM/AAAA of the last message or post seen.

## Status

- **Ativo confirmado:** activity seen in the last 30 days.
- **Link válido, atividade não verificada:** the link opens, activity unknown.
- **Inativo:** dead link, or no activity for more than 30 days.
- **Pendente de verificação:** never checked; kept out of the client report.

## Limits

- Relevance is judged from the group name only, so review matches: a preparatory-course channel or a group
  for an older edition of the same concurso can be kept.
- Google hides the address of many results; the bot uses only what is visible and does not open those pages.
- Some websites block automated reading; the bot reports them as "unreadable" and moves on.
- A Facebook group reached by number and by name counts as two groups; check these by hand.
- Links to individual people (`wa.me`, `t.me/+phone`) are rejected.
- No messages, member names or phone numbers are stored.
