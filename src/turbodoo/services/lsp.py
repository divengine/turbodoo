# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/lsp/client.py (LspSession, ServerDiagnostic, Location, uri_of,
# diagnostics_in, temp_root, _alive, _alive_windows, server_temp_dir) and src/divide/lsp/__init__.py
# (ServerSpec, find_command), ecad7e0b70df57a09eba89454430cb8191ffa5a5;
# changes: Python's servers (basedpyright, pyright) instead of PHP's; the server's settings come from the
# Python environment and the Odoo source roots (PythonSetup) and answer workspace/configuration; adds
# references; no PHAR handling; Turbodoo's own temp directory.
"""A Python language server for the open folder: basedpyright (or pyright), on pygls's client.

``PythonSetup`` is what the developer configures: the interpreter (or its
virtual environment), the Odoo Community checkout, the Enterprise addons and
any number of custom addon folders. They become the server's settings: the
interpreter's ``site-packages`` and the source roots are where it resolves
imports, so ``from odoo import models`` leads into the configured Odoo
source. No database, no Odoo server and no connection are needed.

``LspSession`` starts the server, says hello (initialize), keeps it informed
of the documents open in the editor (open, change, save, close: the whole
text each time) and asks it for completions, hovers, signatures, definitions
and references. What the server publishes on its own (diagnostics) goes to a
callback. The server never prompts: its questions are answered as dismissed.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from lsprotocol import types
from pygls.lsp.client import BaseLanguageClient
from pygls.uris import from_fs_path, to_fs_path
from turboframe import process as children

from turbodoo import __version__
from turbodoo.core.lsp import line_starts, to_offset, to_position

logging.getLogger("pygls").setLevel(logging.CRITICAL)  # the servers' quirks are not Turbodoo's errors

INSTALL = ("basedpyright, the Python language server, is not installed.\n"
           "With Turbodoo:  pip install \"turbodoo[python]\"\n"
           "   or:  uv tool install \"turbodoo[python]\"\n"
           "In the project's environment:  pip install basedpyright\n"
           "Any basedpyright-langserver or pyright-langserver on the PATH works too.")


@dataclass(frozen=True)
class ServerSpec:
    name: str
    command: tuple[str, ...]  # program and arguments; the program is looked for
    section: str  # the server's own settings section
    url: str = ""


SERVERS: tuple[ServerSpec, ...] = (
    ServerSpec("basedpyright", ("basedpyright-langserver", "--stdio"), "basedpyright",
               url="https://docs.basedpyright.com"),
    ServerSpec("pyright", ("pyright-langserver", "--stdio"), "pyright", url="https://microsoft.github.io/pyright"),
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


def section_of(settings: dict, section: str | None):
    value = settings
    for part in (section or "").split("."):
        if not part:
            continue
        value = value.get(part) if isinstance(value, dict) else None
        if value is None:
            return None
    return value


# ------------------------------------------------------------------ answers
@dataclass
class ServerDiagnostic:
    start: int
    end: int
    severity: str  # "error" | "warning"
    message: str
    line: int = 0  # 0-based, where it starts
    column: int = 0


@dataclass
class Location:
    path: Path
    line: int
    character: int  # UTF-16, as the protocol says; converted when the file is read
    end_line: int = -1
    end_character: int = 0


def uri_of(path: Path) -> str:
    return from_fs_path(str(path)) or path.as_uri()


def _real(path: Path) -> Path:
    """A place in the ``odoo_tree`` is the file it links to."""
    try:
        return path.resolve()
    except OSError:
        return path


def _locations(result) -> list[Location]:
    if result is None:
        return []
    items = result if isinstance(result, (list, tuple)) else [result]
    found: list[Location] = []
    for item in items:
        uri = getattr(item, "uri", None) or getattr(item, "target_uri", None)
        rng = getattr(item, "target_selection_range", None) or getattr(item, "range", None)
        fs = to_fs_path(uri) if uri else None
        if fs and rng is not None:
            found.append(Location(_real(Path(fs)), rng.start.line, rng.start.character, rng.end.line, rng.end.character))
    return found


class LspSession:
    """A running language server (``start``), its documents and its answers."""

    def __init__(self, server: ServerSpec, command: list[str], root: Path, setup: PythonSetup,
                 on_diagnostics: Callable[[Path, list[types.Diagnostic]], None] | None = None,
                 on_message: Callable[[str], None] | None = None,
                 on_progress: Callable[[str, str | None, int | None], None] | None = None) -> None:
        self.server = server
        self.command = command
        self.root = root
        self.setup = setup
        self.on_diagnostics = on_diagnostics
        self.on_message = on_message
        self.on_progress = on_progress  # (token, title or None when it ends, percentage if the server gives one)
        self.working: dict[str, str] = {}  # progress token -> title, while the server works
        self.client = BaseLanguageClient("turbodoo", __version__)
        self.capabilities: types.ServerCapabilities | None = None
        self.versions: dict[Path, int] = {}
        self.texts: dict[Path, str] = {}
        self.ready = False
        self.stopped = False  # stop() was called: a start still under way ends the server it made
        self.failed: str | None = None
        self.temp: Path | None = None
        self.odoo_tree: Path | None = None
        self.stderr: list[str] = []
        self._register()

    # ------------------------------------------------------------ lifecycle
    def _register(self) -> None:
        client = self.client

        @client.feature(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)
        def _diagnostics(params: types.PublishDiagnosticsParams) -> None:
            path = to_fs_path(params.uri)
            if path and self.on_diagnostics is not None:
                self.on_diagnostics(Path(path), list(params.diagnostics))

        @client.feature(types.WINDOW_SHOW_MESSAGE)
        def _show(params: types.ShowMessageParams) -> None:
            if self.on_message is not None and params.type in (types.MessageType.Error, types.MessageType.Warning):
                self.on_message(params.message)

        @client.feature(types.WINDOW_LOG_MESSAGE)
        def _log(params: types.LogMessageParams) -> None:
            pass

        @client.feature(types.WORKSPACE_CONFIGURATION)
        def _configuration(params: types.ConfigurationParams):
            settings = self.setup.settings(self.server, self.odoo_tree)
            return [section_of(settings, item.section) for item in params.items]

        @client.feature(types.WINDOW_WORK_DONE_PROGRESS_CREATE)
        def _progress_create(params: types.WorkDoneProgressCreateParams) -> None:
            return None

        @client.feature(types.PROGRESS)
        def _progress(params: types.ProgressParams) -> None:
            token, value = str(params.token), params.value
            kind = value.get("kind") if isinstance(value, dict) else getattr(value, "kind", None)
            title = value.get("title") if isinstance(value, dict) else getattr(value, "title", None)
            percentage = value.get("percentage") if isinstance(value, dict) else getattr(value, "percentage", None)
            percentage = int(percentage) if isinstance(percentage, (int, float)) else None
            if kind == "begin":
                self.working[token] = title or self.server.name
                if self.on_progress is not None:
                    self.on_progress(token, self.working[token], percentage)
            elif kind == "report" and token in self.working:
                if self.on_progress is not None:
                    self.on_progress(token, self.working[token], percentage)
            elif kind == "end" and self.working.pop(token, None) is not None:
                if self.on_progress is not None:
                    self.on_progress(token, None, None)

        @client.feature(types.CLIENT_REGISTER_CAPABILITY)
        def _register_capability(params: types.RegistrationParams) -> None:
            return None

        @client.feature(types.CLIENT_UNREGISTER_CAPABILITY)
        def _unregister_capability(params: types.UnregistrationParams) -> None:
            return None

        @client.feature(types.WORKSPACE_WORKSPACE_FOLDERS)
        def _folders(params: None):
            return [types.WorkspaceFolder(uri=uri_of(self.root), name=self.root.name or str(self.root))]

        @client.feature(types.WINDOW_SHOW_MESSAGE_REQUEST)
        def _ask(params: types.ShowMessageRequestParams) -> None:
            return None  # Turbodoo does not answer the server's questions: as if dismissed

    async def start(self, timeout: float = 60.0) -> bool:
        """Start the server and initialize it; False (and ``failed``) when it does not answer. Cancelled (the
        worker that started it ends with Turbodoo), the server it made is ended, its own children too."""
        try:
            return await self._start(timeout)
        except asyncio.CancelledError:
            process = self.client._server
            if process is not None:
                children.kill(process)
                children.kill_group(process)
            raise

    async def _start(self, timeout: float) -> bool:
        self.temp = server_temp_dir()
        self.odoo_tree = odoo_tree(self.setup, self.temp)
        env = {**os.environ, "TMPDIR": str(self.temp), "TEMP": str(self.temp), "TMP": str(self.temp)}
        try:
            await self.client.start_io(*self.command, cwd=str(self.root), env=env, **children.options(group=True))
            children.track(self.client._server)
        except OSError as exc:
            self.failed = f"cannot start {self.command[0]}: {exc.strerror or exc}"
            return False
        if self.stopped:  # stop() came while the process was being created: it found nothing to stop then
            await self.stop()
            return False
        process = self.client._server
        if process is not None and process.stderr is not None:
            self.client._async_tasks.append(asyncio.create_task(self._drain(process.stderr)))
        params = types.InitializeParams(
            process_id=os.getpid(),
            root_uri=uri_of(self.root),
            root_path=str(self.root),
            workspace_folders=[types.WorkspaceFolder(uri=uri_of(self.root), name=self.root.name or str(self.root))],
            client_info=types.ClientInfo(name="turbodoo", version=__version__),
            capabilities=types.ClientCapabilities(
                general=types.GeneralClientCapabilities(position_encodings=[types.PositionEncodingKind.Utf16]),
                workspace=types.WorkspaceClientCapabilities(workspace_folders=True, configuration=True),
                window=types.WindowClientCapabilities(work_done_progress=True),
                text_document=types.TextDocumentClientCapabilities(
                    synchronization=types.TextDocumentSyncClientCapabilities(did_save=True),
                    completion=types.CompletionClientCapabilities(
                        completion_item=types.ClientCompletionItemOptions(
                            snippet_support=True,
                            documentation_format=[types.MarkupKind.PlainText, types.MarkupKind.Markdown],
                        ),
                    ),
                    hover=types.HoverClientCapabilities(content_format=[types.MarkupKind.PlainText,
                                                                        types.MarkupKind.Markdown]),
                    signature_help=types.SignatureHelpClientCapabilities(
                        signature_information=types.ClientSignatureInformationOptions(
                            documentation_format=[types.MarkupKind.PlainText, types.MarkupKind.Markdown],
                            parameter_information=types.ClientSignatureParameterInformationOptions(
                                label_offset_support=True),
                        ),
                    ),
                    definition=types.DefinitionClientCapabilities(link_support=False),
                    references=types.ReferenceClientCapabilities(),
                    publish_diagnostics=types.PublishDiagnosticsClientCapabilities(),
                ),
            ),
        )
        try:
            result = await asyncio.wait_for(self.client.initialize_async(params), timeout)
        except Exception as exc:  # noqa: BLE001 - timeout, the server died, a protocol error
            self.failed = self._why(exc)
            await self.stop()
            return False
        self.capabilities = result.capabilities
        self.client.initialized(types.InitializedParams())
        self.client.workspace_did_change_configuration(types.DidChangeConfigurationParams(settings=None))
        self.ready = True
        return True

    def _why(self, exc: Exception) -> str:
        detail = self.stderr[-1].strip() if self.stderr else ""
        if isinstance(exc, asyncio.TimeoutError):
            return f"{self.server.name} did not answer" + (f": {detail}" if detail else "")
        return f"{self.server.name}: {detail or exc}"

    async def _drain(self, stream: asyncio.StreamReader) -> None:
        """Read the server's stderr (a full pipe would stop it); keep the last lines."""
        while True:
            line = await stream.readline()
            if not line:
                return
            self.stderr.append(line.decode("utf-8", "replace"))
            del self.stderr[:-20]

    @property
    def running(self) -> bool:
        process = self.client._server
        return self.ready and process is not None and process.returncode is None

    async def stop(self) -> None:
        """Shut the server down politely, then make sure it is gone. Called while ``start`` runs, it also makes
        ``start`` end the server as soon as its process exists."""
        self.stopped = True
        process = self.client._server
        if self.ready and process is not None and process.returncode is None:
            try:
                await asyncio.wait_for(self.client.shutdown_async(None), 3)
                self.client.exit(None)
            except Exception:  # noqa: BLE001 - it is going away anyway
                pass
        self.ready = False
        if process is not None and process.returncode is None:
            try:
                await asyncio.wait_for(process.wait(), 2)
            except asyncio.TimeoutError:
                children.kill(process)
        if process is not None:
            children.kill_group(process)  # the server's own children (node), if they outlived it
        try:
            await asyncio.wait_for(self.client.stop(), 2)
        except Exception:  # noqa: BLE001
            pass
        if self.temp is not None:
            shutil.rmtree(self.temp, ignore_errors=True)
            self.temp = None

    # ------------------------------------------------------------ documents
    def open(self, path: Path, text: str, language: str = "python") -> None:
        if not self.running:
            return
        if path in self.versions:
            self.change(path, text)
            return
        self.versions[path] = 1
        self.texts[path] = text
        self.client.text_document_did_open(types.DidOpenTextDocumentParams(
            text_document=types.TextDocumentItem(uri=uri_of(path), language_id=language, version=1, text=text)))

    def change(self, path: Path, text: str) -> None:
        if not self.running or path not in self.versions or self.texts.get(path) == text:
            return
        self.versions[path] += 1
        self.texts[path] = text
        self.client.text_document_did_change(types.DidChangeTextDocumentParams(
            text_document=types.VersionedTextDocumentIdentifier(uri=uri_of(path), version=self.versions[path]),
            content_changes=[types.TextDocumentContentChangeWholeDocument(text=text)]))

    def save(self, path: Path) -> None:
        if self.running and path in self.versions:
            self.client.text_document_did_save(types.DidSaveTextDocumentParams(
                text_document=types.TextDocumentIdentifier(uri=uri_of(path)), text=self.texts.get(path)))

    def close(self, path: Path) -> None:
        if self.running and self.versions.pop(path, None) is not None:
            self.texts.pop(path, None)
            self.client.text_document_did_close(types.DidCloseTextDocumentParams(
                text_document=types.TextDocumentIdentifier(uri=uri_of(path))))

    # ------------------------------------------------------------ questions
    def _where(self, path: Path, offset: int) -> types.TextDocumentPositionParams:
        line, character = to_position(self.texts.get(path, ""), offset)
        return types.TextDocumentPositionParams(
            text_document=types.TextDocumentIdentifier(uri=uri_of(path)),
            position=types.Position(line=line, character=character))

    async def completion(self, path: Path, offset: int, trigger: str | None = None,
                         timeout: float = 10.0) -> tuple[list[types.CompletionItem], bool]:
        """``(items, incomplete)`` at ``offset`` of the document as last sent."""
        if not self.running or path not in self.versions:
            return [], False
        where = self._where(path, offset)
        context = (types.CompletionContext(trigger_kind=types.CompletionTriggerKind.TriggerCharacter,
                                           trigger_character=trigger)
                   if trigger else types.CompletionContext(trigger_kind=types.CompletionTriggerKind.Invoked))
        params = types.CompletionParams(text_document=where.text_document, position=where.position, context=context)
        try:
            result = await asyncio.wait_for(self.client.text_document_completion_async(params), timeout)
        except Exception:  # noqa: BLE001 - no answer is no completion
            return [], False
        if result is None:
            return [], False
        if isinstance(result, types.CompletionList):
            return list(result.items), bool(result.is_incomplete)
        return list(result), False

    async def hover(self, path: Path, offset: int, timeout: float = 10.0) -> types.Hover | None:
        if not self.running or path not in self.versions:
            return None
        where = self._where(path, offset)
        try:
            return await asyncio.wait_for(self.client.text_document_hover_async(
                types.HoverParams(text_document=where.text_document, position=where.position)), timeout)
        except Exception:  # noqa: BLE001
            return None

    async def definition(self, path: Path, offset: int, timeout: float = 15.0) -> list[Location]:
        if not self.running or path not in self.versions:
            return []
        where = self._where(path, offset)
        try:
            result = await asyncio.wait_for(self.client.text_document_definition_async(
                types.DefinitionParams(text_document=where.text_document, position=where.position)), timeout)
        except Exception:  # noqa: BLE001
            return []
        return _locations(result)

    async def references(self, path: Path, offset: int, timeout: float = 60.0) -> list[Location] | None:
        """Every use of the symbol at ``offset``, its declaration included; None when the server did not
        answer in time."""
        if not self.running or path not in self.versions:
            return []
        where = self._where(path, offset)
        try:
            result = await asyncio.wait_for(self.client.text_document_references_async(
                types.ReferenceParams(text_document=where.text_document, position=where.position,
                                      context=types.ReferenceContext(include_declaration=True))), timeout)
        except asyncio.TimeoutError:
            return None
        except Exception:  # noqa: BLE001
            return []
        return _locations(result)

    async def signature(self, path: Path, offset: int, timeout: float = 5.0) -> types.SignatureHelp | None:
        """The signature of the call the cursor is in (None: not in a call)."""
        if not self.running or path not in self.versions or not (
                self.capabilities and self.capabilities.signature_help_provider):
            return None
        where = self._where(path, offset)
        try:
            return await asyncio.wait_for(self.client.text_document_signature_help_async(
                types.SignatureHelpParams(text_document=where.text_document, position=where.position)), timeout)
        except Exception:  # noqa: BLE001
            return None

    async def resolve(self, item: types.CompletionItem, timeout: float = 5.0) -> types.CompletionItem:
        """The item with its documentation (servers send it only when asked)."""
        provider = self.capabilities.completion_provider if self.capabilities else None
        if not self.running or item.documentation or not (provider and provider.resolve_provider):
            return item
        try:
            return await asyncio.wait_for(self.client.completion_item_resolve_async(item), timeout) or item
        except Exception:  # noqa: BLE001
            return item

    @property
    def signature_characters(self) -> list[str]:
        provider = self.capabilities.signature_help_provider if self.capabilities else None
        if not provider:
            return []
        return list(provider.trigger_characters or []) + list(provider.retrigger_characters or [])

    @property
    def trigger_characters(self) -> list[str]:
        provider = self.capabilities.completion_provider if self.capabilities else None
        return list(provider.trigger_characters or []) if provider else []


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
    starts = line_starts(text)
    out: list[ServerDiagnostic] = []
    for d in odoo_items(text, items):
        severity = d.severity or types.DiagnosticSeverity.Error
        if severity > types.DiagnosticSeverity.Warning:
            continue
        start = to_offset(text, d.range.start.line, d.range.start.character, starts)
        end = to_offset(text, d.range.end.line, d.range.end.character, starts)
        if end <= start:
            end = min(len(text), start + 1)
        label = d.source or source
        out.append(ServerDiagnostic(start, end, "error" if severity == types.DiagnosticSeverity.Error else "warning",
                                    f"{d.message} ({label})", d.range.start.line,
                                    start - starts[min(d.range.start.line, len(starts) - 1)]))
    return out


# ------------------------------------------------------------ temp files
# Each server gets a temp directory of its own, on disk (not a tmpfs in RAM), removed when it stops; those of
# Turbodoos no longer running are removed when the next server starts.
def temp_root() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "turbodoo" / "tmp"


def _alive(pid: int) -> bool:
    if sys.platform == "win32":  # there os.kill(pid, 0) is no test: signal 0 is CTRL_C_EVENT, sent to the process
        return _alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _alive_windows(pid: int) -> bool:
    import ctypes

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ctypes.GetLastError() == 5  # access denied: it is there, someone else's
    try:
        code = ctypes.c_ulong()
        kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
        return code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


def server_temp_dir() -> Path:
    root = temp_root()
    root.mkdir(parents=True, exist_ok=True)
    for old in root.iterdir():
        pid = old.name.split("-", 1)[0]
        if pid.isdigit() and int(pid) != os.getpid() and not _alive(int(pid)):
            shutil.rmtree(old, ignore_errors=True)
    return Path(tempfile.mkdtemp(prefix=f"{os.getpid()}-", dir=root))
