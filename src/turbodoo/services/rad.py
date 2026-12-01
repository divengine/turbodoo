# SPDX-License-Identifier: GPL-3.0-or-later
"""Read an Odoo module's files for ``turbodoo.core.odoo_edit``, and apply its plans only to the files previewed.

- ``read_module(module)`` returns the module's manifest, package files, models, access CSVs and XML, each
  exactly as on disk (``turbodoo.services.files.read_source``); with ``static=True`` also the scripts,
  templates and styles of ``static/src`` (Add OWL component refuses files and templates that exist).
- ``apply(module, plan)`` first checks every file: an edited one must still hash to the text that was
  previewed, a new one must still not exist, and none may lead outside the module; anything else is refused
  (``StaleFile``, ``RadError``) before one byte is written. Each text is parsed again
  (``odoo_edit.validate``). Edits are saved atomically (a temporary file, then a rename, as
  ``write_source`` does), new files with exclusive creation. If a write fails, the files already written get
  their previewed text back and the new ones are removed.
- ``depends_models`` lists the models the module's dependencies declare, when their folders are found.
"""

from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath

from turbodoo.core import odoo_edit
from turbodoo.core.odoo_edit import Plan
from turbodoo.services.files import FileProblem, Stamp, read_source, write_source

MANIFEST = odoo_edit.MANIFEST
_SKIP = {"__pycache__", "static", "i18n", "node_modules", ".git"}
_STATIC = (".js", ".xml", ".scss", ".css")
MAX_FILES = 400  # a module's own files read for a plan
MAX_SCAN = 3000  # Python files read to list the dependencies' models


class RadError(Exception):
    """The plan cannot be applied; the message says why, for the user."""


class StaleFile(RadError):
    """A file changed since its preview: nothing was written."""


def module_of(path: Path, stop: Path | None = None) -> Path | None:
    """The module ``path`` is in (or is): the nearest folder with a ``__manifest__.py``, not above ``stop``."""
    path = path.resolve()
    for folder in (path, *path.parents) if path.is_dir() else path.parents:
        if (folder / MANIFEST).is_file():
            return folder
        if stop is not None and folder == stop.resolve():
            break
    return None


def _wanted(relative: PurePosixPath, static: bool = False) -> bool:
    if static and relative.parts[:2] == ("static", "src") and relative.suffix in _STATIC:
        return not any(part in _SKIP - {"static"} or part.startswith(".") for part in relative.parts)
    if any(part in _SKIP or part.startswith(".") for part in relative.parts):
        return False
    if len(relative.parts) == 1:
        return relative.name in (MANIFEST, "__init__.py")
    return relative.suffix in (".py", ".xml", ".csv")


def read_module(module: Path, *, static: bool = False) -> dict[str, str]:
    """The module's files a plan may read or edit: path relative to ``module`` -> exact text; ``static``: with
    the files of ``static/src``."""
    if not (module / MANIFEST).is_file():
        raise RadError(f"{module} has no {MANIFEST}: it is not an Odoo module.")
    files: dict[str, str] = {}
    for path in sorted(module.rglob("*")):
        relative = PurePosixPath(path.relative_to(module).as_posix())
        if not _wanted(relative, static) or not path.is_file() or path.is_symlink():
            continue
        if len(files) >= MAX_FILES:
            raise RadError(f"{module.name} has more than {MAX_FILES} source files: not read for a plan.")
        try:
            files[relative.as_posix()] = read_source(path).text
        except FileProblem as exc:
            if relative.as_posix() == MANIFEST:
                raise RadError(str(exc)) from exc
    return files


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _target(module: Path, relative: str) -> Path:
    pure = PurePosixPath(relative)
    if pure.is_absolute() or ".." in pure.parts or not pure.parts or "\\" in relative:
        raise RadError(f"{relative}: not a path inside the module.")
    target = module.joinpath(*pure.parts)
    resolved = target.resolve()
    if resolved != module and module not in resolved.parents:
        raise RadError(f"{relative} would be written outside {module}.")
    return target


def check(module: Path, plan: Plan) -> list[tuple[Path, odoo_edit.Change, Stamp | None]]:
    """Every change's file, refused unless it is still what the preview showed."""
    module = module.resolve()
    checked = []
    stale = []
    for change in plan.changes:
        target = _target(module, change.path)
        odoo_edit.validate(change.path, change.after)
        if change.before is None:
            if target.exists() or target.is_symlink():
                stale.append(f"{change.path} (it exists now)")
            checked.append((target, change, None))
            continue
        try:
            data = target.read_bytes()
            stamp = target.stat()
        except FileNotFoundError:
            stale.append(f"{change.path} (it was deleted)")
            continue
        except OSError as exc:
            raise RadError(f"{change.path} cannot be read: {exc.strerror or exc}") from exc
        if hashlib.sha256(data).hexdigest() != digest(change.before):
            stale.append(change.path)
        checked.append((target, change, Stamp(stamp.st_mtime_ns, stamp.st_size)))
    if stale:
        raise StaleFile("Changed since the preview, so nothing was written: " + ", ".join(stale)
                        + ". Preview again.")
    return checked


def apply(module: Path, plan: Plan) -> list[Path]:
    """Write the plan's files (see the module's text). Returns the files written, in order."""
    try:
        checked = check(module, plan)
    except odoo_edit.EditRefused as exc:
        raise RadError(str(exc)) from exc
    root = module.resolve()
    done: list[tuple[Path, odoo_edit.Change]] = []
    made_dirs: list[Path] = []
    try:
        for target, change, stamp in checked:
            if change.before is None:
                missing = [p for p in (target.parent, *target.parent.parents) if p != root and root in p.parents
                           and not p.exists()]
                for folder in reversed(missing):
                    folder.mkdir()
                    made_dirs.append(folder)
                with open(target, "x", encoding="utf-8", newline="") as handle:  # "x": never over a file
                    done.append((target, change))
                    handle.write(change.after)
            else:
                write_source(target, change.after, expected=stamp)  # refuses a change since the check
                done.append((target, change))
    except (OSError, FileProblem) as exc:
        for target, change in reversed(done):
            try:
                if change.before is None:
                    target.unlink()
                else:
                    write_source(target, change.before, expected=None, overwrite=True)
            except (OSError, FileProblem):
                pass
        for folder in reversed(made_dirs):
            try:
                folder.rmdir()
            except OSError:
                pass
        why = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        raise RadError(f"Not applied ({why}): the files written were put back as they were.") from exc
    return [target for target, _change in done]


def dependency_folders(module: Path, depends: list[str], roots: list[Path]) -> list[Path]:
    """The folders of ``depends`` found beside the module or in ``roots`` (the first one found wins)."""
    places = [module.parent, *roots]
    found = []
    for name in depends:
        for root in places:
            candidate = root / name
            if (candidate / MANIFEST).is_file():
                found.append(candidate)
                break
    return found


def depends_models(module: Path, roots: list[Path]) -> list[str]:
    """The models (``_name``) that the module's direct dependencies declare in their ``models`` folder,
    sorted; empty when they are not found."""
    try:
        manifest = odoo_edit.manifest_of(read_source(module / MANIFEST).text)
    except (FileProblem, odoo_edit.EditRefused):
        return []
    depends = [d for d in manifest.get("depends", []) if isinstance(d, str)]
    models: set[str] = set()
    read = 0
    for folder in dependency_folders(module, depends, roots):
        for path in sorted((folder / "models").rglob("*.py")):
            read += 1
            if read > MAX_SCAN:
                return sorted(models)
            try:
                models.update(odoo_edit.declared_models(read_source(path).text))
            except FileProblem:
                continue
    return sorted(models)
