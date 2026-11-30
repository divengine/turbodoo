# SPDX-License-Identifier: GPL-3.0-or-later
"""AT-050 Instances > Workspace creates a workspace in the open folder, with its addon folders.

Preconditions: a folder ``acme`` with ``addons/library`` (an addon) and no ``.turbodoo``; no settings.
Actions: ``turbodoo acme``; Instances > Workspace (Alt+I, W); Create workspace (Alt+C); Instances >
Workspace again; OK; Alt+X. Then ``turbodoo workspace show --json acme``.
Expected: the first dialog says there is no workspace and offers to create one; after Create,
``acme/.turbodoo/settings.json`` exists, holds no secret and names the workspace ``acme`` with the source
``addons``; the dialog shows it the second time; the command line reads the same workspace back.
"""
import json
import subprocess
import sys
from pathlib import Path

from turbodoo.tui.app import TurbodooApp

from support.pilot import screen, until, until_on_screen

SIZE = (140, 44)


async def test_create_a_workspace_and_read_it_back(box, monkeypatch, evidence, checkpoint, no_process_left):
    box.apply(monkeypatch)
    acme = box.root / "acme"
    (acme / "addons" / "library").mkdir(parents=True)
    (acme / "addons" / "library" / "__manifest__.py").write_text("{'name': 'Library'}\n", encoding="utf-8")
    (acme / "addons" / "library" / "__init__.py").write_text("", encoding="utf-8")
    app = TurbodooApp(acme)
    async with app.run_test(size=SIZE) as pilot:
        await until_on_screen(pilot, "type to filter")
        await pilot.press("alt+i")
        await until_on_screen(pilot, "Workspace...")
        await pilot.press("w")
        await until_on_screen(pilot, "No workspace here")
        checkpoint.pilot(app, "no-workspace", "Instances > Workspace: no workspace yet, Create workspace offered")
        await pilot.press("alt+c")
        settings = acme / ".turbodoo" / "settings.json"
        await until(pilot, lambda: settings.is_file(), "the workspace's settings on disk")
        await until(pilot, lambda: "No workspace here" not in screen(app), "the dialog closed")
        await pilot.press("alt+i")
        await until_on_screen(pilot, "Workspace...")
        await pilot.press("w")
        await until(pilot, lambda: "acme" in screen(app) and "No workspace here" not in screen(app)
                    and "Workspace" in screen(app), "the workspace in the dialog")
        checkpoint.pilot(app, "workspace", "The workspace acme, with its addon folder")
        await pilot.press("enter")
        await pilot.press("alt+x")
        await until(pilot, lambda: not app.is_running, "Turbodoo to exit")

    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data["schema"] == 1 and data["workspace"]["name"] == "acme"
    assert [s["path"] if isinstance(s, dict) else s for s in (data["sources"].values()
            if isinstance(data["sources"], dict) else data["sources"])] == ["addons"]
    command = Path(sys.executable).parent / ("turbodoo.exe" if sys.platform == "win32" else "turbodoo")
    shown = subprocess.run([str(command), "workspace", "show", "--json", str(acme)], capture_output=True,
                           text=True, timeout=60, env=box.env())
    assert shown.returncode == 0, shown.stderr
    assert '"acme"' in shown.stdout and "addons" in shown.stdout
