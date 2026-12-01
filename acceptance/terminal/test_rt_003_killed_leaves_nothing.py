# SPDX-License-Identifier: GPL-3.0-or-later
"""RT-003 A killed turbodoo leaves nothing behind: not the program it debugs, debugpy nor the language server.

Preconditions: Linux (the kernel ends a child whose parent dies, PR_SET_PDEATHSIG); basedpyright and debugpy;
a folder with ``loop.py``, a program that runs until it is stopped; this Python as the interpreter.
Actions: ``turbodoo --python PY FOLDER/loop.py``; Ctrl+F9 (run under the debugger); wait for its output and
for the language server; SIGKILL turbodoo (no Alt+X, no atexit, nothing of its own runs).
Expected: within 15 s no process of the test is left: the debugged program, debugpy's adapter and launcher,
basedpyright and its node all end with it.
"""
import os
import signal
import sys

import pytest

import turboframe.testing.terminal as tf

from support.terminal import turbodoo_command

LOOP = "import time\n\nn = 0\nwhile True:\n    n += 1\n    print('tick', n, flush=True)\n    time.sleep(0.2)\n"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="PR_SET_PDEATHSIG is Linux's")
async def test_a_killed_turbodoo_leaves_nothing(language_server, debugpy, box, evidence, checkpoint,
                                                no_process_left, terminal):
    loop = box.root / "loop.py"
    loop.write_text(LOOP, encoding="utf-8")
    await tf.start(terminal, turbodoo_command(), box, "--python", sys.executable, str(loop))
    await terminal.get_by_text("Alt+X Exit").expect()
    await terminal.press("Ctrl+F9")
    await terminal.get_by_text("tick 3").expect(timeout=30_000)  # debugpy starts first
    marked = tf.marked(box.mark, box.run_id)
    names = " ".join(" ".join(p.cmdline()) for p in marked)
    assert "debugpy" in names and "loop.py" in names, names
    for _ in range(200):  # the language server starts with the first Python file
        if any("langserver" in " ".join(p.cmdline()) for p in tf.marked(box.mark, box.run_id)):
            break
        await terminal.get_by_text("tick").expect()
    await checkpoint.terminal(terminal, "running", "loop.py under the debugger, the language server started")
    turbodoo = [p for p in tf.marked(box.mark, box.run_id) if p.name().startswith("turbodoo")
                or (p.cmdline()[1:2] and p.cmdline()[1].endswith("turbodoo"))]
    assert turbodoo, names
    os.kill(turbodoo[0].pid, signal.SIGKILL)
    left = tf.left_behind(box.mark, box.run_id, evidence, timeout=15)  # described in the evidence
    assert left == [], "left behind:\n" + tf.describe(left)
