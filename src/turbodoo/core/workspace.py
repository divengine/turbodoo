# SPDX-License-Identifier: GPL-3.0-or-later
"""Workspaces and settings: what the user opened, and the non-secret configuration it brings.

A **workspace** is a directory the user chooses (or creates). Its settings
are ``<root>/.turbodoo/settings.json``; its paths are relative to ``<root>``.
**Global settings** belong to the user, outside any workspace
(``$XDG_CONFIG_HOME/turbodoo/settings.json``, or the platform's equivalent).

This module validates and combines settings that were already read as
mappings, and turns validated settings back into mappings (``dump_settings``).
It reads no file, resolves no symbolic link and writes nothing: reading and
saving the files is ``turbodoo.services.settings`` (docs/architecture/targets-and-capabilities.md, 3).
"""

from __future__ import annotations

import enum
import posixpath
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import PurePath, PurePosixPath, PureWindowsPath

from turbodoo.core.instances import NAME, NAME_RULE, SECRET_KEYS, InstanceDef, dump_instance, parse_instance, secret_keys
from turbodoo.core.problems import ErrorCode, Outcome, Problem

SCHEMA = 1  # the settings schema this Turbodoo reads and writes
SETTINGS_DIR = ".turbodoo"
SETTINGS_FILE = "settings.json"


class SettingsScope(enum.Enum):
    """Where a setting comes from, lowest precedence first (for preferences; see ``open_workspace``)."""

    DEFAULTS = "defaults"
    GLOBAL = "global"
    WORKSPACE = "workspace"
    COMMAND = "command"


TOP_KEYS = {
    SettingsScope.GLOBAL: frozenset({"schema", "preferences", "instances", "trusted_workspaces"}),
    SettingsScope.WORKSPACE: frozenset({"schema", "workspace", "preferences", "sources", "instances", "python"}),
}
PREFERENCES = {"language": str, "default_instance": str}
# The workspace's Python and Odoo source, for the language server and the debugger (Options > Python and
# Odoo): paths only, relative to the workspace or absolute; "addons" is a list.
PYTHON_KEYS = ("interpreter", "odoo", "enterprise", "addons")
DEFAULT_PREFERENCES: Mapping[str, object] = {"language": "en"}


def settings_path(root: PurePath) -> PurePath:
    return root / SETTINGS_DIR / SETTINGS_FILE


@dataclass(frozen=True)
class SourceRoot:
    """A folder of addon sources in a workspace: a development resource, not an Odoo instance."""

    name: str
    path: str  # as written, with '/', normalised: relative to the workspace root unless absolute

    @property
    def portable(self) -> bool:
        """A relative path still points to the right place when the workspace is moved or copied."""
        return not _is_absolute(self.path)

    def resolve(self, root: PurePath) -> PurePath:
        """The folder for a workspace at ``root``, lexically: nothing is read from disk."""
        if not self.portable:
            return type(root)(self.path)
        return root.joinpath(*PurePosixPath(self.path).parts)


@dataclass(frozen=True)
class Settings:
    """One settings file, validated. Nothing in it is secret."""

    scope: SettingsScope
    name: str | None = None                                   # the workspace's name (workspace scope)
    preferences: Mapping[str, object] = field(default_factory=dict)
    sources: Mapping[str, SourceRoot] = field(default_factory=dict)
    instances: Mapping[str, InstanceDef] = field(default_factory=dict)
    trusted_workspaces: tuple[str, ...] = ()                  # global scope only
    python: Mapping[str, object] = field(default_factory=dict)  # workspace scope only: PYTHON_KEYS


def _is_absolute(path: str) -> bool:
    return PurePosixPath(path).is_absolute() or bool(PureWindowsPath(path).drive)


def _path(raw: object) -> tuple[str | None, str | None]:
    if not isinstance(raw, str) or not raw.strip():
        return None, "a path is a non-empty text"
    if "\\" in raw:
        return None, "write paths with '/', on every platform, so the settings stay portable"
    if raw.startswith("~"):
        return None, "'~' is not expanded: use a path relative to the workspace, or an absolute path"
    if PureWindowsPath(raw).drive:
        return raw, None
    return posixpath.normpath(raw), None


def parse_settings(data: object, scope: SettingsScope) -> Outcome[Settings]:
    """A settings file's content (already parsed JSON). Every problem is reported at once."""
    if scope not in TOP_KEYS:
        raise ValueError(f"{scope} is not stored in a file")
    problems: list[Problem] = []

    def bad(setting: str, message: str) -> None:
        problems.append(Problem(ErrorCode.INVALID_SETTINGS, message, setting=setting))

    if not isinstance(data, Mapping):
        bad("", "settings are a JSON object")
        return Outcome.failure(*problems)
    schema = data.get("schema")
    if schema is None:
        bad("schema", f"settings name their schema version: \"schema\": {SCHEMA}")
    elif not isinstance(schema, int) or isinstance(schema, bool) or schema < 1:
        bad("schema", "schema is a whole number from 1")
    elif schema > SCHEMA:
        bad("schema", f"these settings were written by a newer Turbodoo (schema {schema}); "
            f"this one reads schema {SCHEMA} and changes nothing in them")
        return Outcome.failure(*problems)  # a newer schema may mean anything: nothing else is judged

    secrets = [s for s in secret_keys(data, "") if not s.startswith("instances.")]
    if secrets:
        bad(secrets[0], f"secrets never go in settings ({', '.join(secrets)})")
    if scope is SettingsScope.WORKSPACE and "trusted_workspaces" in data:
        bad("trusted_workspaces", "whether a workspace is trusted is decided in your global settings, "
            "never by the workspace itself")
    if scope is SettingsScope.GLOBAL and "sources" in data:
        bad("sources", "source roots belong to a workspace: their paths are relative to its folder")
    if scope is SettingsScope.GLOBAL and "python" in data:
        bad("python", "the Python setup belongs to a workspace: its paths are relative to its folder")
    unknown = sorted(str(k) for k in data if k not in TOP_KEYS[scope] | {"trusted_workspaces", "sources", "python"}
                     and str(k).lower() not in SECRET_KEYS)
    if unknown:
        bad("", f"unknown settings: {', '.join(unknown)}")

    name = None
    workspace = data.get("workspace", {})
    if scope is SettingsScope.WORKSPACE:
        if not isinstance(workspace, Mapping) or set(workspace) - {"name"}:
            bad("workspace", 'workspace is {"name": "..."}')
        elif workspace.get("name") is not None:
            name = workspace["name"]
            if not isinstance(name, str) or not name.strip():
                bad("workspace.name", "the workspace's name is a non-empty text")
                name = None

    preferences: dict[str, object] = {}
    raw_preferences = data.get("preferences", {})
    if not isinstance(raw_preferences, Mapping):
        bad("preferences", "preferences are a mapping")
    else:
        for key, value in raw_preferences.items():
            if key not in PREFERENCES:
                bad(f"preferences.{key}", f"unknown preference: {key}")
            elif not isinstance(value, PREFERENCES[key]):
                bad(f"preferences.{key}", f"{key} is a {PREFERENCES[key].__name__}")
            else:
                preferences[key] = value

    sources: dict[str, SourceRoot] = {}
    raw_sources = data.get("sources", {}) if scope is SettingsScope.WORKSPACE else {}
    if not isinstance(raw_sources, Mapping):
        bad("sources", "sources are a mapping of names to {\"path\": ...}")
        raw_sources = {}
    for source_name, entry in raw_sources.items():
        where = f"sources.{source_name}"
        if not NAME.fullmatch(str(source_name)):
            bad(where, f"a source name is {NAME_RULE}")
            continue
        if not isinstance(entry, Mapping) or set(entry) != {"path"}:
            bad(where, 'a source is {"path": "relative/folder"}')
            continue
        path, message = _path(entry["path"])
        if message:
            bad(f"{where}.path", message)
        else:
            sources[source_name] = SourceRoot(source_name, path)

    instances: dict[str, InstanceDef] = {}
    raw_instances = data.get("instances", {})
    if not isinstance(raw_instances, Mapping):
        bad("instances", "instances are a mapping of names to instance settings")
        raw_instances = {}
    for instance_name, entry in raw_instances.items():
        outcome = parse_instance(str(instance_name), entry)
        if outcome.ok:
            instances[str(instance_name)] = outcome.value
        else:
            problems.extend(outcome.problems)
    for instance in instances.values():
        missing = [s for s in instance.sources if s not in sources]
        if missing and scope is SettingsScope.WORKSPACE:
            bad(f"instances.{instance.name}.sources", f"no source root named {', '.join(missing)}")
        if instance.sources and scope is SettingsScope.GLOBAL:
            bad(f"instances.{instance.name}.sources", "an instance in global settings cannot name a workspace's "
                "source roots")

    trusted: list[str] = []
    raw_trusted = data.get("trusted_workspaces", []) if scope is SettingsScope.GLOBAL else []
    if not isinstance(raw_trusted, list):
        bad("trusted_workspaces", "trusted_workspaces is a list of absolute folders")
        raw_trusted = []
    for index, entry in enumerate(raw_trusted):
        path, message = _path(entry)
        if message or not _is_absolute(path):
            bad(f"trusted_workspaces[{index}]", message or "a trusted workspace is an absolute folder")
        else:
            trusted.append(path)

    python: dict[str, object] = {}
    raw_python = data.get("python", {}) if scope is SettingsScope.WORKSPACE else {}
    if not isinstance(raw_python, Mapping):
        bad("python", 'python is {"interpreter": ".venv", "odoo": "...", "enterprise": "...", "addons": [...]}')
        raw_python = {}
    for key, value in raw_python.items():
        where = f"python.{key}"
        if key not in PYTHON_KEYS:
            bad(where, f"unknown Python setting: {key} (one of: {', '.join(PYTHON_KEYS)})")
        elif key == "addons":
            if not isinstance(value, list):
                bad(where, "addons is a list of folders")
                continue
            folders = []
            for index, entry in enumerate(value):
                path, message = _path(entry)
                if message:
                    bad(f"{where}[{index}]", message)
                else:
                    folders.append(path)
            python[key] = tuple(folders)
        else:
            path, message = _path(value)
            if message:
                bad(where, message)
            else:
                python[key] = path

    if problems:
        return Outcome.failure(*problems)
    return Outcome.success(Settings(scope, name, preferences, sources, instances, tuple(trusted), python))


def dump_settings(settings: Settings) -> dict[str, object]:
    """The mapping a settings file holds for ``settings``: ``parse_settings`` reads it back as the same settings.

    Keys come in a fixed order and empty sections are left out, so saving
    what was read changes nothing a person would notice in a diff.
    """
    data: dict[str, object] = {"schema": SCHEMA}
    if settings.scope is SettingsScope.WORKSPACE and settings.name is not None:
        data["workspace"] = {"name": settings.name}
    if settings.preferences:
        data["preferences"] = dict(settings.preferences)
    if settings.scope is SettingsScope.GLOBAL and settings.trusted_workspaces:
        data["trusted_workspaces"] = list(settings.trusted_workspaces)
    if settings.scope is SettingsScope.WORKSPACE and settings.python:
        python = {}
        for key in PYTHON_KEYS:
            value = settings.python.get(key)
            if value:
                python[key] = list(value) if key == "addons" else value
        if python:
            data["python"] = python
    if settings.scope is SettingsScope.WORKSPACE and settings.sources:
        data["sources"] = {name: {"path": source.path} for name, source in settings.sources.items()}
    if settings.instances:
        data["instances"] = {name: dump_instance(instance) for name, instance in settings.instances.items()}
    return data


@dataclass(frozen=True)
class Workspace:
    """What the user opened: a workspace folder, or none (global settings only). Built per run, in memory."""

    root: PurePath | None
    name: str | None
    sources: Mapping[str, SourceRoot]
    instances: Mapping[str, InstanceDef]
    preferences: Mapping[str, object]
    defined_in: Mapping[str, SettingsScope]  # where each instance was defined
    trusted: bool                            # may routes that run programs be used (EXECUTING_ROUTES)?


def open_workspace(root: PurePath | None, workspace: Settings | None, user: Settings | None = None,
                   overrides: Mapping[str, object] | None = None) -> Outcome[Workspace]:
    """Combine the settings of one run.

    - Preferences: defaults, then global, then workspace, then the command's overrides; the last one wins.
    - Instances: the union of global and workspace. The same name in both is an error, never a merge or a
      silent choice: "staging" must not quietly mean another server than the user expects.
    - Sources: from the workspace only.
    - Trust: the workspace is trusted only when the user's global settings list its root.
    - Credentials and trust are never combined across scopes: each route keeps its own credential reference.
    """
    if (root is None) != (workspace is None):
        raise ValueError("a workspace has both a root and its settings, or neither")
    problems: list[Problem] = []
    preferences = dict(DEFAULT_PREFERENCES)
    instances: dict[str, InstanceDef] = {}
    defined_in: dict[str, SettingsScope] = {}
    for settings in (user, workspace):
        if settings is None:
            continue
        preferences.update(settings.preferences)
        for name, instance in settings.instances.items():
            if name in instances:
                problems.append(Problem(
                    ErrorCode.INVALID_SETTINGS, f"instance {name} is defined in both global and workspace "
                    "settings: rename one of them", instance=name, setting=f"instances.{name}"))
                continue
            instances[name] = instance
            defined_in[name] = settings.scope
    for key, value in (overrides or {}).items():
        if key not in PREFERENCES or not isinstance(value, PREFERENCES[key]):
            problems.append(Problem(ErrorCode.INVALID_SETTINGS, f"unknown or invalid override: {key}", setting=key))
        else:
            preferences[key] = value
    default = preferences.get("default_instance")
    if default is not None and default not in instances:
        problems.append(Problem(ErrorCode.INVALID_SETTINGS, f"default_instance names no instance: {default}",
                                setting="preferences.default_instance"))
    trusted = root is not None and user is not None and any(
        type(root)(t) == root for t in user.trusted_workspaces)
    if problems:
        return Outcome.failure(*problems)
    return Outcome.success(Workspace(root, workspace.name if workspace else None,
                                     dict(workspace.sources) if workspace else {}, instances, preferences,
                                     defined_in, trusted))
