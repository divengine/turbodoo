# SPDX-License-Identifier: GPL-3.0-or-later
"""Scan a folder for Odoo addons: list it, read the manifests, never run them, never write.

- ``scan(root)``: the addons under ``root`` (``root`` itself when it is one), as a
  ``turbodoo.core.addons.Inventory``. The search goes ``Bounds.max_depth`` folders down, stops at an addon
  (whose files are then listed), skips hidden folders, caches and virtual environments, and follows a
  symbolic link only to a folder it has not seen. Every bound reached is said (``truncated``).
- ``read_addon(folder)``: one folder as an addon, or None when it has no ``__manifest__.py`` (the Explorer).
- ``scan_source(session, root)``: the same scan behind the source root's gate: listing the folder is what
  establishes ``source.read`` (docs/architecture/targets-and-capabilities.md, 10.1), and a refusal is an
  ``Outcome`` failure, never an exception.

What cannot be listed or read is a diagnostic (permission denied, not UTF-8, too large), not a crash.
"""

from __future__ import annotations

import os
import stat
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from turbodoo.core.addons import (
    LEGACY_MANIFEST,
    MANIFEST,
    MANIFEST_MAX_BYTES,
    Addon,
    Code,
    Diagnostic,
    Inventory,
    Severity,
    make_addon,
    make_inventory,
)
from turbodoo.core.capabilities import Capability, Evidence, EvidenceKind, Finding, State
from turbodoo.core.problems import Outcome
from turbodoo.core.sessions import SCAN_ADDONS, Decision, SourceSession

SKIPPED = frozenset({"__pycache__", "node_modules", "venv", "env", "site-packages"})  # besides any .name


@dataclass(frozen=True)
class Bounds:
    max_depth: int = 4          # folders below the root searched for addons
    max_folders: int = 20_000   # folders listed while searching
    max_addons: int = 5_000
    max_files: int = 20_000     # files listed in one addon


def _skipped(name: str) -> bool:
    return name.startswith(".") or name in SKIPPED


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix() if path != root else ""
    except ValueError:
        return path.as_posix()


def _why(exc: OSError) -> str:
    return exc.strerror or exc.__class__.__name__


def _list(folder: Path) -> list[os.DirEntry]:
    with os.scandir(folder) as entries:
        return list(entries)


def _is_dir(entry: os.DirEntry) -> bool:
    try:
        return entry.is_dir()  # follows a symbolic link
    except OSError:
        return False


def read_manifest(path: Path) -> tuple[str | None, str | None]:
    """The text of a manifest, or None and why not (too large, not UTF-8, cannot be read)."""
    try:
        size = path.stat().st_size
        if size > MANIFEST_MAX_BYTES:
            return None, f"larger than {MANIFEST_MAX_BYTES // 1024} KiB: not read"
        with open(path, "rb") as handle:
            data = handle.read(MANIFEST_MAX_BYTES + 1)
    except OSError as exc:
        return None, _why(exc)
    try:
        return data.decode("utf-8"), None
    except UnicodeDecodeError:
        return None, "not UTF-8 text"


def _addon_files(folder: Path, root: Path, bounds: Bounds, problems: list[Diagnostic]) -> tuple[list[str], bool]:
    """The files of the addon at ``folder``, relative to it; True when ``max_files`` stopped the listing."""
    files: list[str] = []
    seen = {os.path.realpath(folder)}
    queue = deque([(folder, "")])
    while queue:
        here, prefix = queue.popleft()
        try:
            entries = _list(here)
        except PermissionError as exc:
            problems.append(Diagnostic(Code.PERMISSION_DENIED, Severity.WARNING, f"cannot be listed: {_why(exc)}",
                                       _rel(here, root)))
            continue
        except OSError as exc:
            problems.append(Diagnostic(Code.UNREADABLE, Severity.WARNING, f"cannot be listed: {_why(exc)}",
                                       _rel(here, root)))
            continue
        for entry in sorted(entries, key=lambda e: e.name):
            name = f"{prefix}{entry.name}"
            if _is_dir(entry):
                if _skipped(entry.name):
                    continue
                sub = Path(entry.path)
                if (sub / MANIFEST).is_file():
                    problems.append(Diagnostic(Code.NESTED_ADDON, Severity.WARNING,
                                               "an addon inside another addon: Odoo does not load it from here",
                                               _rel(sub, root)))
                    continue
                real = os.path.realpath(sub)
                if real in seen:
                    continue
                seen.add(real)
                queue.append((sub, name + "/"))
            else:
                if entry.name.endswith((".pyc", ".pyo")):
                    continue
                files.append(name)
                if len(files) >= bounds.max_files:
                    return files, True
    return files, False


def read_addon(folder: Path, root: Path | None = None, bounds: Bounds = Bounds()) -> Addon | None:
    """``folder`` as an addon (paths relative to ``root``, by default its parent), or None if it is not one."""
    folder = Path(folder)
    root = Path(root) if root is not None else folder.parent
    manifest = folder / MANIFEST
    try:
        if not manifest.is_file():
            return None
    except OSError:
        return None
    text, why = read_manifest(manifest)
    problems: list[Diagnostic] = []
    files, truncated = _addon_files(folder, root, bounds, problems)
    addon = make_addon(_rel(folder, root), text, files, unreadable=why, files_truncated=truncated)
    if problems:
        addon = Addon(addon.name, addon.path, addon.manifest, addon.files, (*addon.diagnostics, *problems),
                      addon.files_truncated)
    return addon


def scan(root: Path, bounds: Bounds = Bounds()) -> Inventory:
    """The addons under ``root``; when ``root`` is an addon itself, that one (paths relative to its parent)."""
    root = Path(root).expanduser().absolute()
    try:
        is_folder = root.is_dir()
    except OSError:
        is_folder = False
    if not is_folder:
        return make_inventory(str(root), (), [Diagnostic(Code.NOT_FOUND, Severity.ERROR, "not a folder")])
    if (root / MANIFEST).is_file():
        addon = read_addon(root, root.parent, bounds)
        return make_inventory(str(root.parent), [addon] if addon is not None else [])
    addons: list[Addon] = []
    problems: list[Diagnostic] = []
    seen = {os.path.realpath(root)}
    queue = deque([(root, 0)])
    listed = 0
    truncated = False
    while queue:
        folder, depth = queue.popleft()
        if listed >= bounds.max_folders:
            truncated = True
            break
        listed += 1
        try:
            entries = _list(folder)
        except PermissionError as exc:
            problems.append(Diagnostic(Code.PERMISSION_DENIED, Severity.WARNING, f"cannot be listed: {_why(exc)}",
                                       _rel(folder, root)))
            continue
        except OSError as exc:
            problems.append(Diagnostic(Code.UNREADABLE, Severity.WARNING, f"cannot be listed: {_why(exc)}",
                                       _rel(folder, root)))
            continue
        names = {e.name for e in entries}
        if folder != root and ".git" in names:
            problems.append(Diagnostic(Code.NESTED_REPOSITORY, Severity.INFO,
                                       "a git repository of its own inside the scanned folder", _rel(folder, root)))
        for entry in sorted(entries, key=lambda e: e.name):
            if _skipped(entry.name) or not _is_dir(entry):
                continue
            sub = Path(entry.path)
            real = os.path.realpath(sub)
            if real in seen:
                continue
            seen.add(real)
            try:
                has_manifest = (sub / MANIFEST).is_file()
                legacy = not has_manifest and (sub / LEGACY_MANIFEST).is_file()
            except OSError:
                has_manifest = legacy = False
            if has_manifest:
                addon = read_addon(sub, root, bounds)
                if addon is not None:
                    addons.append(addon)
                if len(addons) >= bounds.max_addons:
                    truncated = True
                    queue.clear()
                    break
            elif legacy:
                problems.append(Diagnostic(Code.LEGACY_MANIFEST, Severity.WARNING,
                                           f"only {LEGACY_MANIFEST}: current Odoo does not load it",
                                           _rel(sub, root)))
            elif depth + 1 < bounds.max_depth:
                queue.append((sub, depth + 1))
    return make_inventory(str(root), addons, problems, truncated)


def _listable(root: Path) -> tuple[bool, str]:
    try:
        mode = root.stat().st_mode
        if not stat.S_ISDIR(mode):
            return False, "not a folder"
        with os.scandir(root):
            pass
    except OSError as exc:
        return False, _why(exc)
    return True, "the folder was listed"


def scan_source(session: SourceSession, root: Path, bounds: Bounds = Bounds()) -> Outcome[Inventory]:
    """``scan(root)`` for the source root of ``session``: the listing establishes ``source.read`` first."""
    ok, detail = _listable(Path(root).expanduser())
    session.record_capability(Capability.SOURCE_READ, Finding(
        State.SUPPORTED if ok else State.DENIED, (Evidence(EvidenceKind.PROBED if ok else EvidenceKind.ERROR, detail),)))
    gate = session.require(SCAN_ADDONS)
    if gate.decision is not Decision.ALLOW:
        return Outcome.failure(gate.problem)  # type: ignore[arg-type]
    return Outcome.success(scan(root, bounds))
