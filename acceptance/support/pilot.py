# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, acceptance/support/pilot.py, dd1d00891f1e98bab93c8aa1c8ac1f696000568c;
# changes: turbodoo's name.
"""Driving turbodoo in the test's own process with Textual's Pilot, as a user would.

A journey only presses keys and reads what is on the screen or on disk. It never calls turbodoo's
methods to get somewhere (no ``app.run_command``, no settings written behind turbodoo's back).

- :func:`screen` is the screen as text: the lines Textual draws, nothing of turbodoo's state.
- :func:`until` waits for a condition, polling between Pilot pauses, with a deadline. It never
  waits a fixed time. Its failure says what it waited for, and the evidence keeps the screen.
"""
from __future__ import annotations

import time
from collections.abc import Callable

import pytest
from turboframe.testing.terminal import screen  # the screen as text: the lines Textual draws

__all__ = ["screen", "until", "until_on_screen"]


async def until(pilot, condition: Callable[[], object], what: str, timeout: float = 20.0):
    deadline = time.monotonic() + timeout
    while True:
        value = condition()
        if value:
            return value
        if time.monotonic() >= deadline:
            pytest.fail(f"waited {timeout:.0f} s for {what}\n--- screen ---\n{screen(pilot.app)}")
        await pilot.pause()


async def until_on_screen(pilot, text: str, timeout: float = 20.0) -> None:
    await until(pilot, lambda: text in screen(pilot.app), f"{text!r} on the screen", timeout)
