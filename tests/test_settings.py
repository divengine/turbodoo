# SPDX-License-Identifier: GPL-3.0-or-later
"""Workspace and global settings on disk (#10): found, read, validated, created and saved atomically, from the
command line and the interface; never a secret, never a setting silently ignored."""

from __future__ import annotations

import io
import json
import shutil
from pathlib import Path

import pytest

from helpers import ROOT, wait_for
from turbodoo.cli import main as cli
from turbodoo.core.instances import parse_instance
from turbodoo.core.problems import ErrorCode
from turbodoo.core.workspace import Settings, SettingsScope, dump_settings, parse_settings
from turbodoo.services import settings as store

EXAMPLES = ROOT / "docs" / "architecture" / "examples"
W, G = SettingsScope.WORKSPACE, SettingsScope.GLOBAL


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    return cli.main(list(argv), out=out, err=err), out.getvalue(), err.getvalue()


def workspace(tmp_path: Path, data: dict | None = None, name: str = "acme") -> Path:
    root = tmp_path / name
    (root / ".turbodoo").mkdir(parents=True)
    (root / ".turbodoo" / "settings.json").write_text(json.dumps(data or {"schema": 1, "workspace": {"name": name}}))
    return root


def messages(outcome) -> str:
    assert not outcome.ok and all(p.code is ErrorCode.INVALID_SETTINGS for p in outcome.problems)
    return " | ".join(p.message for p in outcome.problems)


# ---------------------------------------------------------------- the contract's mappings, both ways
def test_every_example_reads_back_as_itself_after_a_save():
    for path in EXAMPLES.rglob("*.json"):
        scope = G if path.name == "global-settings.json" else W
        settings = parse_settings(json.loads(path.read_text(encoding="utf-8")), scope).value
        again = parse_settings(json.loads(json.dumps(dump_settings(settings))), scope)
        assert again.ok and again.value == settings, path
        assert dump_settings(settings) == json.loads(path.read_text(encoding="utf-8")), path  # nothing reordered


def test_an_instance_of_every_kind_survives_the_round_trip():
    data = {"label": "all", "database": "db", "routes": [
        {"name": "api", "kind": "json2", "url": "http://odoo:8069", "insecure_http": True,
         "credential": {"provider": "env", "variable": "CI_KEY"}},
        {"name": "rpc", "kind": "legacy_rpc", "url": "https://erp.example.com", "credential": {"account": "bot"}},
        {"name": "box", "kind": "docker_exec", "container": "odoo-1", "odoo_bin": "/usr/bin/odoo"},
        {"name": "ssh", "kind": "ssh", "host": "h", "user": "odoo", "port": 2222, "odoo_bin": "/opt/odoo-bin"}]}
    instance = parse_instance("all", data).value
    from turbodoo.core.instances import dump_instance

    assert parse_instance("all", dump_instance(instance)).value == instance
    assert dump_instance(instance)["routes"][1]["credential"] == {"provider": "session", "account": "bot"}


def test_the_python_section_belongs_to_a_workspace_and_holds_paths():
    ok = parse_settings({"schema": 1, "python": {"interpreter": ".venv", "odoo": "/src/odoo",
                                                 "addons": ["addons", "../oca/web/"]}}, W)
    assert ok.ok and ok.value.python == {"interpreter": ".venv", "odoo": "/src/odoo",
                                         "addons": ("addons", "../oca/web")}
    assert "belongs to a workspace" in messages(parse_settings({"schema": 1, "python": {}}, G))
    assert "unknown Python setting: venv" in messages(parse_settings({"schema": 1, "python": {"venv": "x"}}, W))
    assert "with '/'" in messages(parse_settings({"schema": 1, "python": {"addons": ["a\\b"]}}, W))


# ---------------------------------------------------------------- reading
def test_settings_are_found_at_or_above_the_folder_and_never_assumed(tmp_path: Path):
    root = workspace(tmp_path)
    (root / "addons" / "library").mkdir(parents=True)
    assert store.find_workspace(root / "addons" / "library") == root.resolve()
    assert store.find_workspace(tmp_path) is None
    assert store.global_path().parent.parent == Path(__import__("os").environ["XDG_CONFIG_HOME"])


@pytest.mark.parametrize("text, words", [
    ('{"schema": 1,', "not valid JSON (line 1, column 14)"),
    ('{"schema": 1, "instances": {}, "instances": {}}', "a key appears twice in one object: instances"),
    ('{"schema": 1, "instancse": {}}', "unknown settings: instancse"),
    ('{"schema": 1, "instances": {"prod": {"routes": [{"name": "api", "kind": "json2", '
     '"url": "https://erp.example.com", "api_key": "s3cr3t-value"}]}}}', "secrets never go in settings"),
    ('[]', "settings are a JSON object"),
])
def test_a_file_that_is_wrong_says_where_and_why(tmp_path: Path, text: str, words: str):
    path = tmp_path / "settings.json"
    path.write_text(text)
    found = messages(store.read(path, G))
    assert words in found and str(path) in found and "s3cr3t-value" not in found


def test_a_missing_global_file_is_empty_a_missing_workspace_file_is_not(tmp_path: Path):
    assert store.read(tmp_path / "none.json", G).value == Settings(G)
    assert "workspace init" in messages(store.read(tmp_path / "none.json", W))
    (tmp_path / "bin.json").write_bytes(b"\xff\xfe{")
    assert "not UTF-8" in messages(store.read(tmp_path / "bin.json", G))


# ---------------------------------------------------------------- creating and saving
def test_init_finds_the_addon_folders_and_never_writes_over_a_workspace(tmp_path: Path):
    root = tmp_path / "My Project"
    for module in ("addons/library", "vendor/oca_web/web_x"):
        (root / module).mkdir(parents=True)
        (root / module / "__manifest__.py").write_text("{}")
    created = store.init_workspace(root)
    assert created.name == "My Project" and {s.path for s in created.sources.values()} == {"addons"}
    assert store.read(store.workspace_file(root), W).value == created
    with pytest.raises(store.SettingsError, match="already here"):
        store.init_workspace(root, "again")
    alone = tmp_path / "alone"
    (alone / "library").mkdir(parents=True)
    (alone / "library" / "__manifest__.py").write_text("{}")
    assert [s.path for s in store.init_workspace(alone).sources.values()] == ["."]


def test_a_save_is_atomic_validated_and_keeps_what_others_saved(tmp_path: Path):
    root = workspace(tmp_path)
    path = store.workspace_file(root)
    opened = store.open_run(root).value
    store.save_instance(opened, parse_instance("dev", {"database": "acme_dev"}).value, W)
    # another window saves meanwhile: the next save reads the file again and keeps it
    data = json.loads(path.read_text())
    data["preferences"] = {"language": "es"}
    path.write_text(json.dumps(data))
    store.save_instance(opened, parse_instance("test", {"database": "acme_test"}).value, W)
    saved = store.read(path, W).value
    assert set(saved.instances) == {"dev", "test"} and saved.preferences == {"language": "es"}
    assert [p.name for p in path.parent.iterdir()] == ["settings.json"]  # no temporary file left behind
    with pytest.raises(store.SettingsError, match="no source root named nope"):
        store.save_instance(opened, parse_instance("bad", {"sources": ["nope"]}).value, W)
    assert store.read(path, W).value == saved  # refused before anything was written


def test_an_instance_lives_in_one_scope_and_moves_explicitly(tmp_path: Path):
    root = workspace(tmp_path)
    staging = parse_instance("staging", {"database": "s"}).value
    store.save_instance(store.open_run(root).value, staging, G)
    opened = store.open_run(root).value
    assert opened.workspace.defined_in == {"staging": G}
    with pytest.raises(store.SettingsError, match="already an instance of your global settings"):
        store.save_instance(opened, staging, W)
    store.save_instance(opened, staging, W, previous="staging")  # moved: into the workspace, out of global
    opened = store.open_run(root).value
    assert opened.workspace.defined_in == {"staging": W} and not opened.global_settings.instances
    store.remove_instance(opened, "staging", W)
    assert store.open_run(root).value.workspace.instances == {}
    with pytest.raises(store.SettingsError, match="no workspace is open"):
        store.save_instance(store.open_run(None).value, staging, W)


def test_trust_is_saved_in_the_global_settings_and_survives_nothing_else(tmp_path: Path):
    root = workspace(tmp_path)
    assert not store.open_run(root).value.workspace.trusted
    store.trust(root)
    store.trust(root)
    assert store.read(store.global_path(), G).value.trusted_workspaces == (root.resolve().as_posix(),)
    assert store.open_run(root).value.workspace.trusted
    moved = tmp_path / "moved"
    shutil.move(root, moved)  # a moved copy is another folder: trusted again only by the user
    assert not store.open_run(moved).value.workspace.trusted


def test_a_moved_workspace_resolves_its_relative_paths_again(tmp_path: Path):
    root = workspace(tmp_path, {"schema": 1, "sources": {"custom": {"path": "addons"}}})
    (root / "addons").mkdir()
    store.save_python(root, {"interpreter": root / ".venv", "odoo": Path("/opt/odoo"), "enterprise": None,
                             "addons": (root / "addons",)})
    assert store.read(store.workspace_file(root), W).value.python == {
        "interpreter": ".venv", "odoo": "/opt/odoo", "addons": ("addons",)}
    moved = tmp_path / "elsewhere"
    shutil.move(root, moved)
    opened = store.open_run(moved).value
    assert opened.resolve("addons") == moved.resolve() / "addons"
    assert store.describe(opened)["sources"][0]["exists"]


# ---------------------------------------------------------------- the command line
def test_workspace_init_show_and_trust_from_the_command_line(tmp_path: Path):
    root = tmp_path / "acme"
    root.mkdir()
    code, out, _err = run("workspace", "init", str(root), "--name", "acme-dev")
    assert code == 0 and "acme-dev" in out
    assert run("workspace", "init", str(root))[0] == 1
    code, out, _err = run("workspace", "show", "--json", str(root))
    info = json.loads(out)
    assert code == 0 and info["workspace"]["name"] == "acme-dev" and not info["workspace"]["trusted"]
    assert run("workspace", "trust", str(root))[0] == 0
    code, out, _err = run("workspace", "show", str(root))
    assert code == 0 and "Workspace acme-dev" in out and "trusted:  yes" in out
    code, out, _err = run("workspace", "show", str(tmp_path / ".."))
    assert code == 0 and "No workspace here" in out
    assert run("workspace", "trust", str(tmp_path))[0] == 1


def test_workspace_show_reports_bad_settings_with_their_code(tmp_path: Path):
    root = workspace(tmp_path, {"schema": 1, "instances": {"prod": {"password": "s3cr3t-value"}}})
    code, out, err = run("workspace", "show", "--json", str(root))
    assert code == 1 and json.loads(out)["problems"][0]["code"] == "invalid_settings"
    assert "invalid_settings" in err and "s3cr3t-value" not in out + err


def test_the_tui_needs_an_existing_workspace(tmp_path: Path):
    code, _out, err = run("tui", "--workspace", str(tmp_path))
    assert code == cli.EXIT_USAGE and "workspace init" in err


# ---------------------------------------------------------------- the interface
@pytest.mark.timeout(60)
async def test_instances_workspace_shows_it_creates_it_and_keeps_the_python_setup(tmp_path: Path):
    from textual_vision.constants import Command

    from turbodoo.services.lsp import PythonSetup
    from turbodoo.tui.app import TurbodooApp
    from turbodoo.tui.workspace import CM_WORKSPACE, CM_WS_CREATE, WorkspaceDialog

    folder = (tmp_path / "acme").resolve()
    (folder / "addons" / "library").mkdir(parents=True)
    (folder / "addons" / "library" / "__manifest__.py").write_text("{}")
    app = TurbodooApp(folder)
    async with app.run_test(size=(120, 40)) as pilot:
        await wait_for(pilot, lambda: app.explorer() is not None, what="the Explorer")
        assert app.opened is not None and app.opened.root is None  # no workspace yet: global settings only
        app.run_command(CM_WORKSPACE)
        await wait_for(pilot, lambda: isinstance(getattr(app.screen, "dialog", None), WorkspaceDialog)
                       and app.screen.dialog.is_mounted, what="the workspace dialog")
        assert "No workspace here" in app.screen.dialog.text and app.screen.dialog.can_create
        app.screen.dialog.end_modal(CM_WS_CREATE)
        await wait_for(pilot, lambda: app.opened is not None and app.opened.root == folder, what="the workspace")
        assert app.opened.workspace.name == "acme" and set(app.opened.workspace.sources) == {"addons"}
        app.python_setup_saved(PythonSetup(folder / ".venv", None, None, (folder / "addons",)))
        assert store.read(store.workspace_file(folder), W).value.python == {"interpreter": ".venv",
                                                                            "addons": ("addons",)}
        app.run_command(CM_WORKSPACE)
        await wait_for(pilot, lambda: isinstance(getattr(app.screen, "dialog", None), WorkspaceDialog)
                       and app.screen.dialog.is_mounted, what="the workspace dialog again")
        assert "Workspace acme" in app.screen.dialog.text and app.screen.dialog.can_trust
        app.screen.dialog.end_modal(Command.OK)

    again = TurbodooApp(folder / "addons")  # a folder inside it: the same workspace, its Python setup
    async with again.run_test(size=(120, 40)) as pilot:
        await wait_for(pilot, lambda: again.opened is not None, what="the workspace")
        assert again.opened.root == folder and again.python_setup.interpreter == folder / ".venv"
    given = TurbodooApp(folder, python=PythonSetup(Path("/usr/bin/python3")))  # the command line wins
    async with given.run_test(size=(120, 40)) as pilot:
        await wait_for(pilot, lambda: given.opened is not None, what="the workspace")
        assert given.python_setup.interpreter == Path("/usr/bin/python3")
