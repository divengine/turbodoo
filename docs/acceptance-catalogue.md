# Acceptance test catalogue

The scenarios that check Turbodoo from a developer's point of view. Those marked **automated** run in CI
on Linux, on every change; the others are proposed and not tests yet. How they are automated, run and
reported is in [acceptance-testing.md](acceptance-testing.md).

## Conventions

- **IDs are stable.** An ID is never reused or renumbered; a retired scenario keeps its ID, marked
  retired. The ranges group the scenarios by area:
  - `AT-001`-`AT-009`: start, files, editing and exit;
  - `AT-010`-`AT-029`: Odoo development: modules, models, fields, addons and models explorers;
  - `AT-030`-`AT-049`: the IDE's tools: Python intelligence, the debugger, Git, frontend files;
  - `AT-050`-`AT-069`: workspaces, connections and Odoo instances;
  - `RT-nnn`: the real terminal: the program as installed, the keys a terminal sends, how it ends;
  - `WEB-nnn`: the web mode: Turbodoo served to a browser, installed and packaged.
- **Layer:** **J** is a user journey with Textual's Pilot; **T** is the real terminal; **J+T** is both; **W**
  is the browser (Chromium through Playwright).
- **Expected results are observable:** on the screen, in a file, or in the processes left. A journey
  reaches its state only through keys and the command line.
- **Every scenario** runs on Linux (the W scenarios on Windows too), on a folder of its own with settings of its own. After Turbodoo exits,
  no process the scenario started is left.

## Start, files, editing and exit

| ID | Layer | Preconditions | Actions | Expected results | Status |
|---|---|---|---|---|---|
| AT-001 | J | A folder with `hello.py` holding `x = 1`. | `turbodoo FOLDER/hello.py`; type `# note`, Enter; F2; Alt+X. Open it again. | The window names `hello.py`; after F2 the file starts with `# note`; Turbodoo exits. Opened again, the line shows with no unsaved mark. | **automated** |
| RT-001 | T | As AT-001, in a 120x34 terminal, with the installed `turbodoo`. | The same as AT-001's first part. | As AT-001, plus: the screen is drawn, Turbodoo says `Saved hello.py`, the exit code is 0, no process is left. | **automated** |
| RT-002 | T | basedpyright and debugpy; a folder with `loop.py`, which runs until stopped. | `turbodoo --python PY FOLDER/loop.py`; Ctrl+F9; Alt+X while it runs. | The program runs under debugpy and its output shows; Turbodoo exits with 0 within 15 s; no process is left: not the program, debugpy nor the language server. | **automated** |
| RT-003 | T | Linux; basedpyright and debugpy; `loop.py`, which runs until stopped. | `turbodoo --python PY FOLDER/loop.py`; Ctrl+F9; SIGKILL turbodoo while the program, debugpy and the language server run. | Within 15 s no process of the test is left: the program, debugpy's adapter and launcher, basedpyright and its node end with it. | **automated** |
| RT-004 | T | A folder with a fake Odoo checkout: `odoo/odoo-bin` says its arguments, then echoes each line typed. | `turbodoo --python PY --odoo FOLDER/odoo FOLDER`; Run > Odoo shell; database `dev_rt`, argument `--db_host=localhost`; Open; type a line; Alt+X, then another line; Ctrl+]; Alt+X; End. | `odoo-bin shell ... -d dev_rt` runs in the window and echoes both lines (Alt+X was the shell's: Turbodoo did not exit); the status line says Ctrl+]; after Ctrl+], Alt+X asks "Odoo shell running" once; End exits with 0; no process is left. | **automated** |
| AT-002 | J | A folder with two files, one modified and not saved. | Alt+X; answer No; Alt+X; answer Yes. | Asked once per unsaved file; No keeps Turbodoo open; Yes writes the file. | proposed |

## The web mode

Each W scenario runs twice in CI on Linux and Windows: with the launcher `pip install` made (`turbodoo.exe` on
Windows) and with the one-file executable from `packaging/turbodoo.spec`.

| ID | Layer | Preconditions | Actions | Expected results | Status |
|---|---|---|---|---|---|
| WEB-001 | W | `views.xml` with CRLF line ends. | `turbodoo --web 127.0.0.1:PORT --res 120x40 FOLDER/views.xml`; open the printed address; F10, Escape, a click on Search, Escape, Alt+F, Escape; type `é ñ → `; Shift+End, Ctrl+C; F2; F5; type; Alt+X; No. | The token leaves the address; 120x40 cells; each menu opens and closes; the Unicode shows; the system clipboard holds the line; the saved file keeps CRLF; F5 is Zoom, not a reload (one session); Alt+X asks, No ends the session, the page says so, the file keeps what F2 saved; Ctrl+C ends the server with 0. | **automated** |
| WEB-002 | W | A folder with `__manifest__.py`. | `turbodoo --web 127.0.0.1:PORT FOLDER`; resize the window; open a second tab; close it; Ctrl+C on the server. | The screen follows the window and the status line moves to the last row; the second tab is a second Turbodoo; closing it ends that one only; Ctrl+C ends every session, exits with 0 and leaves no process. | **automated** |
| WEB-003 | W | basedpyright (on the PATH for the binary); `fields_demo.py` and `use.py` as AT-030. | `turbodoo --web 127.0.0.1:PORT --res 120x34 FOLDER/use.py`; click line 3; type `Fields.Ch`; Esc; Ctrl+Space (again only after "did not answer in time", four times at most); Enter; F2; Alt+X. | Each Ctrl+Space ends in the list or in "did not answer in time" within 25 s, the first within 90 s as it also waits for the server to start (neither fails: #69's regression); the list holds `Chars`, from a language server under the session; Enter writes `Fields.Char`, F2 saves it; when the session ends, its language server ends with it. | **automated** |

## Odoo development

| ID | Layer | Preconditions | Actions | Expected results | Status |
|---|---|---|---|---|---|
| AT-010 | J | An empty addons folder. | `turbodoo ADDONS`; File > New Odoo module; the technical name, display name, author and model `library.book`; Preview; Generate. | Nothing is on disk while the preview shows; then the manifest (a literal, Odoo 19 version), model, `ir.model.access.csv` and views are written and parse; the model is open in front. | **automated** |
| AT-011 | J | An Odoo 19 module `library` as AT-010 makes it. | `turbodoo ADDONS/library/models/library_book.py`; File > Add fields to model; Name `isbn`; Add field; Preview; Apply. | The diff adds `isbn = fields.Char()` to the model and the field to the list and form views; nothing changes before Apply; after it the model keeps every line it had, parses, and the editor shows the field. | **automated** |
| AT-012 | J | `library` (`library.book`, `library.author`) and `library_extra`, which extends `library.book`. | `turbodoo ADDONS`; Window > Odoo models; type `book`; Home, Down, Right; Enter. | The modules with the models they define (M) and extend (E); the filter keeps the matches; unfolded, the model shows its fields, its extender and its relations; Enter opens its source. | **automated** |
| AT-013 | J | `tests/fixtures/addons`, plus an addon whose manifest is a call that would write a file, and one whose manifest is not Python. | `turbodoo addons --json ADDONS`; `turbodoo addons ADDONS`. | Exit code 0; every addon is listed, the two bad manifests with their diagnostics; the file the call would write does not exist. | **automated** |
| AT-014 | J | An Odoo 19 module `library` as AT-010 makes it. | `turbodoo ADDONS/library/models/library_book.py`; File > Add controller; the route offered; Preview; Apply. File > Add OWL component; Name `book_dashboard`; Options, Client action; Preview; Apply. | Each diff shows before anything is written (the route and `from . import controllers`; the data and `assets` entries); after Apply the controller, the component's script, template and `ir.actions.client` file exist and parse, the manifest is a literal with the `web.assets_backend` entries, and each new file opens in front. | **automated** |

## The IDE's tools

| ID | Layer | Preconditions | Actions | Expected results | Status |
|---|---|---|---|---|---|
| AT-030 | J | basedpyright; `fields_demo.py` with a class `Fields` (`Char`, `Chars`) and `use.py` importing it. | `turbodoo FOLDER/use.py`; type `Fields.Ch`; Ctrl+Space; Esc; Edit > Complete; Enter; F2. | Each request lists `Char`, not "did not answer in time" (a slow server's answer, not an empty list: divengine/turboframe#69); Enter writes `Fields.Char`; the saved file ends with `Fields.Char`, with no space typed by Ctrl+Space. | **automated** |
| AT-040 | J | debugpy; `invoice.py` (`subtotal` called by `total`); this Python as the interpreter. | Ctrl+G 5; Ctrl+F8; Ctrl+F9; F8; Run > Clear all breakpoints; Ctrl+F9; Alt+X. | Stops at line 5 with the call stack `subtotal` from `total` and `quantity = 2`; F8 stops at line 6; then it runs to its end and the Output shows `total 35`; no process is left. | **automated** |
| AT-031 | J | `tests/fixtures/addons` (`library_web_extra` extends `library_web`'s form view). | `turbodoo ADDONS/library_web_extra/views/library_book_views.xml`; Ctrl+F `library_web.view_library_book_form`; F12; Alt+Left. | The Outline lists the view; F12 opens `library_web`'s views at `view_library_book_form`; Alt+Left comes back. | **automated** |
| AT-041 | J | A Git repository with a committed file. | Edit and save it; Git > Changes; Git > Commit with a message. | The change is listed with its diff; after the commit the list is empty and Git > History shows the message. | proposed |

## Workspaces, connections and instances

| ID | Layer | Preconditions | Actions | Expected results | Status |
|---|---|---|---|---|---|
| AT-050 | J | A folder `acme` with `addons/library` and no `.turbodoo`. | `turbodoo acme`; Instances > Workspace; Create workspace; Instances > Workspace; OK; Alt+X; `turbodoo workspace show --json acme`. | First no workspace, with Create offered; then `acme/.turbodoo/settings.json` names `acme` with the source `addons`, and the command line reads it back. | **automated** |
| AT-051 | J | A fake JSON-2 server on 127.0.0.1. | Instances > Manage connections: add an instance with a JSON-2 route and a session secret; Test. | The test reports the version and the user; the secret is in no file, message or log. | proposed |
| AT-052 | J | A fake JSON-2 server on 127.0.0.1; an addon `acme` (`acme.thing`, `res.partner` extended with `x_level`); a workspace whose instance `dev` has a JSON-2 route with the session provider. | `turbodoo FOLDER`; Window > Odoo models; Ctrl+E; Down; Enter; type the key; Enter; Home, Down, Down; Right; Right, Down, Right; Ctrl+R; Alt+X. | The secret is asked once; `acme.thing` is marked only in the source and the instance's other models are listed apart; unfolded, `res.partner`'s fields are read then and `x_level` is marked only in the source; Ctrl+R reads again without asking; the key is on no screen and in no file. | **automated** |
