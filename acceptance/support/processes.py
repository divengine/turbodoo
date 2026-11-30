# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, acceptance/support/processes.py, dd1d00891f1e98bab93c8aa1c8ac1f696000568c;
# changes: turbodoo's name; the children it starts (the language server, the debugger, git).
"""The processes of one test, found by the mark in their environment (see :mod:`.isolation`).

Independent of turbodoo: it does not ask turbodoo what it started. A process turbodoo started (the language
server, the debugger and the program it debugs, git) inherits turbodoo's environment, so it carries the mark too.
"""
from __future__ import annotations

import os
import time

import psutil

from .isolation import MARK


def marked(run_id: str) -> list[psutil.Process]:
    """The processes with the mark, except this one (a Pilot journey runs turbodoo in the test's process)."""
    found = []
    own = os.getpid()
    for proc in psutil.process_iter(["pid"]):
        try:
            if proc.pid != own and proc.environ().get(MARK) == run_id:
                found.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
            continue
    return found


def left_behind(run_id: str, evidence, timeout: float) -> list[psutil.Process]:
    """The marked processes still alive after ``timeout`` seconds; when there are any, what is known
    of each is written to ``evidence/processes.txt`` before anything kills them."""
    left = wait_none_left(run_id, timeout)
    if left:
        (evidence / "processes.txt").write_text(details(left), encoding="utf-8")
    return left


def details(procs: list[psutil.Process]) -> str:
    """Each process as the evidence keeps it: pid, parent, state, start, folder and command line."""
    lines = []
    for proc in procs:
        try:
            with proc.oneshot():
                info = {"pid": proc.pid, "ppid": proc.ppid(), "name": proc.name(), "status": proc.status(),
                        "started": time.strftime("%H:%M:%S", time.localtime(proc.create_time()))}
                try:
                    info["cwd"] = proc.cwd()
                except psutil.Error:
                    info["cwd"] = "?"
                info["cmdline"] = " ".join(proc.cmdline())
        except psutil.Error as e:
            info = {"pid": proc.pid, "gone": type(e).__name__}
        lines.append("  ".join(f"{k}={v}" for k, v in info.items()))
    return "\n".join(lines) + "\n"


def describe(procs: list[psutil.Process]) -> str:
    lines = []
    for proc in procs:
        try:
            lines.append(f"{proc.pid} {' '.join(proc.cmdline())[:200]}")
        except psutil.Error:
            lines.append(f"{proc.pid} (gone)")
    return "\n".join(lines)


def wait_none_left(run_id: str, timeout: float) -> list[psutil.Process]:
    """The marked processes still alive after ``timeout`` seconds (none: an empty list).

    Polls the process table until it is empty or the deadline passes: the condition, not a sleep."""
    deadline = time.monotonic() + timeout
    while True:
        left = [p for p in marked(run_id) if p.is_running() and p.status() != psutil.STATUS_ZOMBIE]
        if not left or time.monotonic() >= deadline:
            return left
        time.sleep(0.05)


def kill(procs: list[psutil.Process]) -> None:
    """Cleanup after a failed check, so one test's leftovers never reach the next."""
    for proc in procs:
        try:
            proc.kill()
        except psutil.Error:
            pass
