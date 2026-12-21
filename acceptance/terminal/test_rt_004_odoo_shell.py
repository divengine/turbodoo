# SPDX-License-Identifier: GPL-3.0-or-later
"""RT-004 Run > Odoo shell in a real terminal: the shell gets the keys, Ctrl+] gives them back, leaving asks once
and ends the shell; no process left.

Preconditions: a folder with a fake Odoo checkout (``odoo/odoo/release.py``, and ``odoo/odoo-bin``, which says its
arguments, then echoes each line typed); this Python as the interpreter; no settings (docs/architecture/console.md,
sections 4 to 6).
Actions: ``turbodoo --python PY --odoo FOLDER/odoo FOLDER``; Alt+R, H (Run > Odoo shell); the database
``dev_rt`` and the argument ``--db_host=localhost``; Enter on the confirmation (Open: a local server); type a
line; Alt+X while the shell has the keyboard, then another line; Ctrl+]; Alt+X; E (End) on the question.
Expected: ``odoo-bin shell ... -d dev_rt`` runs in the window and echoes both lines, so Alt+X went to the shell
and turbodoo did not exit; after Ctrl+], Alt+X asks "Odoo shell running"; End exits turbodoo with code 0 and no
process of the test is left: not the shell.
"""
import sys

import turboframe.testing.terminal as tf

from support.terminal import turbodoo_command

FAKE_ODOO = '''import sys
print("ARGS", " ".join(sys.argv[1:]), flush=True)
for line in sys.stdin:
    print("GOT", line.strip(), flush=True)
'''


async def test_the_odoo_shell_keeps_the_keys_until_ctrl_bracket_and_exit_asks(box, evidence, checkpoint,
                                                                              no_process_left, terminal):
    odoo = box.root / "odoo"
    (odoo / "addons").mkdir(parents=True)
    (odoo / "odoo" / "addons").mkdir(parents=True)
    (odoo / "odoo" / "release.py").write_text("version_info = (19, 0, 0, 'final', 0, '')\n", encoding="utf-8")
    (odoo / "odoo-bin").write_text(FAKE_ODOO, encoding="utf-8")
    await tf.start(terminal, turbodoo_command(), box, "--python", sys.executable, "--odoo", str(odoo), str(box.root))
    await terminal.get_by_text("Alt+X Exit").expect()

    await tf.alt(terminal, "r")
    await terminal.get_by_text("Odoo shell...").expect()
    await terminal.press("h")
    await terminal.get_by_text("Database (a local").expect()
    await terminal.type("dev_rt")
    await terminal.press("Tab")
    await terminal.press("Tab")  # the configuration file, then More arguments
    await terminal.type("--db_host=localhost")
    await terminal.press("Enter")
    await terminal.get_by_text("Open an Odoo shell").expect()
    await terminal.press("Enter")  # Open: the database server is this computer
    await terminal.get_by_text("ARGS shell").expect(timeout=20_000)
    await terminal.get_by_text("-d dev_rt").expect()
    await terminal.get_by_text("Ctrl+] back to the desktop").expect()  # the status line

    await terminal.type("hello")
    await terminal.press("Enter")
    await terminal.get_by_text("GOT hello").expect()
    await tf.alt(terminal, "x")  # the shell's key: turbodoo does not exit
    await terminal.press("Enter")
    await terminal.type("still")
    await terminal.press("Enter")
    await terminal.get_by_text("GOT still").expect()
    await checkpoint.terminal(terminal, "shell", "odoo-bin shell runs in the window and has the keyboard")

    await terminal.write("\x1d")  # Ctrl+]: the keyboard back to the desktop
    await tf.alt(terminal, "x")
    await terminal.get_by_text("Odoo shell running").expect()
    await checkpoint.terminal(terminal, "asked", "leaving with a running shell asks once")
    await terminal.press("e")  # End
    await terminal.wait_exit(timeout=15_000)
    assert await tf.exit_code(terminal) == 0
    left = tf.left_behind(box.mark, box.run_id, evidence, timeout=10)  # described in the evidence
    assert left == [], "left behind:\n" + tf.describe(left)
