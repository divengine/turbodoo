# SPDX-License-Identifier: GPL-3.0-or-later
"""RT-002 Exiting turbodoo stops what it started: no hang, no process left.

Preconditions: basedpyright and debugpy (the ``[python]`` extra); a folder with ``loop.py``, a program
that runs until it is stopped; this Python as the interpreter; no settings.
Actions: ``turbodoo --python PY FOLDER/loop.py``; Ctrl+F9 (Run, under the debugger); wait for its
output; Alt+X while it still runs (and while the language server runs).
Expected: the program runs under debugpy (real child processes, carrying the test's mark) and the
language server starts; turbodoo exits with code 0 within 15 s of Alt+X; no process of the test is
left: not the program, not debugpy, not the language server.
"""
import sys

import turboframe.testing.terminal as tf

from support.terminal import turbodoo_command

LOOP = "import time\n\nn = 0\nwhile True:\n    n += 1\n    print('tick', n, flush=True)\n    time.sleep(0.2)\n"


async def test_exit_stops_the_program_debugpy_and_the_language_server(language_server, debugpy, box, evidence,
                                                                     checkpoint, no_process_left, terminal):
    loop = box.root / "loop.py"
    loop.write_text(LOOP, encoding="utf-8")
    await tf.start(terminal, turbodoo_command(), box, "--python", sys.executable, str(loop))
    await terminal.get_by_text("Alt+X Exit").expect()
    await terminal.get_by_text("while True").expect()
    await terminal.press("Ctrl+F9")
    await terminal.get_by_text("tick 3").expect(timeout=30_000)  # the program runs (debugpy starts first)
    names = " ".join(" ".join(p.cmdline()) for p in tf.marked(box.mark, box.run_id))
    assert "debugpy" in names and "loop.py" in names, names
    await checkpoint.terminal(terminal, "running", "loop.py runs under the debugger; its output shows")

    await tf.alt(terminal, "x")
    await terminal.wait_exit(timeout=15_000)
    assert await tf.exit_code(terminal) == 0
    left = tf.left_behind(box.mark, box.run_id, evidence, timeout=10)  # described in the evidence
    assert left == [], "left behind:\n" + tf.describe(left)
