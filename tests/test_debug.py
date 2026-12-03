# SPDX-License-Identifier: GPL-3.0-or-later
"""The Python debugger: DAP framing, the Odoo launch target, a real debugpy session, and the IDE driving one.

The tests that start debugpy are skipped where it is not installed (``pip install "turbodoo[python]"``);
CI installs it.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

import pytest

from helpers import wait_for
from turbodoo.core.dap import Framer, encode, traceback_place
from turbodoo.services import debug as dbg
from turbodoo.services.debug import DebugSession, odoo_target, script_target
from turbodoo.services.lsp import PythonSetup

needs_debugpy = pytest.mark.skipif(dbg.find_adapter() is None, reason="needs debugpy (pip install 'turbodoo[python]')")

PROGRAM = '''import sys


def subtotal(quantity, price):
    amount = quantity * price
    return amount


def total(lines):
    result = 0
    for quantity, price in lines:
        result += subtotal(quantity, price)
    return result


print("total", total([(2, 10), (3, 5)]))
print("done", file=sys.stderr)
'''
LOOP = "import time\ncount = 0\nwhile True:\n    count += 1\n    time.sleep(0.01)\n"


def test_messages_are_framed_whole_and_the_odoo_target_names_one_database(tmp_path: Path):
    messages = [{"seq": 1, "type": "event", "event": "output", "body": {"output": "héllo\n"}},
                {"seq": 2, "type": "response", "request_seq": 1, "success": True}]
    data = b"".join(encode(m) for m in messages)
    framer = Framer()
    got = [m for i in range(0, len(data), 7) for m in framer.feed(data[i:i + 7])]  # in small pieces
    assert got == messages
    assert traceback_place('  File "/srv/x.py", line 12, in f') == ("/srv/x.py", 12)

    community = tmp_path / "odoo"
    (community / "addons").mkdir(parents=True)
    (community / "odoo" / "addons").mkdir(parents=True)
    (community / "odoo-bin").write_text("")
    custom = tmp_path / "custom"
    custom.mkdir()
    setup = PythonSetup(Path(sys.executable), community, None, (custom,))
    with pytest.raises(ValueError, match="never chooses"):
        odoo_target(setup, "  ")
    # every form Odoo 19's optparse takes (checked against its parser): attached, clustered, =, abbreviated
    refused = {
        "password": [["-wsecret"], ["-w", "secret"], ["--db_password=secret"], ["--db_password", "secret"],
                     ["--db_pass=secret"], ["-rodoo", "-wsecret"]],
        "database goes": [["-dproduction"], ["-d", "production"], ["--database=production"], ["--datab=production"],
                          ["--db-filter=.*"], ["--db-f=.*"], ["-i", "-dproduction"]],
        "configuration file goes": [["-c", "/etc/odoo.conf"], ["-c/etc/odoo.conf"], ["--config=/etc/odoo.conf"],
                                    ["--conf", "/etc/odoo.conf"]],
        "addons path": [["--addons-path=/srv/addons"], ["--addons=/srv/addons"]],
        "save": [["-s"], ["-sdproduction"], ["--save"]],
    }
    for why, cases in refused.items():
        for args in cases:
            with pytest.raises(ValueError, match=why):
                odoo_target(setup, "dev", args=args)
    for args in (["-u", "sale"], ["-p8097"], ["--http-port=8097"], ["--dev", "xml"], ["--data-dir=/tmp/d"],
                 ["--db_host=localhost"], ["--db_port=5433"], ["-r", "odoo"], ["--db-template=template1"]):
        odoo_target(setup, "dev", args=args)  # accepted
    target = odoo_target(setup, "dev_19", args=["--http-port=8097"])
    assert target.program == community / "odoo-bin" and target.directory == community
    assert target.args == (f"--addons-path={custom},{community / 'addons'}", "-d", "dev_19",
                           "--db-filter=^dev_19$", "--http-port=8097")
    assert "dev_19" in target.shown and target.shown.startswith(str(Path(sys.executable)))


async def _until(predicate, what: str, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        await asyncio.sleep(0.02)


@needs_debugpy
@pytest.mark.timeout(120)
async def test_a_real_session_stops_steps_shows_the_stack_and_variables_and_ends(tmp_path: Path):
    program = (tmp_path / "invoice.py").resolve()  # macOS: /var is /private/var
    program.write_text(PROGRAM)
    session = DebugSession(script_target(Path(sys.executable), program))
    await session.start({program: {5}})
    await _until(lambda: session.paused, "the breakpoint")
    frames = await session.stack()
    assert [(f.name, f.location.line) for f in frames[:3]] == [("subtotal", 5), ("total", 12), ("<module>", 16)]
    assert dbg.same_file(frames[0].location.path, program)
    scopes = await session.scopes(frames[0].id)
    assert scopes[0].name == "Locals"
    assert {(v.name, v.value) for v in await session.variables(scopes[0].reference)} >= {("quantity", "2"),
                                                                                           ("price", "10")}
    for how, line in (("next", 6), ("stepOut", 12), ("next", 11), ("next", 12), ("stepIn", 5)):
        await session.resume(how)
        await _until(lambda: session.paused, how)
        assert (await session.stack())[0].location.line == line, how
    await session.set_breakpoints(program, set())
    await session.resume("continue")
    await _until(lambda: session.state == "ended", "the end")
    assert session.exit_code == 0 and not session.reset
    assert ("stdout", "total 35") in session.output and ("stderr", "done") in session.output
    await asyncio.wait_for(session.closed.wait(), 10)  # the adapter is gone too


@needs_debugpy
@pytest.mark.timeout(120)
async def test_program_reset_ends_a_running_program(tmp_path: Path):
    program = (tmp_path / "loop.py").resolve()
    program.write_text(LOOP)
    session = DebugSession(script_target(Path(sys.executable), program))
    await session.start()
    await _until(lambda: session.pid is not None, "the program's process")
    pid = session.pid
    await session.stop()
    assert session.state == "ended" and session.reset
    if sys.platform != "win32":
        await _until(lambda: not _alive(pid), "the program to end", timeout=10)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # a zombie (not reaped yet) has ended
        return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
    except OSError:
        return True


@needs_debugpy
@pytest.mark.timeout(120)
async def test_the_editor_sets_a_breakpoint_and_the_debugger_stops_steps_and_resets(tmp_path: Path):
    from turbodoo.tui.app import TurbodooApp
    from turbodoo.tui.debug import CallStackWindow, OutputWindow, VariablesWindow

    program = (tmp_path / "invoice.py").resolve()  # macOS: /var is /private/var
    program.write_text(PROGRAM)
    app = TurbodooApp(program, python=PythonSetup(Path(sys.executable)))
    async with app.run_test(size=(150, 44)) as pilot:
        await wait_for(pilot, lambda: app.editors(), what="the editor")
        window = app.editors()[0]
        await wait_for(pilot, lambda: window.editor.has_focus, what="the editor's focus")
        window.editor.go_to(4)
        await pilot.press("ctrl+f8")
        assert app.breakpoints == {program: {5}} and window.editor.breakpoint_rows == {4}
        await pilot.press("ctrl+f9")
        await wait_for(pilot, lambda: app.paused and window.editor.execution_row == 4, timeout=60, what="the stop")
        stack = next(w for w in app.windows() if isinstance(w, CallStackWindow))
        values = next(w for w in app.windows() if isinstance(w, VariablesWindow))
        await wait_for(pilot, lambda: stack.lines[:2] == ["► subtotal  invoice.py:5", "  total  invoice.py:12"],
                       what="the call stack")
        await wait_for(pilot, lambda: "quantity = 2" in [line.strip() for line in values.lines],
                       what="the variables")
        assert "Paused at invoice.py:5" in app.debug_hint()
        await pilot.press("f8")
        await wait_for(pilot, lambda: window.editor.execution_row == 5, what="the step over")
        await pilot.press("shift+f8")
        await wait_for(pilot, lambda: app.paused and window.editor.execution_row == 11, what="the step out")
        await pilot.press("ctrl+f2")
        await wait_for(pilot, lambda: app.debug_session.state == "ended" and window.editor.execution_row is None,
                       timeout=20, what="the program reset")
        output = next(w for w in app.windows() if isinstance(w, OutputWindow))
        await wait_for(pilot, lambda: output.items and "program reset" in output.items[-1].text, what="the output")
        assert output.items[0].text.startswith("$ ")


def test_the_database_server_is_reported_from_odoo_s_sources_and_unknown_is_unverified(tmp_path: Path):
    community = tmp_path / "odoo"
    (community / "addons").mkdir(parents=True)
    (community / "odoo-bin").write_text("")
    setup = PythonSetup(Path(sys.executable), community)
    home = tmp_path / "home"
    home.mkdir()
    conf = tmp_path / "dev.conf"
    conf.write_text("[options]\ndb_host = db.example.com\ndb_port = 5433\ndb_password = s3cret\n")

    def server(env=None, *, config=None, args=()):
        return dbg.database_server(odoo_target(setup, "dev", config=config, args=list(args)), env or {}, home)

    local = server()  # no configuration, no environment: libpq's own socket
    assert local.state == "local" and local.host == "" and "does not exist" in local.config
    remote = server(config=conf)
    assert (remote.state, remote.host, remote.port, remote.source) == ("remote", "db.example.com", "5433",
                                                                      "db_host in dev.conf")
    assert "-c" in remote.config and "s3cret" not in remote.shown + remote.config + " ".join(dbg.odoo_warnings(remote))
    assert server({"PGHOST": "localhost"}, config=conf).state == "local"  # Odoo: the environment before the file
    assert server({"PGHOST": "localhost"}, config=conf, args=["--db_host=pg.internal"]).source == "--db_host"
    assert server({"ODOO_RC": str(conf)}).host == "db.example.com"
    rc = community / "odoo.conf" if sys.platform == "win32" else home / ".odoorc"  # Odoo's default file
    rc.write_text("[options]\ndb_host = False\n")
    assert server().state == "local" and rc.name in server().config
    assert server({"PGSERVICE": "prod"}).state == "unverified"
    assert server({"PGHOSTADDR": "10.0.0.5"}).state == "remote"
    rc.write_text("db_host = nowhere\n")  # no [options] header: Odoo itself would fail on it
    broken = server()
    assert broken.state == "unverified" and broken.host is None and "unverified" in broken.shown

    from turbodoo.tui.debug import CM_START, confirm_start

    target = odoo_target(setup, "dev", config=conf)
    box = confirm_start(target, dbg.database_server(target, {}, home))
    assert "REMOTE" in box._text and "WARNING" in box._text and "s3cret" not in box._text
    assert box._buttons[0][1] != CM_START  # Enter cancels; starting there needs the other button
    unverified = confirm_start(target, broken)
    assert "unverified" in unverified._text and unverified._buttons[0][1] != CM_START  # Enter cancels here too
    assert confirm_start(target, local)._buttons[0][1] == CM_START  # a local server: Enter starts

    # loopback is decided by the address, not by how a name begins
    rc.unlink()  # the malformed file above would make every host unverified
    for host in ("", "localhost", "127.0.0.1", "127.1.2.3", "::1", "/var/run/postgresql", "@pg", "localhost,::1"):
        assert server({"PGHOST": host}).state == "local", host
    for host in ("127.attacker.example", "127.0.0.1.nip.io", "db.example.com", "10.0.0.5", "localhost,10.0.0.5"):
        assert server({"PGHOST": host}).state == "remote", host


async def test_the_call_stack_before_a_session_says_the_program_is_not_running(tmp_path: Path):
    from helpers import screen_text
    from turbodoo.tui.app import TurbodooApp
    from turbodoo.tui.debug import CM_CALL_STACK, CallStackWindow

    program = tmp_path / "invoice.py"
    program.write_text(PROGRAM)
    app = TurbodooApp(program)
    async with app.run_test(size=(150, 44)) as pilot:
        await wait_for(pilot, lambda: app.editors(), what="the editor")
        app.run_command(CM_CALL_STACK)
        await wait_for(pilot, lambda: any(isinstance(w, CallStackWindow) for w in app.windows()), what="Call stack")
        stack = next(w for w in app.windows() if isinstance(w, CallStackWindow))
        await wait_for(pilot, lambda: "(not running)" in screen_text(app), what="the empty text on the screen")
        assert stack.lines == ["(not running)"]


def test_run_parameters_split_as_the_system_does_and_bad_quoting_is_refused(monkeypatch):
    """Run > Program and arguments splits with TurboFrame's split_arguments(strict=True): quotes keep spaces and
    do not reach the program (on Windows too, divengine/turboframe#56), and bad quoting is a ValueError the
    dialog shows instead of a guess."""
    from turbodoo.tui import debug as ui

    for platform in ("linux", "win32"):
        monkeypatch.setattr(sys, "platform", platform)
        assert ui.split_arguments('--db "two words" -v', strict=True) == ["--db", "two words", "-v"], platform
        with pytest.raises(ValueError):
            ui.split_arguments('--db "open', strict=True)


async def test_the_program_dialog_takes_quoted_arguments_and_refuses_bad_quoting(tmp_path: Path):
    from helpers import dialog_ready, screen_text
    from turbodoo.tui.app import TurbodooApp
    from turbodoo.tui.debug import CM_PROGRAM, ProgramDialog

    program = tmp_path / "invoice.py"
    program.write_text(PROGRAM)
    app = TurbodooApp(program, python=PythonSetup(Path(sys.executable)))
    async with app.run_test(size=(150, 44)) as pilot:
        await wait_for(pilot, lambda: app.editors(), what="the editor")
        app.run_command(CM_PROGRAM)
        await wait_for(pilot, lambda: dialog_ready(app), what="the dialog")
        dialog = app.screen.dialog
        assert isinstance(dialog, ProgramDialog)
        dialog.args.data = '--db "open'
        await pilot.press("enter")
        await wait_for(pilot, lambda: "quotation" in screen_text(app), what="the bad quoting said")
        assert dialog.target is None and app.screen.dialog is dialog
        dialog.args.data = '--db "two words"'
        await pilot.press("enter")
        await wait_for(pilot, lambda: app.debug_target is not None, what="the program chosen")
        assert app.debug_target.args == ("--db", "two words")
