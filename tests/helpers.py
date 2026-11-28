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
