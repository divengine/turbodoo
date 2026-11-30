# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/run/children.py, ecad7e0b70df57a09eba89454430cb8191ffa5a5;
# changes: Turbodoo's names in the texts.
"""The processes Turbodoo starts die with it.

git today; language servers and debuggers later: none of them may outlive
Turbodoo, whichever way it ends (Alt+X, an error, Ctrl+C, a test that leaves, a kill). Two guards:

- every process is started with ``options()``: on Linux the kernel sends it
  SIGTERM when Turbodoo dies (``PR_SET_PDEATHSIG``), even if Turbodoo is killed;
- every process is ``track()``-ed, and ``kill_all()`` (when the app closes,
  and at exit) kills the ones still running.
"""

from __future__ import annotations

import atexit
import signal
import sys

_PR_SET_PDEATHSIG = 1
_running: list = []  # asyncio.subprocess.Process (or anything with .returncode and .kill())


def _die_with_parent() -> None:  # runs in the child, before exec
    import ctypes

    ctypes.CDLL(None, use_errno=True).prctl(_PR_SET_PDEATHSIG, signal.SIGTERM)


def options(*, group: bool = False) -> dict:
    """Keyword arguments for ``asyncio.create_subprocess_exec``. ``group``: on POSIX the process leads a session
    (and process group) of its own, so ``kill_group`` also ends what it started (basedpyright's wrapper starts
    node: killing the wrapper alone left node running)."""
    found = {"preexec_fn": _die_with_parent} if sys.platform.startswith("linux") else {}
    if group and sys.platform != "win32":
        found["start_new_session"] = True
    return found


def track(process):
    """Remember ``process`` to kill it when Turbodoo ends; returns it."""
    _running[:] = [p for p in _running if p.returncode is None]
    if process is not None:
        _running.append(process)
    return process


def kill(process) -> None:
    """Kill ``process`` if it still runs (one that just ended is not an error)."""
    try:
        process.kill()
    except (ProcessLookupError, OSError):
        pass


def kill_group(process) -> None:
    """Kill what is left of the process group ``process`` leads (started with ``options(group=True)``), the
    leader too if it still runs. Call it as the leader ends: its id is not reused while the group has members."""
    if sys.platform == "win32":
        kill(process)
        return
    import os

    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def running() -> list:
    return [p for p in _running if p.returncode is None]


def kill_all() -> None:
    """Kill every process Turbodoo started that still runs."""
    for process in running():
        kill(process)
    _running.clear()


atexit.register(kill_all)
