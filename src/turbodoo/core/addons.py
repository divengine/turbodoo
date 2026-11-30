# SPDX-License-Identifier: GPL-3.0-or-later
"""Odoo addons as their source shows them: the manifest read as data, the files grouped, and what is wrong.

Nothing here reads a file or runs anything: ``turbodoo.services.addons`` lists the folders and reads the
manifests, and hands their text and file names to these functions.

- ``parse_manifest(text)`` reads ``__manifest__.py`` with ``ast.literal_eval``: a manifest is a dict
  literal, and one that is not (a call, a name, an expression) is reported, never executed.
- ``file_groups(paths)`` sorts an addon's files into python, tests, xml, csv, security, static, i18n and other.
- ``make_addon(...)`` gives an ``Addon``: its identity, its manifest's keys and its diagnostics.
- ``make_inventory(...)`` adds what only the whole set shows: duplicate names, and dependencies that are
  not in the scanned folder (they may be in another addons path: an ``info``, not an error).

What is checked is **structure** (a folder with a readable manifest and ``__init__.py``, files that the
manifest lists and that exist), not **meaning** in Odoo: a module recognised here may still fail to install.
Every result is sorted and has a ``to_dict()`` for ``--json``; the diagnostic codes are stable.
"""

from __future__ import annotations

import ast
import enum
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

SCHEMA = 1                     # the ``--json`` schema of an inventory
MANIFEST = "__manifest__.py"
LEGACY_MANIFEST = "__openerp__.py"  # Odoo before 10; current Odoo ignores it
INIT = "__init__.py"
MANIFEST_MAX_BYTES = 512 * 1024  # a larger "manifest" is not read: literal_eval's cost grows with it
NAME = re.compile(r"^[A-Za-z0-9_]+$")  # a module's technical name, as Odoo imports it
GROUPS = ("python", "tests", "xml", "csv", "security", "static", "i18n", "other")


class Severity(enum.Enum):
    ERROR = "error"      # not usable as an addon as it is
    WARNING = "warning"  # recognised, but something is missing or odd
    INFO = "info"        # worth knowing, not wrong


class Code(enum.Enum):
    """What a diagnostic is about. The value is stable: it appears in ``--json`` output."""

    MANIFEST_UNREADABLE = "manifest_unreadable"    # the manifest cannot be read (permissions, encoding)
    MANIFEST_TOO_LARGE = "manifest_too_large"      # larger than MANIFEST_MAX_BYTES: not read
    MANIFEST_SYNTAX = "manifest_syntax"            # not Python
    MANIFEST_NOT_LITERAL = "manifest_not_literal"  # Python, but not a literal (a call, a name...): not run
    MANIFEST_NOT_DICT = "manifest_not_dict"        # a literal, but not a dict
    MANIFEST_NO_NAME = "manifest_no_name"          # no 'name' key
    MANIFEST_BAD_VALUE = "manifest_bad_value"      # a known key of the wrong type
    NO_INIT = "no_init"                            # no __init__.py: Odoo cannot import it
    INVALID_NAME = "invalid_name"                  # the folder's name is not a module name
    MISSING_FILE = "missing_file"                  # a file the manifest lists is not there
    LEGACY_MANIFEST = "legacy_manifest"            # __openerp__.py only: current Odoo ignores the folder
    NESTED_ADDON = "nested_addon"                  # an addon inside another addon
    NESTED_REPOSITORY = "nested_repository"        # a git checkout inside the scanned folder
    PERMISSION_DENIED = "permission_denied"        # a folder that cannot be listed
    UNREADABLE = "unreadable"                      # a folder that cannot be listed for another reason
    DUPLICATE_ADDON = "duplicate_addon"            # two addons with the same technical name
    UNKNOWN_DEPENDENCY = "unknown_dependency"      # a dependency that is not in the scanned folder
    TRUNCATED = "truncated"                        # a bound was reached: the result is partial
    NOT_FOUND = "not_found"                        # the path given is not a folder


@dataclass(frozen=True)
class Diagnostic:
    code: Code
    severity: Severity
    message: str
    path: str = ""  # relative to the scanned root, with '/'; "" is the root itself

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {"code": self.code.value, "severity": self.severity.value, "message": self.message}
        if self.path:
            data["path"] = self.path
        return data


@dataclass(frozen=True)
class Manifest:
    """The keys Turbodoo uses; ``raw`` keeps every literal key as read (for ``--json`` and later features)."""

    name: str | None = None
    version: str | None = None
    summary: str | None = None
    category: str | None = None
    author: str | None = None
    license: str | None = None
    depends: tuple[str, ...] = ()
    data: tuple[str, ...] = ()
    demo: tuple[str, ...] = ()
    assets: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # bundle -> its entries, as text
    installable: bool = True
    application: bool = False
    auto_install: bool = False
    raw: Mapping[str, object] = field(default_factory=dict, repr=False)


_TEXT_KEYS = ("name", "version", "summary", "category", "author", "license")
_LIST_KEYS = ("depends", "data", "demo")
_BOOL_KEYS = ("installable", "application")


def _entry(value: object) -> str:
    """An assets entry: a path, or a directive tuple such as ``('include', 'web._assets_core')``."""
    if isinstance(value, (tuple, list)):
        return " ".join(str(v) for v in value)
    return str(value)


def parse_manifest(text: str, path: str = MANIFEST) -> tuple[Manifest | None, list[Diagnostic]]:
    """The manifest in ``text``, or None and why not. ``path`` names it in the diagnostics."""
    problems: list[Diagnostic] = []
    if len(text.encode("utf-8", "surrogateescape")) > MANIFEST_MAX_BYTES:
        return None, [Diagnostic(Code.MANIFEST_TOO_LARGE, Severity.ERROR,
                                 f"larger than {MANIFEST_MAX_BYTES // 1024} KiB: not read", path)]
    try:
        tree = ast.parse(text, path, mode="eval")
    except SyntaxError as exc:
        where = f" (line {exc.lineno})" if exc.lineno else ""
        return None, [Diagnostic(Code.MANIFEST_SYNTAX, Severity.ERROR, f"not valid Python{where}: {exc.msg}", path)]
    except ValueError as exc:  # a NUL byte
        return None, [Diagnostic(Code.MANIFEST_SYNTAX, Severity.ERROR, f"not valid Python: {exc}", path)]
    try:
        value = ast.literal_eval(tree)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None, [Diagnostic(Code.MANIFEST_NOT_LITERAL, Severity.ERROR,
                                 "not a literal (it would have to be run to be read): not read", path)]
    if not isinstance(value, dict):
        return None, [Diagnostic(Code.MANIFEST_NOT_DICT, Severity.ERROR,
                                 f"a {type(value).__name__}, not a dict", path)]
    raw = {str(k): v for k, v in value.items()}

    def bad(key: str, wanted: str) -> None:
        problems.append(Diagnostic(Code.MANIFEST_BAD_VALUE, Severity.WARNING,
                                   f"'{key}' should be {wanted}, not {type(raw[key]).__name__}", path))

    values: dict[str, object] = {}
    for key in _TEXT_KEYS:
        if key in raw:
            if isinstance(raw[key], str):
                values[key] = raw[key].strip()
            else:
                bad(key, "a string")
    for key in _LIST_KEYS:
        if key in raw:
            items = raw[key]
            if isinstance(items, (list, tuple)) and all(isinstance(i, str) for i in items):
                values[key] = tuple(items)
            else:
                bad(key, "a list of strings")
    for key in _BOOL_KEYS:
        if key in raw:
            if isinstance(raw[key], bool):
                values[key] = raw[key]
            else:
                bad(key, "True or False")
    if "auto_install" in raw:  # True, False, or the dependencies that trigger it
        values["auto_install"] = bool(raw["auto_install"])
    if "assets" in raw:
        assets = raw["assets"]
        if isinstance(assets, dict) and all(isinstance(v, (list, tuple, set)) for v in assets.values()):
            # a set is accepted by Odoo too, in no stated order: sorted here
            values["assets"] = {str(k): tuple(_entry(e) for e in (sorted(v, key=str) if isinstance(v, set) else v))
                                for k, v in sorted(assets.items(), key=lambda kv: str(kv[0]))}
        else:
            bad("assets", "a dict of bundles, each a list")
    if not values.get("name"):
        problems.append(Diagnostic(Code.MANIFEST_NO_NAME, Severity.WARNING, "no 'name'", path))
    return Manifest(raw=raw, **values), problems  # type: ignore[arg-type]


def group_of(path: str) -> str:
    """The group of a file of an addon, by its path relative to the addon (with '/')."""
    parts = path.split("/")
    top = parts[0] if len(parts) > 1 else ""
    suffix = path.rsplit(".", 1)[-1].lower() if "." in parts[-1] else ""
    if top == "tests":
        return "tests"
    if top == "static":
        return "static"
    if top == "i18n" or suffix in ("po", "pot"):
        return "i18n"
    if top == "security":
        return "security"
    if suffix == "py":
        return "python"
    if suffix == "xml":
        return "xml"
    if suffix == "csv":
        return "csv"
    return "other"


@dataclass(frozen=True)
class FileGroups:
    """An addon's files by group, each sorted (paths relative to the addon, with '/')."""

    groups: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def __getitem__(self, group: str) -> tuple[str, ...]:
        return self.groups.get(group, ())

    @property
    def counts(self) -> dict[str, int]:
        return {g: len(self.groups[g]) for g in GROUPS if self.groups.get(g)}

    @property
    def all(self) -> frozenset[str]:
        return frozenset(p for files in self.groups.values() for p in files)


def file_groups(paths: Iterable[str]) -> FileGroups:
    found: dict[str, list[str]] = {}
    for path in paths:
        found.setdefault(group_of(path), []).append(path)
    return FileGroups({g: tuple(sorted(found[g])) for g in GROUPS if g in found})


@dataclass(frozen=True)
class Addon:
    """One addon folder: ``name`` is its technical name (the folder's), ``path`` is relative to the root."""

    name: str
    path: str
    manifest: Manifest | None
    files: FileGroups = field(default_factory=FileGroups)
    diagnostics: tuple[Diagnostic, ...] = ()
    files_truncated: bool = False

    @property
    def title(self) -> str:
        return (self.manifest.name if self.manifest is not None else None) or self.name

    @property
    def depends(self) -> tuple[str, ...]:
        return self.manifest.depends if self.manifest is not None else ()

    @property
    def ok(self) -> bool:
        """Recognised without errors (warnings may remain)."""
        return not any(d.severity is Severity.ERROR for d in self.diagnostics)

    def summary(self) -> str:
        """``sale 1.2 · Sales · depends sales_team, utm · 40 python, 80 xml``: one line, for the status line."""
        m = self.manifest
        bits = [self.name + (f" {m.version}" if m is not None and m.version else "")]
        if m is not None and m.name and m.name != self.name:
            bits.append(m.name)
        if self.depends:
            shown = ", ".join(self.depends[:6]) + (", ..." if len(self.depends) > 6 else "")
            bits.append(f"depends {shown}")
        counts = self.files.counts
        if counts:
            bits.append(", ".join(f"{n} {g}" for g, n in counts.items()))
        errors = [d for d in self.diagnostics if d.severity is not Severity.INFO]
        if errors:
            bits.append(f"{len(errors)} problem{'s' if len(errors) != 1 else ''}: {errors[0].message}")
        return " · ".join(bits)

    def to_dict(self, files: bool = False) -> dict[str, object]:
        m = self.manifest
        data: dict[str, object] = {"name": self.name, "path": self.path, "recognised": m is not None}
        if m is not None:
            data.update({"title": m.name, "version": m.version, "summary": m.summary, "category": m.category,
                         "author": m.author, "license": m.license, "depends": list(m.depends),
                         "data": list(m.data), "demo": list(m.demo),
                         "assets": {k: list(v) for k, v in m.assets.items()},
                         "installable": m.installable, "application": m.application,
                         "auto_install": m.auto_install})
        data["files"] = ({g: list(self.files[g]) for g in GROUPS if self.files[g]} if files
                         else self.files.counts)
        if self.files_truncated:
            data["files_truncated"] = True
        data["diagnostics"] = [d.to_dict() for d in self.diagnostics]
        return data


def _join(base: str, name: str) -> str:
    return f"{base}/{name}" if base else name


def make_addon(path: str, manifest_text: str | None, files: Iterable[str], *, unreadable: str | None = None,
               files_truncated: bool = False) -> Addon:
    """The addon at ``path`` (relative to the root, with '/'; its last part is the technical name), from its
    manifest's text (None with ``unreadable``: why it could not be read) and its files, relative to it."""
    name = path.rsplit("/", 1)[-1]
    where = _join(path, MANIFEST)
    problems: list[Diagnostic] = []
    manifest: Manifest | None = None
    if manifest_text is None:
        problems.append(Diagnostic(Code.MANIFEST_UNREADABLE, Severity.ERROR, unreadable or "cannot be read", where))
    else:
        manifest, found = parse_manifest(manifest_text, where)
        problems.extend(found)
    groups = file_groups(files)
    present = groups.all
    if INIT not in present:
        problems.append(Diagnostic(Code.NO_INIT, Severity.WARNING, "no __init__.py: Odoo cannot import it", path))
    if not NAME.match(name):
        problems.append(Diagnostic(Code.INVALID_NAME, Severity.WARNING,
                                   f"'{name}' is not a module name (letters, digits and _ only)", path))
    if manifest is not None and not files_truncated:
        for key in ("data", "demo"):
            for listed in getattr(manifest, key):
                if listed.strip("/") not in present and not listed.startswith(("http:", "https:")):
                    problems.append(Diagnostic(Code.MISSING_FILE, Severity.WARNING,
                                               f"'{key}' lists {listed}, which is not there", path))
    return Addon(name, path, manifest, groups, tuple(problems), files_truncated)


@dataclass(frozen=True)
class Inventory:
    """What a scan of ``root`` found: the addons by path, and what concerns the folder rather than one addon."""

    root: str
    addons: tuple[Addon, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()
    truncated: bool = False

    def by_name(self) -> dict[str, Addon]:
        """Each technical name's addon (the first by path when two share one)."""
        found: dict[str, Addon] = {}
        for addon in self.addons:
            found.setdefault(addon.name, addon)
        return found

    def addon_at(self, path: str) -> Addon | None:
        return next((a for a in self.addons if a.path == path), None)

    def all_diagnostics(self) -> list[Diagnostic]:
        return [*self.diagnostics, *(d for a in self.addons for d in a.diagnostics)]

    def to_dict(self, files: bool = False) -> dict[str, object]:
        return {"schema": SCHEMA, "root": self.root, "truncated": self.truncated,
                "addons": [a.to_dict(files) for a in self.addons],
                "diagnostics": [d.to_dict() for d in self.diagnostics]}


def make_inventory(root: str, addons: Iterable[Addon], diagnostics: Iterable[Diagnostic] = (),
                   truncated: bool = False) -> Inventory:
    found = sorted(addons, key=lambda a: a.path)
    extra = list(diagnostics)
    names: dict[str, list[str]] = {}
    for addon in found:
        names.setdefault(addon.name, []).append(addon.path)
    for name, paths in sorted(names.items()):
        if len(paths) > 1:
            extra.append(Diagnostic(Code.DUPLICATE_ADDON, Severity.WARNING,
                                    f"'{name}' is in {len(paths)} places: " + ", ".join(paths), paths[1]))
    known = set(names)
    missing: dict[str, list[str]] = {}
    for addon in found:
        for dep in addon.depends:
            if dep not in known:
                missing.setdefault(dep, []).append(addon.name)
    for dep, users in sorted(missing.items()):
        extra.append(Diagnostic(Code.UNKNOWN_DEPENDENCY, Severity.INFO,
                                f"'{dep}' is not in this folder (needed by {', '.join(sorted(set(users))[:5])}"
                                + (", ..." if len(set(users)) > 5 else "") + ")"))
    if truncated:
        extra.append(Diagnostic(Code.TRUNCATED, Severity.WARNING, "a bound was reached: the inventory is partial"))
    order = {s: i for i, s in enumerate(Severity)}
    extra.sort(key=lambda d: (order[d.severity], d.code.value, d.path, d.message))
    return Inventory(root, tuple(found), tuple(extra), truncated)


def load_order(inventory: Inventory) -> list[str]:
    """The technical names, each after the ones it depends on (as far as the folder knows them); a cycle or an
    unknown dependency does not stop it: what remains follows by name."""
    addons = inventory.by_name()
    done: list[str] = []
    seen: set[str] = set()
    for start in sorted(addons):
        stack = [(start, iter(sorted(addons[start].depends)))]
        if start in seen:
            continue
        seen.add(start)
        while stack:
            name, deps = stack[-1]
            dep = next(deps, None)
            if dep is None:
                stack.pop()
                done.append(name)
            elif dep in addons and dep not in seen:
                seen.add(dep)
                stack.append((dep, iter(sorted(addons[dep].depends))))
    return done


def inventory_lines(inventory: Inventory) -> list[str]:
    """The inventory as text, for ``turbodoo addons``."""
    lines = []
    width = max((len(a.name) for a in inventory.addons), default=0)
    for addon in inventory.addons:
        m = addon.manifest
        version = (m.version or "-") if m is not None else "?"
        title = addon.title if m is not None else "(not recognised)"
        lines.append(f"{addon.name:<{width}}  {version:<10}  {title}")
        if addon.depends:
            lines.append(f"{'':<{width}}  depends: {', '.join(addon.depends)}")
        counts = addon.files.counts
        if counts:
            lines.append(f"{'':<{width}}  files: " + ", ".join(f"{n} {g}" for g, n in counts.items()))
        for d in addon.diagnostics:
            lines.append(f"{'':<{width}}  {d.severity.value}: {d.message}")
    for d in inventory.diagnostics:
        lines.append(f"{d.severity.value}: {d.path + ': ' if d.path else ''}{d.message}")
    problems = sum(1 for d in inventory.all_diagnostics() if d.severity is not Severity.INFO)
    lines.append(f"{len(inventory.addons)} addon{'s' if len(inventory.addons) != 1 else ''} in {inventory.root}"
                 + (f", {problems} problem{'s' if problems != 1 else ''}" if problems else "")
                 + (" (partial: a bound was reached)" if inventory.truncated else ""))
    return lines
