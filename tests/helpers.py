# SPDX-License-Identifier: GPL-3.0-or-later
"""Test helpers: waiting for a state instead of sleeping for a fixed time (TurboFrame's ``wait_for`` and
``dialog_ready``), and where Turbodoo's sources are."""

from __future__ import annotations

from pathlib import Path

from turboframe.testing import dialog_ready, wait_for
from turboframe.testing.terminal import screen as screen_text  # the screen as text: the lines Textual draws

__all__ = ["ROOT", "SRC", "dialog_ready", "screen_text", "wait_for"]

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "turbodoo"
