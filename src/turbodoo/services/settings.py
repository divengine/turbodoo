# SPDX-License-Identifier: GPL-3.0-or-later
"""Workspace and global settings on disk: find, read, validate, create and save them (#10).

- A **workspace** is the folder that holds ``.turbodoo/settings.json``. It is
  found at the folder the user opened, or above it (as git finds a
  repository), or named explicitly (``--workspace DIR``). Nothing assumes the
  current directory is one.
- The **global settings** are ``settings.json`` beside the preferences:
  ``$XDG_CONFIG_HOME/turbodoo/`` (``~/.config/turbodoo``; ``%APPDATA%\\turbodoo``
  on Windows). They are the user's own: personal instances and the list of
  trusted workspaces.

Every read is validated by ``turbodoo.core.workspace.parse_settings``: a file
that is not JSON, a key repeated in one object, an unknown key or a key that
names a secret is a ``Problem`` that names the file and the setting, never a
setting silently ignored. Every write goes through ``update``: the file is
read again, changed, validated **before** it is written (settings that would
not read back, or would hold a secret, are never written), and replaced
atomically, so an interrupted save leaves the old file whole.

The precedence of one run (docs/architecture/targets-and-capabilities.md, 3.2)
is ``turbodoo.core.workspace.open_workspace``'s; ``open_run`` only reads the
two files it combines.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from turbodoo.core.instances import NAME, InstanceDef
from turbodoo.core.problems import ErrorCode, Outcome, Problem
from turbodoo.core.workspace import (
    SETTINGS_DIR,
    SETTINGS_FILE,
    Settings,
    SettingsScope,
    SourceRoot,
    Workspace,
    dump_settings,
    open_workspace,
    parse_settings,
)
from turbodoo.i18n import _
from turbodoo.services import preferences

W, G = SettingsScope.WORKSPACE, SettingsScope.GLOBAL
MAX_BYTES = 1 << 20  # a settings file is small: a larger one is refused rather than read


class SettingsError(Exception):
    """Settings that cannot be read, saved or created; ``problems`` says why (never with a secret)."""

    def __init__(self, *problems: Problem) -> None:
        super().__init__("; ".join(p.message for p in problems))
        self.problems = problems


def global_path() -> Path:
    """The user's global settings: next to the preferences, never in a workspace."""
    return preferences.preferences_path().parent / SETTINGS_FILE


def workspace_file(root: Path) -> Path:
    return root / SETTINGS_DIR / SETTINGS_FILE


def find_workspace(start: Path) -> Path | None:
    """The workspace that holds ``start``: the nearest folder at or above it with ``.turbodoo/settings.json``."""
    start = start.expanduser().resolve()
    if not start.is_dir():
        start = start.parent
    for folder in (start, *start.parents):
        if workspace_file(folder).is_file():
            return folder
    return None


def _no_repeats(pairs: list[tuple[str, object]]) -> dict[str, object]:
    keys = [k for k, _v in pairs]
    repeated = sorted({k for k in keys if keys.count(k) > 1})
    if repeated:
        raise _Repeated(repeated)
    return dict(pairs)


class _Repeated(ValueError):
    def __init__(self, keys: list[str]) -> None:
        super().__init__(keys)
        self.keys = keys


def _located(path: Path, problems: tuple[Problem, ...]) -> tuple[Problem, ...]:
    """The problems of one file, each message naming that file."""
    return tuple(replace(p, message=f"{path}: {p.message}") for p in problems)


def read(path: Path, scope: SettingsScope) -> Outcome[Settings]:
    """One settings file, validated. A missing global file is empty settings; a missing workspace file, a problem."""
    def bad(message: str, setting: str = "") -> Outcome[Settings]:
        return Outcome.failure(Problem(ErrorCode.INVALID_SETTINGS, f"{path}: {message}", setting=setting))

    try:
        if path.stat().st_size > MAX_BYTES:
            return bad(f"larger than {MAX_BYTES // 1024} KiB: not a settings file")
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        if scope is G:
            return Outcome.success(Settings(G))
        return bad("no workspace settings here (turbodoo workspace init creates them)")
    except UnicodeDecodeError:
        return bad("not UTF-8 text")
    except OSError as exc:
        return bad(f"cannot be read ({exc.strerror or exc})")
    try:
        data = json.loads(text, object_pairs_hook=_no_repeats)
    except _Repeated as exc:
        return bad(f"a key appears twice in one object: {', '.join(exc.keys)}")
    except json.JSONDecodeError as exc:
        return bad(f"not valid JSON (line {exc.lineno}, column {exc.colno}): {exc.msg}")
    outcome = parse_settings(data, scope)
    return outcome if outcome.ok else Outcome.failure(*_located(path, outcome.problems))


def _write_atomic(path: Path, text: str) -> None:
    """Replace ``path`` with ``text`` in one step: a crash leaves the old file or the new one, never half of one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = path.stat().st_mode & 0o777
    except FileNotFoundError:
        mode = None
    fd, temporary = tempfile.mkstemp(prefix=".settings.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if mode is not None:
            os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def render(settings: Settings) -> str:
    """The file's text for ``settings``: two-space JSON, one final newline."""
    return json.dumps(dump_settings(settings), indent=2, ensure_ascii=False) + "\n"


def write(path: Path, settings: Settings) -> None:
    """Save ``settings`` to ``path`` atomically, after checking that the file would read back as the same."""
    text = render(settings)
    again = parse_settings(json.loads(text), settings.scope)
    if not again.ok:
        raise SettingsError(*_located(path, again.problems))
    try:
        _write_atomic(path, text)
    except OSError as exc:
        raise SettingsError(Problem(ErrorCode.INVALID_SETTINGS, f"{path}: cannot be saved ({exc.strerror or exc})"))\
            from None


def update(path: Path, scope: SettingsScope, change: Callable[[Settings], Settings]) -> Settings:
    """Read ``path`` again, apply ``change`` and save: what another window saved meanwhile is kept."""
    current = read(path, scope)
    if not current.ok:
        raise SettingsError(*current.problems)
    changed = change(current.value)
    write(path, changed)
    return changed


# ------------------------------------------------------------------ creating a workspace
def _source_name(folder: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9_-]+", "-", folder.lower()).strip("-_") or "addons"
    base = base[:56] if NAME.fullmatch(base[:56]) else "addons"
    name, n = base, 2
    while name in taken:
        name, n = f"{base}-{n}", n + 1
    return name


def detect_sources(root: Path) -> dict[str, SourceRoot]:
    """The folders of addons in a new workspace: the root itself, or its direct subfolders, that hold modules."""
    def holds_modules(folder: Path) -> bool:
        try:
            return any((child / "__manifest__.py").is_file() for child in folder.iterdir() if child.is_dir())
        except OSError:
            return False

    found: dict[str, SourceRoot] = {}
    if holds_modules(root):
        found["addons"] = SourceRoot("addons", ".")
    try:
        children = sorted(c for c in root.iterdir() if c.is_dir() and not c.name.startswith("."))
    except OSError:
        children = []
    for child in children:
        if holds_modules(child) and not (child / "__manifest__.py").is_file():
            name = _source_name(child.name, set(found))
            found[name] = SourceRoot(name, child.name)
    return found


def init_workspace(root: Path, name: str | None = None) -> Settings:
    """Create ``root/.turbodoo/settings.json``: the folder's name and the addon folders found in it. Never over a file."""
    root = root.expanduser().resolve()
    if not root.is_dir():
        raise SettingsError(Problem(ErrorCode.INVALID_SETTINGS, f"{root}: not a folder"))
    path = workspace_file(root)
    if path.exists():
        raise SettingsError(Problem(ErrorCode.INVALID_SETTINGS, f"{path}: a workspace is already here"))
    settings = Settings(W, name=(name or root.name).strip() or "workspace", sources=detect_sources(root))
    text = render(settings)
    if not parse_settings(json.loads(text), W).ok:
        raise SettingsError(Problem(ErrorCode.INVALID_SETTINGS, f"{path}: the workspace name is not valid"))
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "x", encoding="utf-8", newline="\n") as handle:  # exclusive: never over a file
            handle.write(text)
    except FileExistsError:
        raise SettingsError(Problem(ErrorCode.INVALID_SETTINGS, f"{path}: a workspace is already here")) from None
    return settings


# ------------------------------------------------------------------ one run
@dataclass(frozen=True)
class Opened:
    """The settings of one run: the two files, what each holds, and the combined ``Workspace``."""

    workspace: Workspace
    global_file: Path
    global_settings: Settings
    root: Path | None = None                 # the workspace folder, or None (global settings only)
    workspace_settings: Settings | None = None

    @property
    def workspace_file(self) -> Path | None:
        return workspace_file(self.root) if self.root is not None else None

    def file_of(self, scope: SettingsScope) -> Path | None:
        return self.global_file if scope is G else self.workspace_file

    def settings_of(self, scope: SettingsScope) -> Settings | None:
        return self.global_settings if scope is G else self.workspace_settings

    def resolve(self, path: str) -> Path:
        """A path of the workspace's settings (``/``, relative to its root, or absolute) on this machine."""
        return Path(SourceRoot("-", path).resolve(self.root or Path.cwd()))


def open_run(root: Path | None, overrides: Mapping[str, object] | None = None) -> Outcome[Opened]:
    """Read the global settings and, with a workspace folder, its settings; combine them for one run."""
    gpath = global_path()
    user = read(gpath, G)
    problems = list(user.problems)
    workspace = None
    if root is not None:
        root = root.expanduser().resolve()
        loaded = read(workspace_file(root), W)
        problems += loaded.problems
        workspace = loaded.value
    if problems:
        return Outcome.failure(*problems)
    combined = open_workspace(root if workspace is not None else None, workspace, user.value, overrides)
    if not combined.ok:
        return Outcome.failure(*combined.problems)
    return Outcome.success(Opened(combined.value, gpath, user.value, root if workspace is not None else None,
                                  workspace))


def trust(root: Path) -> Settings:
    """Trust the workspace at ``root``: its routes that run programs may run. Saved in the global settings only."""
    entry = root.expanduser().resolve().as_posix()

    def add(settings: Settings) -> Settings:
        if entry in settings.trusted_workspaces:
            return settings
        return replace(settings, trusted_workspaces=(*settings.trusted_workspaces, entry))

    return update(global_path(), G, add)


def save_instance(opened: Opened, instance: InstanceDef, scope: SettingsScope, *, previous: str | None = None) -> None:
    """Save ``instance`` in the scope the user chose; ``previous`` is the name it had (renamed, or moved between
    scopes). A name the other scope already uses is refused: the same name in both would mean two servers."""
    if scope is W and opened.root is None:
        raise SettingsError(Problem(ErrorCode.INVALID_SETTINGS, "no workspace is open: save the instance in your "
                                    "global settings, or create a workspace first", instance=instance.name))
    other = W if scope is G else G
    other_settings = opened.settings_of(other)
    if other_settings is not None and instance.name in other_settings.instances and instance.name != previous:
        raise SettingsError(Problem(ErrorCode.INVALID_SETTINGS, f"{instance.name} is already an instance of your "
                                    f"{other.value} settings: choose another name", instance=instance.name))
    old_scope = opened.workspace.defined_in.get(previous) if previous else None

    def put(settings: Settings) -> Settings:
        instances = {k: v for k, v in settings.instances.items() if k != previous}
        if instance.name in instances:
            raise SettingsError(Problem(ErrorCode.INVALID_SETTINGS, f"there is already an instance named "
                                        f"{instance.name}", instance=instance.name))
        instances[instance.name] = instance
        return replace(settings, instances=instances)

    update(opened.file_of(scope), scope, put)  # the new place first: a failure below leaves both, never neither
    if old_scope is not None and old_scope is not scope:
        remove_instance(opened, previous, old_scope)


def remove_instance(opened: Opened, name: str, scope: SettingsScope) -> None:
    def drop(settings: Settings) -> Settings:
        prefs = dict(settings.preferences)
        if prefs.get("default_instance") == name:
            del prefs["default_instance"]  # it would name nothing
        return replace(settings, instances={k: v for k, v in settings.instances.items() if k != name},
                       preferences=prefs)

    path = opened.file_of(scope)
    if path is None:
        raise SettingsError(Problem(ErrorCode.INVALID_SETTINGS, "no workspace is open", instance=name))
    update(path, scope, drop)


def save_python(root: Path, python: Mapping[str, object]) -> None:
    """The workspace's Python setup (Options > Python and Odoo): paths inside the workspace are saved relative."""
    root = root.resolve()

    def shown(value: object) -> str:
        path = Path(str(value)).expanduser()
        try:
            return path.resolve().relative_to(root).as_posix() or "."
        except ValueError:
            return path.as_posix()

    data: dict[str, object] = {}
    for key, value in python.items():
        if key == "addons":
            if value:
                data[key] = tuple(shown(v) for v in value)  # type: ignore[union-attr]
        elif value is not None:
            data[key] = shown(value)
    update(workspace_file(root), W, lambda settings: replace(settings, python=data))


# ------------------------------------------------------------------ what a run holds, for people and --json
def describe(opened: Opened) -> dict[str, object]:
    """What ``workspace show --json`` prints. Settings hold no secret, so nothing here is one either."""
    ws = opened.workspace
    sources = []
    for source in ws.sources.values():
        folder = opened.resolve(source.path)
        sources.append({"name": source.name, "path": source.path, "resolved": str(folder),
                        "portable": source.portable, "exists": folder.is_dir()})
    instances = []
    for name, instance in ws.instances.items():
        instances.append({
            "name": name, "defined_in": ws.defined_in[name].value, "label": instance.label,
            "database": instance.database, "sources": list(instance.sources),
            "routes": [{"name": r.name, "kind": r.kind.value, "endpoint": r.endpoint,
                        "credential": {k: v for k, v in (("provider", r.credential.provider.value),
                                                         ("account", r.credential.account),
                                                         ("variable", r.credential.variable)) if v is not None}}
                       for r in instance.routes]})
    python = dict(opened.workspace_settings.python) if opened.workspace_settings is not None else {}
    if "addons" in python:
        python["addons"] = list(python["addons"])  # type: ignore[call-overload]
    return {
        "workspace": None if opened.root is None else {
            "name": ws.name, "root": str(opened.root), "file": str(opened.workspace_file), "trusted": ws.trusted},
        "global_file": str(opened.global_file),
        "sources": sources,
        "instances": instances,
        "preferences": dict(ws.preferences),
        "python": python,
    }


def summary_lines(info: Mapping) -> list[str]:
    """``describe``'s result for people: the CLI prints it, Instances > Workspace shows it."""
    lines: list[str] = []
    ws = info["workspace"]
    if ws is None:
        lines += [_("No workspace here: turbodoo workspace init DIR creates one."), ""]
    else:
        trusted = _("yes") if ws["trusted"] else _("no (shell, docker and ssh routes are refused until it is "
                                                     "trusted)")
        lines += [_("Workspace {name}").format(name=ws["name"] or "-"),
                  "  " + _("folder:   {path}").format(path=ws["root"]),
                  "  " + _("settings: {path}").format(path=ws["file"]),
                  "  " + _("trusted:  {answer}").format(answer=trusted), ""]
        lines.append(_("Sources"))
        for source in info["sources"]:
            missing = "" if source["exists"] else "  " + _("(missing)")
            portable = "" if source["portable"] else "  " + _("(absolute: not portable)")
            lines.append(f"  {source['name']:<14} {source['path']}  → {source['resolved']}{missing}{portable}")
        if not info["sources"]:
            lines.append("  " + _("(none)"))
        lines.append("")
    lines.append(_("Instances"))
    for instance in info["instances"]:
        database = _("database {name}").format(name=instance["database"]) if instance["database"] else ""
        extra = " · ".join(x for x in (instance["label"], database) if x)
        lines.append(f"  {instance['name']:<14} {instance['defined_in']:<10} {extra}".rstrip())
        for route in instance["routes"]:
            credential = route["credential"]
            who = credential.get("account") or credential.get("variable")
            lines.append(f"    {route['name']:<12} {route['kind']:<12} {route['endpoint']}  "
                         + _("credential: {provider}").format(provider=credential["provider"])
                         + (f" ({who})" if who else ""))
        if not instance["routes"]:
            lines.append("    " + _("(no route yet)"))
    if not info["instances"]:
        lines.append("  " + _("(none)"))
    lines += ["", _("Preferences")] + [f"  {k}: {v}" for k, v in info["preferences"].items()]
    if info["python"]:
        lines += ["", _("Python and Odoo")]
        lines += [f"  {k}: {', '.join(v) if isinstance(v, list) else v}" for k, v in info["python"].items()]
    lines += ["", _("Global settings: {path}").format(path=info["global_file"])]
    return lines
