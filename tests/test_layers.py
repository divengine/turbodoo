# SPDX-License-Identifier: GPL-3.0-or-later
"""The layer rules of docs/architecture/reuse-study.md, section 7.1, checked on the source's imports."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

from helpers import SRC

UI_LIBRARIES = {"textual", "textual_vision", "rich"}
STDLIB = set(sys.stdlib_module_names)


def imports_of(path: Path) -> set[str]:
    """Every module ``path`` imports, absolute (``from . import x`` resolved against its package)."""
    package = ".".join(("turbodoo", *path.relative_to(SRC).with_suffix("").parts[:-1]))
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), str(path))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.split(".")[: len(package.split(".")) - node.level + 1]
                found.add(".".join([*base, node.module] if node.module else base))
            elif node.module:
                found.add(node.module)
    return found


def files_of(layer: str) -> list[Path]:
    files = sorted((SRC / layer).rglob("*.py"))
    assert files, layer
    return files


def test_core_imports_only_the_standard_library():
    for path in files_of("core"):
        for module in imports_of(path):
            top = module.split(".")[0]
            assert top in STDLIB or module.startswith("turbodoo.core"), f"{path.name} imports {module}"


def test_services_import_no_interface_and_no_ui_library():
    for path in files_of("services"):
        for module in imports_of(path):
            top = module.split(".")[0]
            assert top not in UI_LIBRARIES, f"{path.name} imports {module}"
            assert not module.startswith(("turbodoo.cli", "turbodoo.tui")), f"{path.name} imports {module}"
            # TurboFrame is a service dependency for its processes only: its desktop (turboframe.ui) is a UI
            assert not module.startswith("turboframe.ui"), f"{path.name} imports {module}"
        text = path.read_text(encoding="utf-8")
        assert "from turboframe import ui" not in text and "import turboframe.ui" not in text, path.name


def test_the_cli_imports_the_tui_only_inside_a_function():
    """The CLI's module level stays free of Textual (tests/test_cli.py checks it at run time too)."""
    tree = ast.parse((SRC / "cli" / "main.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for name in names:
                assert name.split(".")[0] not in UI_LIBRARIES and not name.startswith("turbodoo.tui"), name


def test_nothing_outside_the_tui_imports_the_tui():
    for path in sorted(SRC.rglob("*.py")):
        if path.relative_to(SRC).parts[0] in ("tui", "cli"):
            continue
        for module in imports_of(path):
            assert not module.startswith("turbodoo.tui"), f"{path} imports {module}"
            assert module.split(".")[0] not in UI_LIBRARIES, f"{path} imports {module}"
