# SPDX-License-Identifier: GPL-3.0-or-later
"""The Git menu: what changed, the history, and git run for them. TurboFrame's (``turboframe.ui.git``), with
Turbodoo's narrower menu.

``GitMixin`` is part of the app. A folder inside a git repository gets:

- **Git > Changes**: the files that changed, in their areas (conflicts, staged, changes, untracked), the diff
  of the focused one beside them. Space stages or unstages it (on an area: all of it), Enter opens it, Ctrl+K
  commits;
- **Git > History**: the commits with the graph of their branches; under the list, the focused commit; Enter
  shows its diff. **File history**: only the commits of the file being edited;
- **Commit**: a message and what goes in; git's output in the "Git" window (a ``LogWindow``) along the bottom;
  **Diff of the file**: the file being edited against the last commit.

The Explorer marks changed files and the folders that hold them, and says on its bottom border the branch and
how many files changed; editors mark changed lines in their gutter.

``GIT_FEATURES = frozenset()``: nothing here discards changes, amends or rewrites commits, switches, merges or
deletes branches, stashes, blames or talks to a remote (TurboFrame offers them; Turbodoo does not until they
have their own reviewed confirmation flows). Their commands, local menu items and keys are not offered.

The diff viewer (``turboframe.ui.diffview``) keeps its side-by-side choice in Turbodoo's preferences and paints
the code in the editor's colours.
"""

from __future__ import annotations

from pathlib import Path

from turboframe.ui import git as _tf
from turboframe.ui.diffview import DiffView, highlight_spans
from turboframe.ui.git import *  # noqa: F401,F403
from turboframe.ui.git import GitLogWindow, GitWindow

from turbodoo.services import preferences
from turbodoo.tui.editor import CodeEditor


def editor_colours(path: str, text: str) -> list[list[tuple[int, int, str]]]:
    """The colours Turbodoo's editor gives ``text`` as a file at ``path`` (per line, (start, end, token kind)):
    the diff viewer paints the code with them; none for a file the editor has no language for."""
    editor = CodeEditor(text, path=Path(path), read_only=True)
    return highlight_spans(editor, text) if editor.language else []


# TurboFrame's diff viewer (Git's windows, the RAD previews): the side-by-side choice is kept in the user's
# preferences, the code painted in the editor's colours
DiffView.store = preferences
DiffView.syntax = editor_colours

_GitWindow = GitWindow  # the name the rest of Turbodoo uses


class GitMixin(_tf.GitMixin):
    """The Git menu, its windows, the Explorer's marks and the editors' gutter marks (mixed into the app):
    TurboFrame's, reading, staging and committing only."""

    GIT_FEATURES = frozenset()  # no destructive or remote operation: Changes, Commit, History and the diffs

    def place_git_window(self, window) -> None:
        self.insert_in_editor_area(window)  # type: ignore[attr-defined]

    def place_git_log(self, window: GitLogWindow) -> None:
        self.open_results_window(window)  # type: ignore[attr-defined]  # along the bottom, as Find in files
