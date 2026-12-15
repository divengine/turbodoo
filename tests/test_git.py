# SPDX-License-Identifier: GPL-3.0-or-later
"""Git integration (#21) on a throwaway repository: status, stage, commit, history, and the windows.

The repository is made here with its own identity and no signing, so the user's git settings never matter.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from helpers import dialog_ready, screen_text, wait_for
from turbodoo.services import git
from turbodoo.tui.app import TurbodooApp
from turbodoo.tui.dialogs import DialogScreen
from turbodoo.tui.git import CM_GIT_CHANGES, CM_GIT_HISTORY, CommitDialog, GitChangesWindow, GitHistoryWindow

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
SIZE = (160, 44)
MODEL = 'from odoo import fields, models\n\n\nclass Book(models.Model):\n    _name = "library.book"\n'


def sh(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path.resolve() / "addons"
    (root / "library" / "models").mkdir(parents=True)
    (root / "library" / "__manifest__.py").write_bytes(b"{'name': 'Library'}\n")
    (root / "library" / "models" / "book.py").write_bytes(MODEL.encode())
    sh(root, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Test"), ("user.email", "test@example.invalid"), ("commit.gpgsign", "false"),
                       ("core.autocrlf", "false")):
        sh(root, "config", key, value)
    sh(root, "add", "-A")
    sh(root, "commit", "-qm", "Library addon")
    return root


async def test_turbodoos_git_offers_no_destructive_or_remote_operation(repo):
    """TurboFrame's Git menu can discard, amend, stash, merge, switch, blame and talk to a remote; Turbodoo
    offers none of it (GIT_FEATURES is empty): not in the menu, not in the windows' local menus, not by their
    keys, not in the commit dialog, not by a command sent by hand. It reads, stages, unstages and makes new
    commits only."""
    from turbodoo.tui import git as ui

    path = repo / "library" / "models" / "book.py"
    changed = MODEL + "    pages = fields.Integer()\n"
    path.write_bytes(changed.encode())
    app = TurbodooApp(path)
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.editors(), what="the editor")
        assert app.GIT_FEATURES == frozenset()
        reading = {ui.CM_GIT_CHANGES, ui.CM_GIT_HISTORY, ui.CM_GIT_COMMIT, ui.CM_GIT_DIFF_FILE, ui.CM_GIT_FILE_HISTORY}
        assert set(app.git_commands()) == reading
        assert {int(i.command) for i in app.git_menu_items() if hasattr(i, "command")} == reading
        for command in (ui.CM_GIT_BRANCHES, ui.CM_GIT_PULL, ui.CM_GIT_PUSH, ui.CM_GIT_FETCH, ui.CM_GIT_BLAME):
            await app.git_command(command)  # sent by hand: nothing happens
        assert not any(isinstance(w, (ui.GitBranchesWindow, ui.BlameWindow)) for w in app.windows())

        app.run_command(ui.CM_GIT_CHANGES)
        await wait_for(pilot, lambda: any(isinstance(w, GitChangesWindow) for w in app.windows()), what="Changes")
        changes = next(w for w in app.windows() if isinstance(w, GitChangesWindow))
        await wait_for(pilot, lambda: changes.change is not None, timeout=15, what="the change under the bar")
        destructive = {ui.CM_GIT_DISCARD, ui.CM_GIT_AMEND, ui.CM_GIT_STASH, ui.CM_GIT_ABORT_MERGE, ui.CM_GIT_PULL,
                       ui.CM_GIT_PUSH, ui.CM_GIT_FETCH, ui.CM_GIT_NEW_BRANCH, ui.CM_GIT_MERGE, ui.CM_GIT_SWITCH}
        offered = {int(i.command) for i in app.git_menu(changes).items if hasattr(i, "command")}
        assert offered and not offered & destructive, offered
        changes.git_tree.focus()
        await wait_for(pilot, lambda: "Space stage/unstage" in app.status_line.hint(0), what="the hint")
        assert "discard" not in app.status_line.hint(0)  # the status line offers only what there is
        await pilot.press("delete")  # TurboFrame's discard key: not offered
        await pilot.press("space")  # stage: what comes after the delete, once it is done
        await wait_for(pilot, lambda: changes.status.area("staged"), timeout=15, what="the file staged")
        assert path.read_bytes() == changed.encode()

        app.run_command(ui.CM_GIT_COMMIT)
        await wait_for(pilot, lambda: dialog_ready(app), what="the commit dialog")
        dialog = app.screen.dialog
        assert isinstance(dialog, CommitDialog) and not dialog.AMEND and "Amend" not in screen_text(app)
        await pilot.press("escape")
        await wait_for(pilot, lambda: not isinstance(app.screen, DialogScreen), what="the dialog closed")

        history = await app.open_git(GitHistoryWindow)
        await wait_for(pilot, lambda: history.chosen_commit is not None, timeout=15, what="a commit")
        await wait_for(pilot, lambda: "Enter its diff" in app.status_line.hint(0), what="the history's hint")
        assert "branch" not in app.status_line.hint(0)
        offered = {int(i.command) for i in app.git_menu(history).items if hasattr(i, "command")}
        assert offered and not offered & destructive, offered


async def test_the_diff_of_a_file_in_the_editors_colours_and_side_by_side_kept(repo):
    """TurboFrame's diff viewer, set up by Turbodoo: the code in its editor's colours, and the side-by-side
    choice (s) kept in the user's preferences for the next viewer."""
    from turboframe.ui.diffview import SETTING

    from turbodoo.services import preferences
    from turbodoo.tui.git import CM_GIT_DIFF_FILE, DiffView, DiffWindow

    path = repo / "library" / "models" / "book.py"
    path.write_bytes((MODEL + '    pages = fields.Integer()\n').encode())
    app = TurbodooApp(path)
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.editors(), what="the editor")
        app.run_command(CM_GIT_DIFF_FILE)
        await wait_for(pilot, lambda: any(isinstance(w, DiffWindow) and w.view.rows for w in app.windows()),
                       timeout=15, what="the diff of the file")
        view = next(w for w in app.windows() if isinstance(w, DiffWindow)).view
        assert isinstance(view, DiffView) and not view.side_by_side
        added = next(line for f in view.diff.files for h in f.hunks for line in h.lines if line.kind == "+")
        assert {kind for _start, _end, kind in view._syntax[id(added)]} >= {"variable", "operator"}
        await wait_for(pilot, lambda: view.has_focus, what="the diff focused")
        await pilot.press("s")
        await wait_for(pilot, lambda: view.side_by_side, what="side by side")
        assert preferences.load()[SETTING] is True
        assert DiffView().side_by_side  # the next viewer


async def test_save_marks_the_explorer_then_stage_and_commit_from_the_windows(repo):
    path = repo / "library" / "models" / "book.py"
    app = TurbodooApp(path)
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.editors() and app.explorer() is not None, what="the desktop")
        window = app.editors()[0]
        window.editor.insert('    pages = fields.Integer()\n', window.editor.document.end)
        await pilot.press("f2")
        tree = app.explorer().explorer_tree
        await wait_for(pilot, lambda: tree.git_files.get(path) == "M", timeout=15, what="the Explorer's M")
        await wait_for(pilot, lambda: window.editor.change_rows, timeout=15, what="the gutter marks")

        app.run_command(CM_GIT_CHANGES)
        await wait_for(pilot, lambda: any(isinstance(w, GitChangesWindow) for w in app.windows()), what="Changes")
        changes = next(w for w in app.windows() if isinstance(w, GitChangesWindow))
        await wait_for(pilot, lambda: changes.change is not None, what="the change under the bar")
        changes.git_tree.focus()
        await pilot.press("space")  # stage it
        await wait_for(pilot, lambda: "M " in sh(repo, "status", "--porcelain")[:2], timeout=15, what="staged")

        await pilot.press("ctrl+k")
        await wait_for(pilot, lambda: dialog_ready(app)
                       and isinstance(app.screen.dialog, CommitDialog), what="the commit dialog")
        await pilot.press("escape")  # Esc in the message cancels
        await wait_for(pilot, lambda: not isinstance(app.screen, DialogScreen), what="the dialog to close")
        assert sh(repo, "log", "--format=%s") == "Library addon\n"

        changes.git_tree.focus()
        await pilot.press("ctrl+k")
        await wait_for(pilot, lambda: dialog_ready(app), what="the commit dialog")
        await pilot.press("ctrl+j")  # an empty message is refused
        await wait_for(pilot, lambda: "Write a message" in str(app.screen.dialog.what.render()),
                       what="the refusal")
        assert isinstance(app.screen, DialogScreen)
        await pilot.press(*"Library: pages")
        await pilot.press("ctrl+j")
        await wait_for(pilot, lambda: sh(repo, "log", "-1", "--format=%s") == "Library: pages\n", timeout=15,
                       what="the commit")

        app.run_command(CM_GIT_HISTORY)
        await wait_for(pilot, lambda: any(isinstance(w, GitHistoryWindow) and w.commits for w in app.windows()),
                       timeout=15, what="the history")
        history = next(w for w in app.windows() if isinstance(w, GitHistoryWindow))
        assert [c.subject for c in history.commits if c.oid] == ["Library: pages", "Library addon"]
