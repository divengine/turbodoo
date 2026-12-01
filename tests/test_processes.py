# SPDX-License-Identifier: GPL-3.0-or-later
"""The processes Turbodoo starts, through TurboFrame's ``turboframe.process``: when Turbodoo closes nothing new
starts and nothing it started is left; opened again on the same loop, it starts processes again; a cancelled
or timed-out git ends with all it started."""

from __future__ import annotations

import asyncio
import shutil
import sys
from pathlib import Path

import pytest
from turboframe import process

from helpers import wait_for
from turbodoo.services import git
from turbodoo.tui.app import TurbodooApp

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


@needs_git
async def test_closing_starts_nothing_and_opening_again_starts_git(tmp_path: Path):
    first = TurbodooApp(tmp_path)
    async with first.run_test(size=(100, 30)) as pilot:
        await wait_for(pilot, lambda: first.explorer() is not None, what="the Explorer")
    # closed: a start on this loop (a timer that fired as Turbodoo closed) is refused, nothing is left
    with pytest.raises(asyncio.CancelledError):
        await git.run(["--version"], tmp_path)
    assert process.running() == []
    second = TurbodooApp(tmp_path)  # another Turbodoo on the same loop (a journey that opens a folder again)
    async with second.run_test(size=(100, 30)) as pilot:
        await wait_for(pilot, lambda: second.explorer() is not None, what="the Explorer")
        result = await git.run(["--version"], tmp_path)
        assert result.ok and result.output.startswith("git version")


def _alive(pid: int) -> bool:
    import os

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # a zombie (not reaped yet) has ended
        return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
    except OSError:
        return True


@needs_git
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
@pytest.mark.parametrize("how", ["timeout", "cancel"])
async def test_a_timed_out_or_cancelled_git_ends_with_what_it_started(tmp_path: Path, how: str):
    """A git alias that starts ``sleep`` (as a credential helper or ssh would be started) and waits: the timeout,
    or cancelling the task, ends git and the sleep with it (git leads a group of its own)."""
    pid_file = tmp_path / "pid"
    alias = f"alias.wait=!sleep 60 & echo $! > '{pid_file}'; wait"
    run = git.run(["-c", alias, "wait"], tmp_path, timeout=30 if how == "cancel" else 1.0)
    task = asyncio.create_task(run)
    for _ in range(200):
        if pid_file.is_file() and pid_file.read_text().strip():
            break
        await asyncio.sleep(0.05)
    sleeper = int(pid_file.read_text())
    assert _alive(sleeper)
    if how == "cancel":
        task.cancel()
    with pytest.raises(asyncio.CancelledError if how == "cancel" else TimeoutError):
        await task
    for _ in range(100):
        if not _alive(sleeper):
            break
        await asyncio.sleep(0.05)
    assert not _alive(sleeper), "git's child outlived it"
    assert process.running() == []
