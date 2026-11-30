# SPDX-License-Identifier: GPL-3.0-or-later
"""Git integration (#21) on a throwaway repository: status, stage, commit, history, and the windows.

The repository is made here with its own identity and no signing, so the user's git settings never matter.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest

from helpers import wait_for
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


def test_status_stage_unstage_commit_and_log(repo):
    book = repo / "library" / "models" / "book.py"
    book.write_bytes((MODEL + '    pages = fields.Integer()\n').encode())
    (repo / "NOTES.md").write_bytes(b"notes\n")

    async def flow():
        state = await git.status(repo)
        assert {(c.area, c.path) for c in state.changes} == {("changes", "library/models/book.py"),
                                                             ("untracked", "NOTES.md")}
        assert state.branch == "main"
        await git.stage(repo, ["library/models/book.py"])
        assert [c.path for c in (await git.status(repo)).area("staged")] == ["library/models/book.py"]
        assert "+    pages = fields.Integer()" in await git.diff_of(repo, (await git.status(repo)).area("staged")[0])
        await git.unstage(repo, ["library/models/book.py"])
        assert not (await git.status(repo)).area("staged")
        await git.stage(repo, ["library/models/book.py"])
        result = await git.commit(repo, "Library: pages")
        assert result.ok, result.output
        commits = await git.log(repo)
        assert [c.subject for c in commits if c.oid][:2] == ["Library: pages", "Library addon"]
        assert [c.path for c in (await git.status(repo)).changes] == ["NOTES.md"]  # untracked stays untouched

    asyncio.run(flow())


def test_the_service_offers_no_destructive_or_remote_operation():
    for name in ("discard", "push", "pull", "fetch", "merge", "abort_merge", "stash", "drop_stash", "switch",
                 "delete_branch", "create_branch"):
        assert not hasattr(git, name), name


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
        await wait_for(pilot, lambda: isinstance(app.screen, DialogScreen)
                       and isinstance(app.screen.dialog, CommitDialog), what="the commit dialog")
        await pilot.press("escape")  # Esc in the message cancels
        await wait_for(pilot, lambda: not isinstance(app.screen, DialogScreen), what="the dialog to close")
        assert sh(repo, "log", "--format=%s") == "Library addon\n"

        changes.git_tree.focus()
        await pilot.press("ctrl+k")
        await wait_for(pilot, lambda: isinstance(app.screen, DialogScreen), what="the commit dialog")
        await pilot.press("ctrl+j")  # an empty message is refused
        await pilot.pause(0.3)
        assert isinstance(app.screen, DialogScreen) and "Write a message" in str(app.screen.dialog.what.render())
        await pilot.press(*"Library: pages")
        await pilot.press("ctrl+j")
        await wait_for(pilot, lambda: sh(repo, "log", "-1", "--format=%s") == "Library: pages\n", timeout=15,
                       what="the commit")

        app.run_command(CM_GIT_HISTORY)
        await wait_for(pilot, lambda: any(isinstance(w, GitHistoryWindow) and w.commits for w in app.windows()),
                       timeout=15, what="the history")
        history = next(w for w in app.windows() if isinstance(w, GitHistoryWindow))
        assert [c.subject for c in history.commits if c.oid] == ["Library: pages", "Library addon"]
