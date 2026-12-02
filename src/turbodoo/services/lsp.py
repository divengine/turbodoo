# SPDX-License-Identifier: GPL-3.0-or-later
"""A Python language server for the open folder: basedpyright (or pyright), on pygls's client.

``PythonSetup`` is what the developer configures: the interpreter (or its
virtual environment), the Odoo Community checkout, the Enterprise addons and
any number of custom addon folders. They become the server's settings: the
interpreter's ``site-packages`` and the source roots are where it resolves
imports, so ``from odoo import models`` leads into the configured Odoo
source. No database, no Odoo server and no connection are needed.

``LspSession`` is TurboFrame's (``turboframe.lsp.session``): it starts the
server, keeps it informed of the documents open in the editor and asks it for
completions, hovers, signatures, definitions and references; the server never
prompts, ends with Turbodoo (its children too) and has a temporary directory
of its own under Turbodoo's cache. Turbodoo names the session, answers the
server's settings from the ``PythonSetup``, prepares the Odoo source tree in
its temporary directory, finds basedpyright (or pyright) and leaves out the
diagnostics that are Odoo idioms a static analyser misreads.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from lsprotocol import types
from turboframe.lsp import session as _session
from turboframe.lsp.session import (  # noqa: F401 (the rest of Turbodoo, its tests)
    Location,
    ServerDiagnostic,
    ServerSpec,
    section_of,
    server_temp_dir,
    uri_of,
)

from turbodoo import __version__

INSTALL = ("basedpyright, the Python language server, is not installed.\n"
           "With Turbodoo:  pip install \"turbodoo[python]\"\n"
           "   or:  uv tool install \"turbodoo[python]\"\n"
           "In the project's environment:  pip install basedpyright\n"
           "Any basedpyright-langserver or pyright-langserver on the PATH works too.")


SERVERS: tuple[ServerSpec, ...] = (
    ServerSpec("basedpyright", ("basedpyright-langserver", "--stdio"), "python", section="basedpyright",
               url="https://docs.basedpyright.com"),
    ServerSpec("pyright", ("pyright-langserver", "--stdio"), "python", section="pyright",
               url="https://microsoft.github.io/pyright"),
)


def _bin_dir(prefix: Path) -> Path:
    return prefix / ("Scripts" if sys.platform == "win32" else "bin")


def _executable(folder: Path, name: str) -> Path | None:
    for candidate in (folder / name, folder / f"{name}.exe", folder / f"{name}.cmd"):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def find_server(interpreter: Path | None = None) -> tuple[ServerSpec, list[str]] | None:
    """The first server found, and its command line: in the interpreter's environment, then in Turbodoo's
    own environment (``turbodoo[python]``), then on the PATH."""
    folders = []
    if interpreter is not None:
        folders.append(interpreter.parent)
    folders.append(_bin_dir(Path(sys.prefix)))
    folders.append(Path(sys.executable).parent)
    for server in SERVERS:
        for folder in folders:
            found = _executable(folder, server.command[0])
            if found is not None:
                return server, [str(found), *server.command[1:]]
        found = shutil.which(server.command[0])
        if found:
            return server, [found, *server.command[1:]]
    return None


# ------------------------------------------------------------------ the developer's setup
def interpreter_of(path: Path | None) -> Path | None:
    """A Python interpreter from what was given: the interpreter itself or the folder of its virtual
    environment (``.venv``)."""
    if path is None:
        return None
    path = path.expanduser()
    if path.is_dir():
        found = _executable(_bin_dir(path), "python") or _executable(_bin_dir(path), "python3")
        return found
    return path if path.is_file() else None


def guess_interpreter(folder: Path | None) -> Path | None:
    """A virtual environment the open folder (or one above it) carries, or the active one."""
    if folder is not None:
        for base in (folder, *folder.parents):
            for name in (".venv", "venv"):
                found = interpreter_of(base / name) if (base / name / "pyvenv.cfg").is_file() else None
                if found is not None:
                    return found
    active = os.environ.get("VIRTUAL_ENV")
    return interpreter_of(Path(active)) if active else None


# The one rule turned off: a model's fields and methods come from every class that _inherit's it, assembled
# when the registry loads, and a recordset's type is the bare BaseModel, so reportAttributeAccessIssue flags
# nearly every field access in Odoo code (about 250 times in sale/models/sale_order.py alone). Every other
# rule stays on; the few Odoo idioms they misjudge are dropped one by one (odoo_idiom).
ORM_RULES = ("reportAttributeAccessIssue",)

_ARGUMENT = re.compile(r'Argument of type "([^"]*)"')


def odoo_idiom(code: str | None, message: str, line: str) -> str | None:
    """Why a diagnostic is a known misreading of Odoo, or None (it is shown). Measured on 530 model files
    of Odoo 19 Community, Enterprise and custom addons with only ORM_RULES off: 2106 diagnostics, of which
    these idioms were about 1500, in nearly every file.

    - Odoo 19 declares ``Selection(selection=SENTINEL)`` without a type, and the server takes the default's
      type, ``Sentinel``, as the parameter's: every ``fields.Selection([...])`` is flagged (589).
    - ``_inherit = "res.partner"``: Odoo declares ``_inherit`` as a list and accepts a string (282).
    - ``records.mapped("field")`` is a list or a recordset depending on the field, which only the registry
      knows (``list[Any] | BaseModel``): ``sum(lines.mapped("price"))`` is flagged (about 100, and the
      overloads of ``sum`` or ``join`` that fail on it with them).
    - A field's value is ``False`` when it is empty (``str | Literal[False]``, a record's ``Id``): passing it
      on is flagged wherever a plain ``str`` or ``int`` is expected (about 180).
    """
    if code == "reportArgumentType":
        if re.search(r'parameter "\w+" of type "Sentinel"', message):
            return "Odoo's untyped SENTINEL defaults"
        argument = _ARGUMENT.search(message)
        kind = argument.group(1) if argument else ""
        if kind.startswith("list[Any] | BaseModel"):
            return "mapped() is a list or a recordset"
        if "|" in kind and "Literal[False]" in kind:
            return "an empty field's value is False"
    if code == "reportAssignmentType" and re.match(r"\s*_inherit\s*[:=]", line):
        return "_inherit is a string or a list"
    return None


@dataclass(frozen=True)
class PythonSetup:
    """Where the Python code the editor shows comes from. Empty fields are simply not used."""

    interpreter: Path | None = None  # a python executable or the folder of a virtual environment
    community: Path | None = None  # the Odoo checkout: the folder holding odoo/ and addons/
    enterprise: Path | None = None  # the Enterprise addons folder
    addons: tuple[Path, ...] = field(default_factory=tuple)  # custom addon folders

    @property
    def python(self) -> Path | None:
        return interpreter_of(self.interpreter)

    def addon_roots(self) -> list[Path]:
        """The folders that hold addons, in the order Odoo's ``addons_path`` would look (the first one wins):
        the custom ones, Enterprise, then Community's ``addons`` and ``odoo/addons``."""
        roots = [*self.addons]
        if self.enterprise is not None:
            roots.append(self.enterprise)
        if self.community is not None:
            roots += [self.community / "addons", self.community / "odoo" / "addons"]
        return [r.expanduser() for r in roots if r.expanduser().is_dir()]

    def search_paths(self, odoo_tree: Path | None = None) -> list[str]:
        """The roots the server resolves imports in, before the interpreter's own: the ``odoo`` tree made by
        ``odoo_tree`` (``odoo`` and every ``odoo.addons.<name>``), else the Odoo checkout and the addon
        folders as they are."""
        roots = [odoo_tree] if odoo_tree is not None else [*([self.community] if self.community else []),
                                                            *self.addon_roots()]
        seen: list[str] = []
        for root in roots:
            text = str(root.expanduser())
            if text not in seen:
                seen.append(text)
        return seen

    def problems(self) -> list[str]:
        """What is wrong with the setup, for the user (empty: nothing)."""
        found = []
        if self.interpreter is not None and self.python is None:
            found.append(f"{self.interpreter}: no Python interpreter there")
        if self.community is not None and not (self.community / "odoo" / "release.py").is_file():
            found.append(f"{self.community}: no odoo/release.py (the Odoo Community checkout holds odoo/ "
                         "and addons/)")
        if self.enterprise is not None and not self.enterprise.is_dir():
            found.append(f"{self.enterprise}: not a folder")
        for folder in self.addons:
            if not folder.is_dir():
                found.append(f"{folder}: not a folder")
        return found

    def settings(self, server: ServerSpec, odoo_tree: Path | None = None) -> dict:
        """The answer to the server's workspace/configuration, by section."""
        analysis = {
            "extraPaths": self.search_paths(odoo_tree),
            "autoSearchPaths": True,
            "useLibraryCodeForTypes": True,
            "diagnosticMode": "openFilesOnly",  # only what the editor shows: Odoo has thousands of files
            "typeCheckingMode": "basic",
            "diagnosticSeverityOverrides": dict.fromkeys(ORM_RULES, "none"),
            "autoImportCompletions": True,
        }
        python = {"analysis": analysis}
        if self.python is not None:
            python["pythonPath"] = str(self.python)
        return {"python": python, server.section: {"analysis": analysis, "disableOrganizeImports": True}}


def odoo_tree(setup: PythonSetup, into: Path) -> Path | None:
    """An ``odoo`` package as Odoo assembles it when it runs, made of links: Community's ``odoo/`` with
    ``odoo/addons/<name>`` for every addon of every configured folder (the first one of a name wins).
    Odoo builds ``odoo.addons`` from its ``addons_path`` at run time; a static analyser cannot, so
    ``from odoo.addons.mail.models.mail_thread import MailThread`` resolves only through this tree. It lives
    in the server's own temp directory and goes with it. None when there is no Community checkout, or the
    system makes no links (Windows without the privilege): the folders are then searched as they are."""
    if setup.community is None or not (setup.community / "odoo").is_dir():
        return None
    root = into / "odoo-path"
    package = root / "odoo"
    try:
        (package / "addons").mkdir(parents=True)
        for entry in sorted((setup.community / "odoo").iterdir()):
            if entry.name not in ("addons", "__pycache__"):
                (package / entry.name).symlink_to(entry, target_is_directory=entry.is_dir())
        for folder in setup.addon_roots():
            for addon in sorted(folder.iterdir()):
                link = package / "addons" / addon.name
                if (addon / "__manifest__.py").is_file() and not link.exists():
                    link.symlink_to(addon, target_is_directory=True)
    except OSError:
        shutil.rmtree(root, ignore_errors=True)
        return None
    return root


class LspSession(_session.LspSession):
    """A running language server (``start``), its documents and its answers: TurboFrame's session, named
    Turbodoo, whose settings come from the developer's ``PythonSetup`` and whose temporary directory holds the
    Odoo source tree the server resolves imports in."""

    CLIENT_NAME = "turbodoo"
    CLIENT_VERSION = __version__
    APP_NAME = "turbodoo"

    def __init__(self, server: ServerSpec, command: list[str], root: Path, setup: PythonSetup,
                 on_diagnostics: Callable[[Path, list[types.Diagnostic]], None] | None = None,
                 on_message: Callable[[str], None] | None = None,
                 on_progress: Callable[[str, str | None, int | None], None] | None = None) -> None:
        self.setup = setup
        self.odoo_tree: Path | None = None
        super().__init__(server, command, root, on_diagnostics=on_diagnostics, on_message=on_message,
                         on_progress=on_progress)

    def settings(self) -> dict:
        return self.setup.settings(self.server, self.odoo_tree)

    def prepare(self, temp: Path) -> None:
        self.odoo_tree = odoo_tree(self.setup, temp)


def _within(inner: types.Range, outer: types.Range) -> bool:
    return ((outer.start.line, outer.start.character) <= (inner.start.line, inner.start.character)
            and (inner.end.line, inner.end.character) <= (outer.end.line, outer.end.character))


def odoo_items(text: str, items: list[types.Diagnostic]) -> list[types.Diagnostic]:
    """``items`` without Odoo's idioms (odoo_idiom), nor the failed overloads of a call that only fails
    because of one of them (``sum(lines.mapped("price"))``)."""
    lines = text.split("\n")
    dropped = [d.range for d in items
               if odoo_idiom(str(d.code) if d.code else None, d.message,
                             lines[d.range.start.line] if d.range.start.line < len(lines) else "")]
    kept = []
    for d in items:
        line = lines[d.range.start.line] if d.range.start.line < len(lines) else ""
        if odoo_idiom(str(d.code) if d.code else None, d.message, line):
            continue
        if d.code == "reportCallIssue" and d.message.startswith("No overloads") and any(
                _within(r, d.range) for r in dropped):
            continue
        kept.append(d)
    return kept


def diagnostics_in(text: str, items: list[types.Diagnostic], source: str) -> list[ServerDiagnostic]:
    """The server's diagnostics as text ranges; hints and information are left out, and so are the Odoo
    idioms a static analyser misreads (odoo_items)."""
    return _session.diagnostics_in(text, items, source, keep=odoo_items)


def temp_root() -> Path:
    """Where Turbodoo's servers get their temporary directories: ``<cache>/turbodoo/tmp``."""
    return _session.temp_root("turbodoo")
