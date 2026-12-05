# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, acceptance/web/test_web_divide.py, 123da62ca5acc7ed99c7e9e0fd650757afb4fd0c;
# changes: the turbodoo command and its screens; CRLF kept by a save made in the browser; Python completion and
# the language server ending with its session (WEB-003); Turbodoo's keys (no Go to file: the file is opened from
# the command line).
"""Turbodoo served to a web browser (TurboFrame's web mode): ``turbodoo --web 127.0.0.1:PORT [--res ...] PATH``,
opened in Chromium through Playwright with the address Turbodoo printed.

The command is ``turbodoo_command()``, as in the real-terminal scenarios: the installed ``turbodoo`` launcher
(``turbodoo.exe`` on Windows, which starts Python as its child), or the packaged binary when
``TURBODOO_ACCEPTANCE_COMMAND`` names it. So these scenarios check that each of them can start the sessions of
the web mode, each session being Turbodoo started again by the server.

Not collected by the unit suite: ``pytest acceptance/web``. Needs ``pip install -r acceptance/requirements.txt``
(Playwright among them) and ``python -m playwright install chromium``; skipped otherwise, failed instead with
``TURBODOO_ACCEPTANCE_STRICT=1`` (CI).

WEB-001 menus by keys and mouse, Escape, the editor (Unicode), Ctrl+C to the system clipboard, F2 keeping CRLF,
        F5 as Turbodoo's Zoom (not a reload), Alt+X with unsaved changes, at a fixed size.
WEB-002 the automatic size, a second tab as a second Turbodoo, a closed tab and a stopped server ending theirs.
WEB-003 Python completion with Ctrl+Space in the browser; the language server ends with its session.
"""
from __future__ import annotations

import os
import re
import signal
import socket
import subprocess
import sys
import time

import pytest

from support.terminal import turbodoo_command

STRICT = os.environ.get("TURBODOO_ACCEPTANCE_STRICT") == "1"
WAIT = 60.0 if sys.platform == "win32" else 30.0
SESSION = "TURBOFRAME_WEB_CHILD"  # TurboFrame sets it in a session's processes


def _need(module: str):
    try:
        return __import__(module, fromlist=["_"])
    except ImportError as exc:
        if STRICT:
            raise
        pytest.skip(f"{module} is not installed: {exc}", allow_module_level=True)


playwright = _need("playwright.sync_api")
psutil = _need("psutil")


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Served:
    """``turbodoo --web 127.0.0.1:PORT [--res RES] PATH`` running in the box; ``url`` is what it printed."""

    def __init__(self, box, res: str | None, path) -> None:
        self.port = free_port()
        command = [turbodoo_command(), "--web", f"127.0.0.1:{self.port}", *(["--res", res] if res else []),
                   str(path)]
        env = box.env()
        env.update(PYTHONUNBUFFERED="1")
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
        self.proc = subprocess.Popen(command, cwd=box.root, env=env, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, creationflags=flags)
        self.url = ""
        self.said: list[str] = []
        end = time.monotonic() + WAIT
        while time.monotonic() < end and not self.url:
            line = self.proc.stdout.readline()
            if not line:
                break
            self.said.append(line.rstrip())
            found = re.search(r"(http://127\.0\.0\.1:\d+/\?token=\S+)", line)
            self.url = found.group(1) if found else ""
        assert self.url, "turbodoo --web did not print its address:\n" + "\n".join(self.said)

    def sessions(self) -> list:
        """The sessions' first processes (a launcher and the Python it starts count once)."""
        found = []
        try:
            below = psutil.Process(self.proc.pid).children(recursive=True)
        except psutil.NoSuchProcess:
            return []
        for proc in below:
            try:
                if proc.environ().get(SESSION) and not proc.parent().environ().get(SESSION):
                    found.append(proc)
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                continue
        return found

    def below(self) -> list:
        """Every process under the server (sessions, their Python, language servers, git...)."""
        try:
            return psutil.Process(self.proc.pid).children(recursive=True)
        except psutil.NoSuchProcess:
            return []

    def stop(self) -> int | None:
        """Ctrl+C on the server (Ctrl+Break on Windows); its exit status."""
        if self.proc.poll() is None:
            self.proc.send_signal(signal.CTRL_BREAK_EVENT if sys.platform == "win32" else signal.SIGINT)
            try:
                self.proc.wait(WAIT)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        return self.proc.returncode


def until(predicate, what: str, page=None, timeout: float = WAIT) -> None:
    """Wait for an observable condition, looking every 0.1 s; fail after ``timeout`` seconds with the screen."""
    end = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= end:
            shown = "\n".join(screen(page)) if page is not None and not page.is_closed() else ""
            raise AssertionError(f"timed out waiting for {what}\n{shown}")
        time.sleep(0.1)


def screen(page) -> list[str]:
    return page.evaluate("""(() => { const t = window.__turboframe.term, b = t.buffer.active, rows = [];
        for (let i = 0; i < t.rows; i++) rows.push(b.getLine(i).translateToString(true)); return rows; })()""")


def on_screen(page, text: str) -> bool:
    return any(text in row for row in screen(page))


def size(page) -> tuple[int, int]:
    return tuple(page.evaluate("[window.__turboframe.term.cols, window.__turboframe.term.rows]"))


def gone(proc) -> bool:
    try:
        return proc.status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


def click_cell(page, col: float, row: int) -> None:
    """A click on the cell (col, row) of Turbodoo's screen."""
    box = page.locator(".xterm-screen").bounding_box()
    cols, rows = size(page)
    page.mouse.click(box["x"] + (col + 0.5) * box["width"] / cols, box["y"] + (row + 0.5) * box["height"] / rows)


def shot(page, evidence, name: str) -> None:
    """A screenshot of the page in the test's evidence folder (kept by CI on a failure)."""
    try:
        page.screenshot(path=str(evidence / f"{name}.png"))
    except Exception:  # noqa: BLE001 - evidence only
        pass


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        try:
            chromium = p.chromium.launch()
        except Exception as exc:  # noqa: BLE001 - no browser installed here
            if STRICT:
                raise
            pytest.skip(f"Chromium is not installed for Playwright: {exc}")
        yield chromium
        chromium.close()


def test_web_001_menus_keys_editor_clipboard_crlf_and_alt_x(browser, box, evidence, no_process_left):
    """--res 120x40: menus by keys and by mouse, Escape, typing Unicode in the editor, Ctrl+C to the system
    clipboard, F2 saving with the file's CRLF line ends, F5 as Turbodoo's Zoom (the page is not reloaded), and
    Alt+X asking about unsaved changes."""
    view = box.root / "views.xml"
    view.write_bytes(b"<odoo>\r\n  <data/>\r\n</odoo>\r\n")
    served = Served(box, "120x40", view)
    try:
        context = browser.new_context(viewport={"width": 1280, "height": 900},
                                      permissions=["clipboard-read", "clipboard-write"])
        page = context.new_page()
        page.goto(served.url)
        assert "token=" not in page.url  # the token left the address: a cookie holds the session
        until(lambda: on_screen(page, "<data/>") and "Alt+X Exit" in screen(page)[39], "Turbodoo's editor", page)
        assert size(page) == (120, 40)
        [session] = served.sessions()

        page.keyboard.press("F10")  # the menu bar by key
        until(lambda: any("Open folder" in r for r in screen(page)[1:10]), "the File menu (F10)", page)
        page.keyboard.press("Escape")
        until(lambda: not any("Open folder" in r for r in screen(page)[1:10]), "the menu closed (Escape)", page)
        search_at = screen(page)[0].index("Search")
        click_cell(page, search_at + 2, 0)  # the menu bar by mouse
        until(lambda: any("Find in files" in r for r in screen(page)[1:16]), "the Search menu (a click)", page)
        page.keyboard.press("Escape")
        page.keyboard.press("Alt+f")  # Alt+letter
        until(lambda: any("Open folder" in r for r in screen(page)[1:10]), "the File menu (Alt+F)", page)
        page.keyboard.press("Escape")
        until(lambda: not any("Open folder" in r for r in screen(page)[1:10]), "the menu closed", page)

        page.keyboard.press("Control+Home")
        page.keyboard.type("é ñ → ")  # Unicode typed in the browser reaches the editor
        until(lambda: on_screen(page, "é ñ → <odoo>"), "the Unicode typed", page)

        page.evaluate("navigator.clipboard.writeText('before')")
        page.keyboard.press("Home")
        page.keyboard.press("Shift+End")
        page.keyboard.press("Control+c")  # Turbodoo's copy reaches the system clipboard
        until(lambda: page.evaluate("navigator.clipboard.readText()") == "é ñ → <odoo>",
              "the selection on the system clipboard", page)

        page.keyboard.press("End")
        page.keyboard.press("F2")  # saved from the browser: the CRLF line ends stay
        until(lambda: view.read_bytes().startswith("é ñ → <odoo>".encode()), "views.xml saved", page)
        assert view.read_bytes() == "é ñ → <odoo>\r\n  <data/>\r\n</odoo>\r\n".encode(), view.read_bytes()

        page.keyboard.press("F5")  # Turbodoo's Zoom: the browser does not reload the page
        time.sleep(0.5)
        assert not gone(session) and served.sessions() == [session], "F5 started another session"
        assert on_screen(page, "é ñ →")
        shot(page, evidence, "web-001-edited")

        page.keyboard.type("x")  # unsaved again
        page.keyboard.press("Alt+x")  # unsaved changes: Turbodoo asks
        until(lambda: on_screen(page, "has been modified"), "the question about unsaved changes", page)
        page.keyboard.press("n")
        until(lambda: page.locator("#ended").is_visible(), "the page to say the session ended", page)
        until(lambda: gone(session), "the session's Turbodoo to end")
        assert view.read_bytes() == "é ñ → <odoo>\r\n  <data/>\r\n</odoo>\r\n".encode()  # No: not saved
        context.close()
    finally:
        code = served.stop()
    assert code == 0, "\n".join(served.said)


def test_web_002_automatic_size_tabs_and_the_server_stopped(browser, box, evidence, no_process_left):
    """--res auto: Turbodoo follows the window; a second tab is a second Turbodoo; closing a tab ends its
    Turbodoo; stopping the server (Ctrl+C) ends every session and leaves no process."""
    (box.root / "__manifest__.py").write_text("{'name': 'Demo'}\n", encoding="utf-8")
    served = Served(box, None, box.root)
    try:
        context = browser.new_context(viewport={"width": 1000, "height": 700})
        page = context.new_page()
        page.goto(served.url)
        until(lambda: on_screen(page, "__manifest__.py") and on_screen(page, "Alt+X Exit"), "Turbodoo's folder",
              page)
        first = size(page)
        page.set_viewport_size({"width": 1400, "height": 900})
        until(lambda: size(page)[0] > first[0] and size(page)[1] > first[1], "the screen to follow the window", page)
        rows = size(page)[1]
        until(lambda: "Alt+X Exit" in screen(page)[rows - 1], "the status line on the new last row", page)

        other = context.new_page()  # the same browser: its cookie lets it in
        other.goto(served.url.split("?")[0])
        until(lambda: on_screen(other, "__manifest__.py"), "a second Turbodoo in the second tab", other)
        until(lambda: len(served.sessions()) == 2, "two sessions")
        sessions = served.sessions()
        other.close()  # its Turbodoo ends with it
        until(lambda: sum(gone(p) for p in sessions) == 1, "the closed tab's Turbodoo to end")
        assert on_screen(page, "__manifest__.py")  # the first tab's Turbodoo goes on
        shot(page, evidence, "web-002-auto")
        context.close()
    finally:
        code = served.stop()
    assert code == 0, "\n".join(served.said)
    until(lambda: all(gone(p) for p in sessions), "every session to end with the server")


def test_web_003_python_completion_and_the_language_server_with_its_session(browser, box, evidence,
                                                                          language_server, no_process_left):
    """Ctrl+Space in the browser lists ``Char`` from basedpyright, started by the session; Enter writes it; when
    the session ends (Alt+X, nothing unsaved after F2), its language server ends with it. The packaged binary
    does not carry basedpyright: it finds the one installed on the PATH, as a user's would."""
    (box.root / "fields_demo.py").write_text(
        "class Fields:\n    def Char(self):\n        return 1\n\n    def Chars(self):\n        return 2\n",
        encoding="utf-8")
    use = box.root / "use.py"
    use.write_text("from fields_demo import Fields\n\n", encoding="utf-8")
    served = Served(box, "120x34", use)
    try:
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()
        page.goto(served.url)
        until(lambda: on_screen(page, "from fields_demo import Fields") and on_screen(page, "Alt+X Exit"),
              "Turbodoo's editor", page)
        [session] = served.sessions()
        # a click on the last line, below the import: it focuses the editor there (keys sent as the first screen
        # is drawn may reach the window that has the focus before the editor takes it)
        row = next(i for i, r in enumerate(screen(page)) if "║3 " in r)
        click_cell(page, screen(page)[row].index("║3 ") + 4, row)
        until(lambda: on_screen(page, " 3:1 "), "the cursor on line 3", page)
        page.keyboard.type("Fields.Ch")
        until(lambda: on_screen(page, "║3  Fields.Ch"), "Fields.Ch typed on line 3", page)
        page.keyboard.press("Escape")
        # Each Ctrl+Space must end, within TurboFrame's COMPLETION_TIMEOUT and one COMPLETION_RETRY (20 s) plus a
        # margin (the first one also waits for the server to start: up to LspSession.start's 60 s), in the list
        # or in "did not answer in time" (#69). Neither is the regression #69 fixed (no answer
        # looked like nothing to complete) and fails at once: asking again never hides it. Only after the explicit
        # message, which a busy machine's first answers from basedpyright may earn, is it asked again, as a user
        # would, four times at most. The deterministic check of #69 is tests/test_completion_timeout.py.
        no_answer = "did not answer in time"
        for attempt in range(1, 5):
            page.keyboard.press("Control+Space")
            until(lambda: on_screen(page, "Chars") or on_screen(page, no_answer),
                  f"the list or {no_answer!r} after Ctrl+Space (attempt {attempt}): silence is #69's regression",
                  page, timeout=90 if attempt == 1 else 25)
            if on_screen(page, "Chars"):
                break
            until(lambda: not on_screen(page, no_answer), "the message to go", page, timeout=15)
        else:
            raise AssertionError(f"basedpyright did not answer four explicit requests:\n" + "\n".join(screen(page)))
        servers = [p for p in served.below() if "pyright" in " ".join(_cmdline(p)).lower()]
        assert servers, "no language server under the session"
        shot(page, evidence, "web-003-completion")
        page.keyboard.press("Enter")
        until(lambda: on_screen(page, "Fields.Char") and not on_screen(page, "Chars"), "Char accepted", page)
        page.keyboard.press("F2")
        until(lambda: use.read_text(encoding="utf-8").rstrip("\n").endswith("Fields.Char"), "use.py saved", page)
        page.keyboard.press("Alt+x")
        until(lambda: page.locator("#ended").is_visible(), "the page to say the session ended", page)
        until(lambda: gone(session), "the session's Turbodoo to end")
        until(lambda: all(gone(p) for p in servers), "its language server to end with it")
        context.close()
    finally:
        code = served.stop()
    assert code == 0, "\n".join(served.said)


def _cmdline(proc) -> list[str]:
    try:
        return proc.cmdline()
    except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
        return []
