# SPDX-License-Identifier: GPL-3.0-or-later
"""Write a generated Odoo module into an addons folder, never outside it and never over anything there.

- ``plan(root, files)`` resolves each file under ``root`` and refuses (``ScaffoldError``) when ``root`` is not
  a folder, when a path would leave it (``..``, an absolute path, a symbolic link that points elsewhere), or
  when the module's folder already exists and is not empty: generated text never replaces handwritten code.
- ``write(planned)`` creates the files with exclusive creation (``open(..., "x")``): a file that appeared
  since the plan stops the write instead of being replaced. If any file fails, the files and folders this
  call created are removed again and nothing else is touched.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from turbodoo.core.odoo_scaffold import GeneratedFile


class ScaffoldError(Exception):
    """The module cannot be written; the message says why, for the user."""


@dataclass(frozen=True)
class Planned:
    root: Path  # the addons folder, resolved
    module: Path  # root / the module's folder
    files: tuple[tuple[Path, str], ...] = field(repr=False)  # (absolute path, text)


def _inside(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def plan(root: Path, files: list[GeneratedFile]) -> Planned:
    root = root.expanduser()
    if not root.is_dir():
        raise ScaffoldError(f"{root} is not a folder.")
    root = root.resolve()
    resolved: list[tuple[Path, str]] = []
    tops = set()
    for item in files:
        relative = PurePosixPath(item.path)
        if relative.is_absolute() or ".." in relative.parts or not relative.parts or "\\" in item.path:
            raise ScaffoldError(f"{item.path}: not a path inside the addons folder.")
        tops.add(relative.parts[0])
        target = root.joinpath(*relative.parts)
        # resolve() follows a symbolic link anywhere on the way: the real place must stay under root
        if not _inside(target.resolve(), root):
            raise ScaffoldError(f"{item.path} would be written outside {root}.")
        resolved.append((target, item.text))
    if len(tops) != 1:
        raise ScaffoldError("A module is one folder in the addons folder.")
    module = root / tops.pop()
    if module.is_symlink() or (module.exists() and not module.is_dir()):
        raise ScaffoldError(f"{module.name} already exists in {root} and is not a folder.")
    if module.is_dir() and any(module.iterdir()):
        raise ScaffoldError(f"{module.name} already exists in {root}: nothing is written over it. "
                            "Choose another technical name, or move that folder away first.")
    for target, _text in resolved:
        if target.exists() or target.is_symlink():
            raise ScaffoldError(f"{target} already exists: nothing is written over it.")
    return Planned(root, module, tuple(resolved))


def write(planned: Planned) -> list[Path]:
    """Create every planned file (and its folders). Returns the files written, in order."""
    made_dirs: list[Path] = []
    made_files: list[Path] = []
    try:
        for target, text in planned.files:
            missing = [p for p in (target.parent, *target.parent.parents) if _inside(p, planned.root)
                       and p != planned.root and not p.exists()]
            for folder in reversed(missing):
                folder.mkdir()
                made_dirs.append(folder)
            if not _inside(target.resolve(), planned.root):
                raise ScaffoldError(f"{target} would be written outside {planned.root}.")
            with open(target, "x", encoding="utf-8", newline="\n") as handle:  # "x": never over a file
                made_files.append(target)
                handle.write(text)
    except (OSError, ScaffoldError) as exc:
        for path in reversed(made_files):
            try:
                path.unlink()
            except OSError:
                pass
        for folder in reversed(made_dirs):
            try:
                folder.rmdir()  # only if still empty: nothing someone else put there is removed
            except OSError:
                pass
        if isinstance(exc, ScaffoldError):
            raise
        if isinstance(exc, FileExistsError):
            raise ScaffoldError(f"{exc.filename} appeared meanwhile: nothing was written over it, "
                                "and what this generation had written was removed.") from exc
        raise ScaffoldError(f"Cannot write {getattr(exc, 'filename', None) or planned.module}: "
                            f"{exc.strerror or exc}. What this generation had written was removed.") from exc
    return made_files


def generate(root: Path, files: list[GeneratedFile]) -> list[Path]:
    return write(plan(root, files))

