# SPDX-License-Identifier: GPL-3.0-or-later
"""What the standalone binary undoes and carries: the user's LD_LIBRARY_PATH for the programs it starts
(turbodoo.frozen), the license texts of everything inside (packaging/licenses.py) and ``turbodoo about
--licenses``."""

from __future__ import annotations

import importlib.util
import io
from pathlib import Path

from helpers import ROOT


def test_the_binary_gives_the_programs_it_starts_the_user_s_library_path_back():
    from turbodoo.frozen import restore_environment

    env = {"LD_LIBRARY_PATH": "/tmp/_MEI123:/opt/lib", "LD_LIBRARY_PATH_ORIG": "/opt/lib", "PATH": "/usr/bin"}
    restore_environment(env, frozen=True)
    assert env == {"LD_LIBRARY_PATH": "/opt/lib", "PATH": "/usr/bin"}
    env = {"LD_LIBRARY_PATH": "/tmp/_MEI123", "PATH": "/usr/bin"}  # the user had none
    restore_environment(env, frozen=True)
    assert env == {"PATH": "/usr/bin"}
    env = {"LD_LIBRARY_PATH": "/opt/lib"}
    restore_environment(env, frozen=False)  # installed as a package: nothing to undo
    assert env == {"LD_LIBRARY_PATH": "/opt/lib"}


def _licenses_module():
    spec = importlib.util.spec_from_file_location("turbodoo_packaging_licenses", ROOT / "packaging" / "licenses.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_license_expression_is_covered_when_the_texts_shipped_satisfy_it():
    licenses = _licenses_module()
    known = {p.stem for p in (ROOT / "packaging" / "license-texts").glob("*.txt")}
    for expression in ("MIT", "MIT OR Apache-2.0", "Zlib OR Apache-2.0 OR MIT", "Unlicense OR MIT",
                       "(MIT OR Apache-2.0) AND Unicode-3.0", "Apache-2.0 WITH LLVM-exception"):
        assert licenses.covered(expression, known), expression  # pyavt's and pywinpty's parts (docs/third-party.md)
    for expression in ("GPL-2.0-only", "MIT AND LGPL-3.0-only", "Apache-2.0 WITH Unknown-exception", ""):
        assert not licenses.covered(expression, known), expression


def test_turbodoo_s_own_requirements_include_the_console(monkeypatch):
    licenses = _licenses_module()
    names = {licenses.canonical(d.metadata["Name"]) for d in licenses.needed()}
    assert {"turbodoo", "turboframe", "textual", "aiohttp", "pyavt"} <= names


def test_about_licenses_lists_or_copies_the_binary_s_texts(tmp_path: Path, monkeypatch):
    from turbodoo import frozen
    from turbodoo.cli.main import main

    out, err = io.StringIO(), io.StringIO()
    assert main(["about", "--licenses"], out=out, err=err) == 0
    assert "installed as a Python package" in out.getvalue()  # no texts beside the package: pip's own files

    folder = tmp_path / "licenses"
    (folder / "texts").mkdir(parents=True)
    (folder / "README.txt").write_text("pyavt 0.1.2: Apache-2.0; 24 parts in components.txt\n")
    (folder / "texts" / "MIT.txt").write_text("MIT License\n")
    monkeypatch.setattr(frozen, "licenses_folder", lambda: folder)
    out = io.StringIO()
    assert main(["about", "--licenses"], out=out, err=err) == 0
    assert "pyavt 0.1.2" in out.getvalue()
    dest = tmp_path / "copy"
    assert main(["about", "--licenses", str(dest)], out=io.StringIO(), err=err) == 0
    assert (dest / "texts" / "MIT.txt").read_text() == "MIT License\n"
    err = io.StringIO()
    assert main(["about", "--licenses", str(dest)], out=io.StringIO(), err=err) == 1  # never over something
    assert "not an empty folder" in err.getvalue()
