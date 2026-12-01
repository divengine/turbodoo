# SPDX-License-Identifier: GPL-3.0-or-later
"""RT-001 turbodoo starts in a real terminal, takes keys, saves and exits cleanly.

Preconditions: a folder with ``hello.py`` holding ``x = 1``; no settings; the installed ``turbodoo``.
Actions: ``turbodoo FOLDER/hello.py`` in a 120x34 terminal; type ``# note`` and Enter; F2; Alt+X.
Expected: the menu bar, the window title and the status line are drawn; the typed text shows; after F2
the file on disk starts with ``# note``; turbodoo exits with code 0; no process of the test is left.
"""
import turboframe.testing.terminal as tf

from support.terminal import turbodoo_command


async def test_start_edit_save_exit(box, evidence, checkpoint, no_process_left, terminal):
    hello = box.root / "hello.py"
    hello.write_text("x = 1\n", encoding="utf-8")
    await tf.start(terminal, turbodoo_command(), box, str(hello))
    await terminal.get_by_text("hello.py").expect()
    await terminal.get_by_text("Alt+X Exit").expect()      # the status line: the whole screen is drawn
    await checkpoint.terminal(terminal, "started", "turbodoo started in a real terminal with hello.py")

    await terminal.type("# note")
    await terminal.press("Enter")
    await terminal.get_by_text("# note").expect()
    await terminal.press("F2")
    await terminal.get_by_text("Saved hello.py").expect()  # turbodoo says so...
    assert hello.read_text(encoding="utf-8") == "# note\nx = 1\n"  # ...and the disk agrees
    await checkpoint.terminal(terminal, "saved", "F2 saved the new line, and turbodoo said so")

    await tf.alt(terminal, "x")
    await terminal.wait_exit(timeout=15_000)
    assert await tf.exit_code(terminal) == 0
    # Checked while the terminal is still open: closing it would end what is still attached to it.
    left = tf.left_behind(box.mark, box.run_id, evidence, timeout=10)  # described in the evidence
    assert left == [], "left behind:\n" + tf.describe(left)
