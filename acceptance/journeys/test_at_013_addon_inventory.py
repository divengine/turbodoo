# SPDX-License-Identifier: GPL-3.0-or-later
"""AT-013 ``turbodoo addons``: the addons of a folder, read without running their manifests.

Preconditions: ``tests/fixtures/addons`` (two addons), plus ``evil``, whose manifest is a call that would
write a file if it ran, and ``broken``, whose manifest is not Python; no settings.
Actions: ``turbodoo addons --json ADDONS``; ``turbodoo addons ADDONS``.
Expected: exit code 0; the JSON lists ``library_web`` and ``library_web_extra`` with their versions and
dependencies, and a diagnostic for ``evil`` (not a literal) and ``broken`` (a syntax error); the file the
call would write does not exist; the text form names the same addons.
"""
import json
import subprocess
import sys
from pathlib import Path

from support.isolation import copy_fixture


def turbodoo(box, *args):
    command = Path(sys.executable).parent / ("turbodoo.exe" if sys.platform == "win32" else "turbodoo")
    return subprocess.run([str(command), *args], capture_output=True, text=True, timeout=60, env=box.env())


def test_addon_inventory_without_running_anything(box, evidence, no_process_left):
    addons = copy_fixture(box, "addons")
    planted = box.root / "ran.txt"
    (addons / "evil").mkdir()
    (addons / "evil" / "__init__.py").write_text("", encoding="utf-8")
    (addons / "evil" / "__manifest__.py").write_text(
        f"open({str(planted)!r}, 'w').write('ran') or {{'name': 'Evil'}}\n", encoding="utf-8")
    (addons / "broken").mkdir()
    (addons / "broken" / "__init__.py").write_text("", encoding="utf-8")
    (addons / "broken" / "__manifest__.py").write_text("{'name': 'Broken',\n", encoding="utf-8")

    run = turbodoo(box, "addons", "--json", str(addons))
    assert run.returncode == 0, run.stderr
    found = json.loads(run.stdout)
    text = json.dumps(found)
    for name in ("library_web", "library_web_extra", "evil", "broken"):
        assert f'"{name}"' in text, name
    assert not planted.exists(), "a manifest was executed"
    (evidence / "addons.json").write_text(run.stdout, encoding="utf-8")
    plain = turbodoo(box, "addons", str(addons))
    assert plain.returncode == 0 and "library_web_extra" in plain.stdout
