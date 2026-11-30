# SPDX-License-Identifier: GPL-3.0-or-later
"""Following an addon's references to their files: XML ids, QWeb templates, a manifest's data and assets.

``resolve(reference, path, roots, read)`` finds what a reference of
``turbodoo.core.webrefs`` names, from the file at ``path``:

* an XML id or a QWeb template: among the XML files of the module it names
  (``module.name``; a bare ``name`` is the file's own module), found in the
  addon folders ``roots`` (the open folder, the configured Odoo roots);
* a manifest's ``data`` entry: the file of the manifest's module;
* an ``assets`` entry: ``module/path`` in that module's folder, every match
  when it is a glob.

What cannot be found is said (``Resolution.message``), never guessed: no
other module is searched, no similar name offered. Files are only read.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from turbodoo.core import webrefs
from turbodoo.core.webrefs import Reference
from turbodoo.i18n import _

MANIFESTS = ("__manifest__.py", "__openerp__.py")
SKIPPED = {"node_modules", "__pycache__", ".git", "lib"}  # not searched for XML (vendored libraries)
MAX_MATCHES = 500  # an assets glob shows at most this many files
MAX_FILE = 5_000_000


@dataclass(frozen=True)
class Target:
    path: Path
    row: int = 0
    column: int = 0
    length: int = 0


@dataclass(frozen=True)
class Resolution:
    targets: list[Target] = field(default_factory=list)
    message: str | None = None  # why nothing was found, for the user


def is_module(folder: Path) -> bool:
    return any((folder / name).is_file() for name in MANIFESTS)


def module_of(path: Path) -> Path | None:
    """The module folder that holds ``path`` (the nearest one with a manifest), or None."""
    folder = path if path.is_dir() else path.parent
    for candidate in (folder, *folder.parents):
        if is_module(candidate):
            return candidate
    return None


def addon_roots(folder: Path | None, current: Path | None, configured: list[Path]) -> list[Path]:
    """Where modules are looked for, in order: the current file's addons folder, the open folder (or the
    folder holding it, when it is a module, and its subfolders that hold modules), the configured roots."""
    roots: list[Path] = []
    module = module_of(current) if current is not None else None
    if module is not None:
        roots.append(module.parent)
    if folder is not None:
        if is_module(folder):
            roots.append(folder.parent)
        else:
            roots.append(folder)
            try:
                children = sorted(p for p in folder.iterdir() if p.is_dir() and not p.name.startswith("."))
            except OSError:
                children = []
            for child in children:
                try:
                    if child.name not in SKIPPED and any(is_module(p) for p in child.iterdir() if p.is_dir()):
                        roots.append(child)
                except OSError:
                    continue
    roots += configured
    seen: list[Path] = []
    for root in roots:
        if root not in seen:
            seen.append(root)
    return seen


def module_dir(name: str, roots: list[Path]) -> Path | None:
    """The folder of module ``name``: the first root that has it (as Odoo's addons path would pick)."""
    if not name or "/" in name or name in (".", ".."):
        return None
    for root in roots:
        candidate = root / name
        if is_module(candidate):
            return candidate
    return None


def xml_files(module: Path) -> list[Path]:
    found: list[Path] = []
    for here, dirs, files in os.walk(module):
        dirs[:] = sorted(d for d in dirs if d not in SKIPPED and not d.startswith("."))
        found += [Path(here) / f for f in sorted(files) if f.lower().endswith(".xml")]
    return found


def read_file(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_FILE:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


_declared: dict[Path, tuple[tuple[int, int], list[webrefs.Declaration]]] = {}


def _declarations(path: Path, text: str, from_disk: bool) -> list[webrefs.Declaration]:
    """``webrefs.declarations``, kept per file while the file on disk does not change."""
    if not from_disk:
        return webrefs.declarations(text)
    try:
        info = path.stat()
        stamp = (info.st_mtime_ns, info.st_size)
    except OSError:
        return webrefs.declarations(text)
    kept = _declared.get(path)
    if kept is not None and kept[0] == stamp:
        return kept[1]
    found = webrefs.declarations(text)
    if len(_declared) > 5000:
        _declared.clear()
    _declared[path] = (stamp, found)
    return found


def resolve(reference: Reference, path: Path, roots: list[Path],
            read: Callable[[Path], str | None] | None = None) -> Resolution:
    """What ``reference`` (in the file at ``path``) names. ``read`` gives a file's text (an open editor's,
    unsaved); None reads the disk."""
    if reference.kind == "dynamic":
        return Resolution(message=_("{value} is an expression, not a name: it cannot be followed").format(
            value=reference.value))
    if reference.kind == "bundle":
        return Resolution(message=_("{value} is an asset bundle, not a file").format(value=reference.value))
    own = module_of(path)
    if reference.kind == "data":
        if own is None:
            return Resolution(message=_("This manifest is not in a module folder"))
        target = (own / reference.value).resolve()
        if own.resolve() not in target.parents or not target.is_file():
            return Resolution(message=_("{value} is not a file of {module}").format(value=reference.value,
                                                                                    module=own.name))
        return Resolution([Target(target)])
    if reference.kind == "asset":
        return _asset(reference.value, own, roots)
    split = webrefs.split_xmlid(reference.value, own.name if own is not None else None)
    if split is None:
        return Resolution(message=_("{value} has no module, and this file is not in one").format(
            value=reference.value))
    module_name, name = split
    module = own if own is not None and own.name == module_name else module_dir(module_name, roots)
    if module is None:
        return Resolution(message=_("Module {module} is not in the open folder or the Odoo roots "
                                    "(Options > Python and Odoo)").format(module=module_name))
    searched = [module] + ([own] if own is not None and own != module else [])
    targets: list[Target] = []
    for folder in searched:
        for file in xml_files(folder):
            text = read(file) if read is not None else None
            from_disk = text is None
            text = read_file(file) if text is None else text
            if not text or name not in text:
                continue
            for found in _declarations(file, text, from_disk):
                if webrefs.matches(found, reference, module_name, name, folder.name):
                    targets.append(Target(file, found.row, found.column, len(found.name)))
    if not targets:
        what = _("template") if reference.kind == "qweb" else _("XML id")
        return Resolution(message=_("The {what} {value} is not declared in {module}").format(
            what=what, value=reference.value, module=module_name))
    return Resolution(targets)


def _asset(value: str, own: Path | None, roots: list[Path]) -> Resolution:
    parts = webrefs.asset_parts(value)
    if parts is None:
        return Resolution(message=_("{value} does not start with a module").format(value=value))
    module_name, rest = parts
    module = own if own is not None and own.name == module_name else module_dir(module_name, roots)
    if module is None:
        return Resolution(message=_("Module {module} is not in the open folder or the Odoo roots "
                                    "(Options > Python and Odoo)").format(module=module_name))
    base = module.resolve()
    if webrefs.is_glob(rest):
        try:
            found = sorted(p for p in module.glob(rest) if p.is_file())
        except (ValueError, OSError):
            found = []
        found = [p for p in found if base in p.resolve().parents][:MAX_MATCHES]
        if not found:
            return Resolution(message=_("No file of {module} matches {value}").format(module=module_name,
                                                                                    value=value))
        return Resolution([Target(p) for p in found])
    target = (module / rest).resolve()
    if base not in target.parents or not target.is_file():
        return Resolution(message=_("{value} is not a file of {module}").format(value=value, module=module_name))
    return Resolution([Target(target)])
