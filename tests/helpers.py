# SPDX-License-Identifier: GPL-3.0-or-later
"""Test helpers: waiting for a state instead of sleeping for a fixed time."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "turbodoo"


async def wait_for(pilot, predicate: Callable[[], bool], *, timeout: float = 10.0, what: str = "") -> None:
    """Let the app run until ``predicate()`` holds; fail after ``timeout`` seconds (a bound, not a pause)."""
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out after {timeout}s waiting for {what or predicate}")
        await pilot.pause(0.02)


def dialog_ready(app) -> bool:
    """A dialog is up and takes keys: its screen is pushed, the dialog is mounted, and the widget with the focus
    is mounted. The screen is pushed first; keys pressed before the rest are lost (#25, a Windows runner)."""
    from turbodoo.tui.dialogs import DialogScreen

    screen = app.screen
    dialog = getattr(screen, "dialog", None)
    focused = screen.focused if isinstance(screen, DialogScreen) else None
    return dialog is not None and dialog.is_mounted and focused is not None and focused.is_mounted


def screen_text(app) -> str:
    """The screen as text: the lines Textual draws."""
    return "\n".join(strip.text for strip in app.screen._compositor.render_strips())
