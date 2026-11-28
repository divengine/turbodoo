# SPDX-License-Identifier: GPL-3.0-or-later
"""The licence and provenance policy of docs/architecture/reuse-study.md, section 6.2."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from helpers import ROOT

SPDX = "SPDX-License-Identifier: GPL-3.0-or-later"
DIVIDE_SHA = re.compile(r"Adapted from divengine/divide, (\S+?) .*?([0-9a-f]{40});", re.S)


def first_party_sources() -> list[Path]:
    """Every source file that can carry a comment header: Python, TOML, the CI workflows."""
    files = [*ROOT.joinpath("src").rglob("*.py"), *ROOT.joinpath("tests").rglob("*.py"),
             ROOT / "pyproject.toml", *ROOT.joinpath(".github", "workflows").glob("*.yml")]
    return sorted(p for p in files if "__pycache__" not in p.parts)


def head(path: Path, lines: int = 5) -> str:
    return "\n".join(path.read_text(encoding="utf-8").splitlines()[:lines])


def test_every_source_file_declares_gpl_3_or_later():
    missing = [str(p.relative_to(ROOT)) for p in first_party_sources() if SPDX not in head(p)]
    assert not missing, missing


def test_project_metadata_declares_gpl_3_or_later():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["license"] == "GPL-3.0-or-later"
    assert project["license-files"] == ["LICENSE"]
    assert "GNU GENERAL PUBLIC LICENSE" in (ROOT / "LICENSE").read_text(encoding="utf-8")


def test_the_readme_states_the_licence():
    assert "GPL-3.0-or-later" in (ROOT / "README.md").read_text(encoding="utf-8")


def test_ported_files_name_their_origin_and_are_listed():
    listed = (ROOT / "docs" / "third-party.md").read_text(encoding="utf-8")
    ported = []
    for path in first_party_sources():
        text = head(path, 12)
        if "divengine/divide" not in text:
            continue
        match = DIVIDE_SHA.search(text)
        assert match, f"{path}: provenance must be 'Adapted from divengine/divide, <path> ..., <full SHA>; changes: ...'"
        assert "changes:" in text, path
        assert "Copyright the Divide authors" not in text, path
        relative = path.relative_to(ROOT).as_posix()
        assert relative in listed, f"{relative} is missing from docs/third-party.md"
        assert match.group(2) in listed, f"{relative}: its commit is missing from docs/third-party.md"
        ported.append(relative)
    assert ported, "the ported files of #3 (tui/compat.py, tui/dialogs.py...) should be found"
