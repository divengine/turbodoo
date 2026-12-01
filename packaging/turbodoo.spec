# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, packaging/divide.spec, dd1d00891f1e98bab93c8aa1c8ac1f696000568c;
# changes: turbodoo's packages, its tree-sitter grammars, pygls, and debugpy's sources (its adapter runs from the binary).
# PyInstaller recipe for the standalone ``turbodoo`` binary (one file, no Python needed).
# Build from the repository root: pyinstaller packaging/turbodoo.spec
import os
import sys

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

# The version travels beside the package: turbodoo reads it from there (turbodoo.__version__).
datas, binaries, hiddenimports = [(os.path.join(SPECPATH, "..", "VERSION"), "turbodoo")], [], []
# Textual and the Turbo Vision widgets load their parts lazily, and keep CSS and queries beside the code.
for package in ("turbodoo", "turboframe", "textual", "textual_vision", "pygls", "lsprotocol", "cattrs"):
    d, b, h = collect_all(package)
    datas += d
    binaries += b
    hiddenimports += h
# Rich finds Pygments' lexers and styles by name.
hiddenimports += collect_submodules("pygments")
for grammar in ("tree_sitter_python", "tree_sitter_html", "tree_sitter_css", "tree_sitter_javascript",
                "tree_sitter_markdown", "tree_sitter_sql", "tree_sitter_xml", "tree_sitter_yaml",
                "tree_sitter_toml", "tree_sitter_bash", "tree_sitter_json"):
    try:
        __import__(grammar)
    except ImportError:
        continue
    hiddenimports.append(grammar)
    datas += collect_data_files(grammar)
# debugpy: its adapter runs inside this binary (turbodoo_main.py), and its launcher and pydevd run in the
# debugged program's own Python, from the files the binary unpacks: they travel as sources.
d, b, h = collect_all("debugpy", include_py_files=True)
datas += d
binaries += b
hiddenimports += h

a = Analysis(
    ["turbodoo_main.py"],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="turbodoo",
    console=True,
    upx=False,
    strip=sys.platform.startswith("linux"),  # the Python of the build machines carries its debug symbols
)
