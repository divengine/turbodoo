# SPDX-License-Identifier: GPL-3.0-or-later
"""Git integration (#21) on a throwaway repository: status, stage, commit, history, and the windows.

The repository is made here with its own identity and no signing, so the user's git settings never matter.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from helpers import dialog_ready, wait_for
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


def test_turbodoos_windows_offer_no_destructive_or_remote_operation():
    """The service (TurboFrame's) can discard, switch, merge, stash, amend and talk to a remote; Turbodoo's
    interface calls none of them: it reads, stages, unstages and makes new commits only."""
    import re

    from helpers import SRC

    offered = set()
    for path in sorted((SRC / "tui").rglob("*.py")):
        offered |= set(re.findall(r"\bgit\.(\w+)\(", path.read_text(encoding="utf-8")))
    assert offered, "the interface calls the service"
    assert not offered & {"discard", "push", "pull", "fetch", "merge", "abort_merge", "stash", "unstash",
                          "drop_stash", "switch", "delete_branch", "create_branch"}, offered
    assert "amend=" not in (SRC / "tui" / "git.py").read_text(encoding="utf-8")  # new commits only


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
