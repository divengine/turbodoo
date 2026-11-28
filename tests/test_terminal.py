# SPDX-License-Identifier: GPL-3.0-or-later
"""The TUI in a real pseudo-terminal: it starts, draws, and Alt+X (ESC x, as a terminal sends it) exits.

Pilot never goes through the terminal's escape sequences; this test does
(docs/architecture/reuse-study.md, 4.1). It needs a POSIX pseudo-terminal, so
it is skipped on Windows, where the pilot tests and the key-parser tests run.
"""

from __future__ import annotations

import os
import select
import subprocess
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX pseudo-terminal")

DEADLINE = 30.0


def read_until(fd: int, needle: bytes, seen: bytearray, timeout: float) -> bool:
    end = time.monotonic() + timeout
    while needle not in seen:
        left = end - time.monotonic()
        if left <= 0:
            return False
        ready, _, _ = select.select([fd], [], [], min(left, 0.2))
        if ready:
            try:
                chunk = os.read(fd, 65536)
            except OSError:  # the child closed the terminal
                return needle in seen
            if not chunk:
                return needle in seen
            seen.extend(chunk)
    return True


def test_starts_in_a_terminal_and_alt_x_exits():
    import pty

    leader, follower = pty.openpty()
    env = {**os.environ, "TERM": "xterm-256color", "COLUMNS": "100", "LINES": "30"}
    process = subprocess.Popen([sys.executable, "-m", "turbodoo"], stdin=follower, stdout=follower,
                               stderr=follower, env=env, close_fds=True)
    os.close(follower)
    seen = bytearray()
    try:
        assert read_until(leader, b"Welcome", seen, DEADLINE), seen[-2000:]
        os.write(leader, b"\x1bx")  # Alt+X, as the terminal sends it
        end = time.monotonic() + DEADLINE
        while process.poll() is None and time.monotonic() < end:
            read_until(leader, b"\x00never\x00", seen, 0.2)  # keep draining, or the child blocks writing
        assert process.returncode == 0, seen[-2000:]
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
        os.close(leader)


def test_opens_a_folder_of_addons_given_on_the_command_line(tmp_path):
    import pty

    module = tmp_path / "addons" / "my_module"
    module.mkdir(parents=True)
    (module / "__manifest__.py").write_text("{'name': 'My module'}\n")
    leader, follower = pty.openpty()
    env = {**os.environ, "TERM": "xterm-256color", "COLUMNS": "120", "LINES": "30"}
    process = subprocess.Popen([sys.executable, "-m", "turbodoo", str(tmp_path / "addons")], stdin=follower,
                               stdout=follower, stderr=follower, env=env, close_fds=True)
    os.close(follower)
    seen = bytearray()
    try:
        assert read_until(leader, b"my_module", seen, DEADLINE), seen[-2000:]
        assert b"Outline" in seen  # the Explorer is titled with the folder: addons
        os.write(leader, b"\x1bx")
        end = time.monotonic() + DEADLINE
        while process.poll() is None and time.monotonic() < end:
            read_until(leader, b"\x00never\x00", seen, 0.2)
        assert process.returncode == 0, seen[-2000:]
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
        os.close(leader)
