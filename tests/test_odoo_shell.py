# SPDX-License-Identifier: GPL-3.0-or-later
"""Run > Odoo shell (docs/architecture/console.md, sections 4 to 7): odoo-bin shell's command, its confirmation,
and the console window with a fake odoo-bin: the keys are the program's until Ctrl+], the status line says how
to leave, closing a running shell asks once, and web mode offers it."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from helpers import dialog_ready, screen_text, wait_for
from turbodoo.services import debug as dbg
from turbodoo.services.debug import odoo_target
from turbodoo.services.lsp import PythonSetup

# What the fake odoo-bin does: say its arguments, then echo each line typed, as a shell would answer.
FAKE_ODOO = '''import sys
print("ARGS", " ".join(sys.argv[1:]), flush=True)
for line in sys.stdin:
    print("GOT", line.strip(), flush=True)
'''


def _checkout(tmp_path: Path) -> PythonSetup:
    community = tmp_path / "odoo"
    (community / "addons").mkdir(parents=True)
    (community / "odoo" / "addons").mkdir(parents=True)
    (community / "odoo-bin").write_text(FAKE_ODOO)
    custom = tmp_path / "custom"
    custom.mkdir()
    return PythonSetup(Path(sys.executable), community, None, (custom,))


def test_the_shell_s_command_puts_shell_first_names_one_database_and_has_no_db_filter(tmp_path: Path):
    setup = _checkout(tmp_path)
    community, custom = setup.community, tmp_path / "custom"
    target = odoo_target(setup, "dev_19", args=["--shell-interface", "python"], shell=True)
    assert target.shell and target.odoo and target.directory == community
    assert target.args == ("shell", f"--addons-path={custom},{community / 'addons'}", "-d", "dev_19",
                           "--shell-interface", "python")
    assert target.title == "Odoo shell: dev_19"
    for args in (["-d", "production"], ["--db-filter=.*"], ["-wsecret"], ["-c", "/etc/odoo.conf"], ["-s"]):
        with pytest.raises(ValueError):
            odoo_target(setup, "dev_19", args=args, shell=True)  # the server's refusals hold for the shell
    assert "--db-filter=^dev_19$" in odoo_target(setup, "dev_19").args  # the server keeps its filter


def test_the_confirmation_says_superuser_and_commit_and_cancels_by_default_when_the_server_is_remote(tmp_path):
    from turbodoo.tui.debug import confirm_start

    target = odoo_target(_checkout(tmp_path), "dev_19", shell=True)
    local = dbg.DatabaseServer("odoo.conf", "localhost", None, "test", "local")
    box = confirm_start(target, local)
    assert box.title == "Open an Odoo shell"
    assert "superuser" in box._text and "env.cr.commit()" in box._text and "(-d: only this name)" in box._text
    assert [b[2] for b in box._buttons] == ["start", "cancel"]  # a local server: Open is the default
    remote = confirm_start(target, dbg.DatabaseServer("odoo.conf", "db.example.test", None, "test", "remote"))
    assert [b[2] for b in remote._buttons] == ["cancel", "start"]  # Enter cancels
    assert remote._buttons[1][0] == "Open on db.example.test"
    assert confirm_start(odoo_target(_checkout(tmp_path / "s"), "dev_19"), local).title == "Start the debugger"


def test_web_mode_offers_the_shell_and_no_system_shell_is_ever_offered(monkeypatch):
    from turboframe.web import WEB_CHILD_ENV
    from turbodoo.tui.app import TurbodooApp

    app = TurbodooApp()
    monkeypatch.setenv(WEB_CHILD_ENV, "1")
    assert app.console_offered()  # docs/architecture/console.md, 7
    assert app.console_menu_items() == []  # TurboFrame's New console: never
    import importlib.util

    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: None)
    assert not app.console_offered()  # a build without pyavt offers no shell it could not open


@pytest.mark.timeout(120)
async def test_the_shell_window_keeps_the_keys_until_ctrl_bracket_and_closing_it_asks(tmp_path: Path, monkeypatch):
    from textual_vision.constants import Command
    from turbodoo.tui.app import TurbodooApp
    from turbodoo.tui.debug import OdooDialog
    from turbodoo.tui.odoo_shell import CM_ODOO_SHELL, OdooShellWindow

    setup = _checkout(tmp_path)
    monkeypatch.setattr(dbg, "database_server", lambda target, *a, **k: dbg.DatabaseServer("odoo.conf", "localhost", None, "test", "local"))
    folder = tmp_path / "custom"
    app = TurbodooApp(folder, python=setup)
    async with app.run_test(size=(140, 40)) as pilot:
        await wait_for(pilot, lambda: app.folder is not None, what="the folder")
        app.run_command(CM_ODOO_SHELL)
        await wait_for(pilot, lambda: dialog_ready(app), what="the dialog")
        dialog = app.screen.dialog
        assert isinstance(dialog, OdooDialog) and dialog.shell
        dialog.database.data = "dev_19"
        await pilot.press("enter")
        await wait_for(pilot, lambda: "Open an Odoo shell" in screen_text(app), what="the confirmation")
        await pilot.press("enter")  # Open: a local server
        await wait_for(pilot, lambda: app.shell_windows(), what="the shell's window")
        window = app.shell_windows()[0]
        await wait_for(pilot, lambda: window.running and app.focused is window.view, what="the shell running")
        await wait_for(pilot, lambda: "ARGS shell" in screen_text(app), what="odoo-bin shell's arguments")
        assert "-d dev_19" in screen_text(app) and "--db-filter" not in screen_text(app)
        assert "Ctrl+] back to the desktop" in screen_text(app)  # the status line

        # Turbodoo's shortcuts are the program's keys: Alt+X does not exit, Ctrl+W does not close
        for key in ("alt+x", "ctrl+w", "ctrl+b", "f5", "ctrl+f"):
            await pilot.press(key)
        await pilot.pause(0.2)
        assert app.is_running and window in app.windows() and not dialog_ready(app)
        for key in "hi":
            await pilot.press(key)
        await pilot.press("enter")
        await wait_for(pilot, lambda: "GOT " in screen_text(app), what="the typed line echoed by the program")

        # Ctrl+] gives the keyboard back: Ctrl+W closes, and asks first, Cancel by default
        await pilot.press("ctrl+right_square_bracket")
        await pilot.press("ctrl+w")
        await wait_for(pilot, lambda: "Odoo shell running" in screen_text(app), what="the question")
        await pilot.press("enter")
        await wait_for(pilot, lambda: not dialog_ready(app), what="the question answered")
        assert window in app.windows() and window.running

        # Leaving Turbodoo asks the same, once
        app.run_command(Command.QUIT)
        await wait_for(pilot, lambda: "Odoo shell running" in screen_text(app), what="the question at exit")
        await pilot.press("enter")
        await wait_for(pilot, lambda: not dialog_ready(app), what="the question answered")
        assert app.is_running

        # End: the window closes and the program with it
        session = window.view.session
        app.request_close(window)
        await wait_for(pilot, lambda: "Odoo shell running" in screen_text(app), what="the question")
        await pilot.press("e")
        await wait_for(pilot, lambda: window not in app.windows(), what="the window closed")
        await wait_for(pilot, lambda: session.closed, what="the program ended")
        assert not isinstance(app.active_window(), OdooShellWindow)


@pytest.mark.timeout(120)
async def test_instances_odoo_shell_opens_the_route_s_shell_after_a_confirmation_that_cancels_by_default(
        tmp_path: Path):
    import json

    from turbodoo.services import settings as store
    from turbodoo.tui.app import TurbodooApp
    from turbodoo.tui.odoo_shell import CM_INSTANCE_SHELL

    root = tmp_path / "ws"
    (root / ".turbodoo").mkdir(parents=True)
    (root / "odoo-bin").write_text(FAKE_ODOO)
    routes = [{"name": "local", "kind": "odoo_shell", "python": sys.executable, "odoo_bin": "odoo-bin",
               "interactive": True}]
    (root / ".turbodoo" / "settings.json").write_text(json.dumps(
        {"schema": 1, "instances": {"dev": {"database": "acme_dev", "routes": routes}}}))
    store.trust(root)
    app = TurbodooApp(root)
    async with app.run_test(size=(140, 40)) as pilot:
        await wait_for(pilot, lambda: app.folder is not None, what="the folder")
        app.run_command(CM_INSTANCE_SHELL)
        await wait_for(pilot, lambda: dialog_ready(app) and "local" in screen_text(app), what="the route picker")
        await wait_for(pilot, lambda: type(app.focused).__name__ == "PickList", what="the list focused")
        await pilot.press("enter")  # Enter on a row chooses it
        await wait_for(pilot, lambda: "Open an Odoo shell" in screen_text(app), what="the confirmation")
        assert "Route: local (odoo_shell)" in screen_text(app) and "superuser" in screen_text(app)
        await pilot.press("enter")  # Cancel is the default: nothing opens
        await wait_for(pilot, lambda: not dialog_ready(app), what="the confirmation answered")
        assert not app.shell_windows()

        app.run_command(CM_INSTANCE_SHELL)
        await wait_for(pilot, lambda: dialog_ready(app) and "local" in screen_text(app), what="the route picker")
        await wait_for(pilot, lambda: type(app.focused).__name__ == "PickList", what="the list focused")
        await pilot.press("enter")
        await wait_for(pilot, lambda: "Open an Odoo shell" in screen_text(app), what="the confirmation")
        await pilot.press("tab")
        await pilot.press("enter")  # Open, on purpose
        await wait_for(pilot, lambda: app.shell_windows(), what="the shell's window")
        window = app.shell_windows()[0]
        assert window.title == "Odoo shell: dev (local)"
        await wait_for(pilot, lambda: "ARGS shell -d acme_dev" in screen_text(app), what="the route's command")
        assert "--log-level" not in screen_text(app)
        session = window.view.session
        await app.close_window(window, ask=False)
        await wait_for(pilot, lambda: session is None or session.closed, what="the program ended")


@pytest.mark.skipif(sys.platform == "win32", reason="the fake docker and ssh are POSIX scripts")
@pytest.mark.parametrize(("route", "expected"), [
    ({"name": "box", "kind": "docker_exec", "container": "acme-odoo-1"},
     "ARGS exec -it acme-odoo-1 odoo shell -d acme_dev"),
    ({"name": "remote", "kind": "ssh", "host": "staging.example.test", "odoo_bin": "/opt/odoo/odoo-bin"},
     "-t -- staging.example.test"),
])
@pytest.mark.timeout(120)
async def test_instances_odoo_shell_through_docker_and_ssh_attaches_a_terminal(tmp_path: Path, monkeypatch,
                                                                               route: dict, expected: str):
    import json
    import os

    from turbodoo.services import settings as store
    from turbodoo.tui.app import TurbodooApp
    from turbodoo.tui.odoo_shell import CM_INSTANCE_SHELL

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("docker", "ssh"):  # say the arguments, then echo, as the shell behind them would
        fake = bin_dir / name
        fake.write_text(f"#!{sys.executable}\n{FAKE_ODOO}")
        fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    root = tmp_path / "ws"
    (root / ".turbodoo").mkdir(parents=True)
    (root / ".turbodoo" / "settings.json").write_text(json.dumps(
        {"schema": 1, "instances": {"dev": {"database": "acme_dev", "routes": [{**route, "interactive": True}]}}}))
    store.trust(root)
    app = TurbodooApp(root)
    async with app.run_test(size=(140, 40)) as pilot:
        await wait_for(pilot, lambda: app.folder is not None, what="the folder")
        app.run_command(CM_INSTANCE_SHELL)
        await wait_for(pilot, lambda: dialog_ready(app) and route["name"] in screen_text(app), what="the picker")
        await wait_for(pilot, lambda: type(app.focused).__name__ == "PickList", what="the list focused")
        await pilot.press("enter")
        await wait_for(pilot, lambda: "Open an Odoo shell" in screen_text(app), what="the confirmation")
        await pilot.press("tab")
        await pilot.press("enter")  # Open
        await wait_for(pilot, lambda: app.shell_windows(), what="the shell's window")
        await wait_for(pilot, lambda: expected in screen_text(app), what="the route's command with a terminal")
        window = app.shell_windows()[0]
        await app.close_window(window, ask=False)
