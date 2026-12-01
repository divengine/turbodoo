# SPDX-License-Identifier: GPL-3.0-or-later
"""Python intelligence (#14): the protocol's positions, the Odoo setup, and a real basedpyright on a small
Odoo-shaped tree (an ``odoo`` package, a Community addon, Enterprise and a custom addon).

The tests that need the server are skipped where it is not installed (``pip install "turbodoo[python]"``);
CI installs it.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest
from lsprotocol import types

from helpers import wait_for
from turboframe.lsp import clean_hover, from_snippet, to_offset, to_position
from turbodoo.services import lsp
from turbodoo.services.lsp import PythonSetup, odoo_tree
from turbodoo.tui.lsp import ProblemsWindow, ReferencesWindow, completion_result, signature_layout, split_paths

FIELDS = 'class Char:\n    """A field of text."""\n\n    def __init__(self, string=None, required=False):\n' \
         '        self.string = string\n'
# Odoo 19's Selection: an untyped parameter whose default is a Sentinel (odoo/orm/fields_selection.py)
SELECTION = ("\n\nimport enum\n\n\nclass Sentinel(enum.Enum):\n    SENTINEL = enum.auto()\n\n\n"
             "SENTINEL = Sentinel.SENTINEL\n\n\nclass Selection:\n"
             "    def __init__(self, selection=SENTINEL, string=None):\n        self.selection = selection\n")
THREAD = "class MailThread:\n    def message_post(self, body=''):\n        return body\n"
MEMBER = ("from odoo import fields\n"
          "from odoo.addons.mail.models.mail_thread import MailThread\n"
          "\n"
          "\n"
          "class Member(MailThread):\n"
          "    name = fields.Char(string='Name')\n"
          "    card = fields.Char()\n"
          "\n"
          "    def show(self):\n"
          "        return self.name, self.card, self.card\n")
SERVER = lsp.find_server()
needs_server = pytest.mark.skipif(SERVER is None, reason="needs basedpyright (pip install 'turbodoo[python]')")


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
    return path


@pytest.fixture
def odoo(tmp_path: Path) -> PythonSetup:
    """Community (``odoo/`` without ``__init__.py``, as Odoo 19), an Enterprise addon and a custom addon."""
    community = tmp_path / "community"
    write(community / "odoo" / "release.py", "version_info = (19, 0)\n")
    write(community / "odoo" / "fields.py", FIELDS + SELECTION)
    write(community / "addons" / "mail" / "__manifest__.py", "{'name': 'Mail'}\n")
    write(community / "addons" / "mail" / "__init__.py", "")
    write(community / "addons" / "mail" / "models" / "__init__.py", "")
    write(community / "addons" / "mail" / "models" / "mail_thread.py", THREAD)
    write(tmp_path / "enterprise" / "helpdesk" / "__manifest__.py", "{'name': 'Helpdesk'}\n")
    custom = tmp_path / "custom"
    write(custom / "library" / "__manifest__.py", "{'name': 'Library'}\n")
    write(custom / "library" / "__init__.py", "")
    write(custom / "library" / "models" / "__init__.py", "")
    write(custom / "library" / "models" / "member.py", MEMBER)
    return PythonSetup(None, community, tmp_path / "enterprise", (custom,))


# ------------------------------------------------------------------ without a server
def test_positions_snippets_and_hover_text():
    text = "a = 'é𝄞'\nb = 1\n"
    assert to_position(text, text.index("b")) == (1, 0)
    assert to_position(text, text.index("'", 5)) == (0, 8)  # 𝄞 is two UTF-16 units
    assert to_offset(text, 0, 8) == text.index("'", 5)
    assert from_snippet("search(${1:domain})$0", "|") == "search(domain)|"
    assert clean_hover("```python\ndef f(x)\n```\n---\nSee \\_f\\_") == "def f(x)\n\nSee _f_"


def test_the_setup_checks_its_folders_and_builds_odoo_addons(odoo: PythonSetup, tmp_path: Path):
    assert odoo.problems() == []
    assert PythonSetup(community=tmp_path).problems() and PythonSetup(interpreter=tmp_path / "no").problems()
    assert [p.name for p in odoo.addon_roots()] == ["custom", "enterprise", "addons"]
    tree = odoo_tree(odoo, tmp_path / "server")
    if tree is None:  # a system that makes no links (Windows without the privilege): the folders as they are
        assert sys.platform == "win32"
        return
    addons = tree / "odoo" / "addons"
    assert (addons / "mail" / "models" / "mail_thread.py").resolve() == (
        odoo.community / "addons" / "mail" / "models" / "mail_thread.py").resolve()
    assert {p.name for p in addons.iterdir()} == {"mail", "helpdesk", "library"}
    assert (tree / "odoo" / "fields.py").resolve() == (odoo.community / "odoo" / "fields.py").resolve()
    settings = odoo.settings(SERVER[0] if SERVER else lsp.SERVERS[0], tree)
    analysis = lsp.section_of(settings, "python.analysis")
    assert analysis["extraPaths"] == [str(tree)] and analysis["diagnosticMode"] == "openFilesOnly"
    assert analysis["diagnosticSeverityOverrides"]["reportAttributeAccessIssue"] == "none"
    assert lsp.section_of(settings, "basedpyright.analysis") is analysis or SERVER and SERVER[0].name == "pyright"
    assert split_paths(f"/a; /b ;{tmp_path}") == (Path("/a"), Path("/b"), tmp_path)


def test_completions_and_signatures_as_the_editor_shows_them():
    text = "fields.Ch"
    items = [types.CompletionItem("Char", kind=types.CompletionItemKind.Class),
             types.CompletionItem("Float", kind=types.CompletionItemKind.Class),
             types.CompletionItem("search", insert_text="search(${1:domain})", sort_text="a",
                                  insert_text_format=types.InsertTextFormat.Snippet)]
    result = completion_result(text, len(text), "Ch", items)
    assert [c.label for c in result.items] == ["Char"] and result.start == len("fields.")
    assert result.items[0].detail == "class"
    help_ = types.SignatureHelp([types.SignatureInformation(
        "(string: str,\n    required: bool = False) -> Char",
        parameters=[types.ParameterInformation((1, 12)), types.ParameterInformation((18, 40))])],
        active_signature=0, active_parameter=1)
    lines, mark = signature_layout(help_, 60)
    assert lines[0] == "(string: str, required: bool = False) -> Char"
    assert lines[0][mark[1]:mark[2]] == "required: bool = False"


# ------------------------------------------------------------------ with the server
@needs_server
def test_the_server_completes_resolves_odoo_and_finds_references(odoo: PythonSetup):
    member = odoo.addons[0] / "library" / "models" / "member.py"
    published: dict[Path, list] = {}

    async def flow():
        server, command = SERVER
        session = lsp.LspSession(server, command, odoo.addons[0], odoo,
                                 on_diagnostics=lambda path, items: published.__setitem__(path, items))
        assert await session.start(), session.failed
        try:
            text = MEMBER + "\n\nmissing = undefined_name\n"
            session.open(member, text)
            dot = text.index("fields.Char(string") + len("fields.")
            for _ in range(10):  # a cold server may answer its first question before it has read Odoo
                items, _ = await session.completion(member, dot, timeout=30)
                if items:
                    break
                await asyncio.sleep(0.5)
            assert "Char" in [i.label for i in items]
            found = await session.definition(member, dot + 1)
            assert found and found[0].path.name == "fields.py" and found[0].line == 0
            if session.odoo_tree is not None:  # odoo.addons.<name> needs the tree of links (not on every Windows)
                thread = await session.definition(member, text.index("MailThread)") + 2)
                assert thread and thread[0].path == (odoo.community / "addons/mail/models/mail_thread.py").resolve()
            uses = await session.references(member, text.index("card = ") + 1)
            assert sorted(u.line for u in uses) == [6, 9, 9]
            hover = await session.hover(member, dot + 1)
            assert "A field of text" in clean_hover(lsp_text(hover))
            def errors() -> list[str]:
                items = published.get(member) or published.get(member.resolve()) or []
                return [d.message for d in items if d.severity == types.DiagnosticSeverity.Error]

            for _ in range(100):
                if errors():
                    break
                await asyncio.sleep(0.1)
            messages = errors()
            assert messages == ['"undefined_name" is not defined']  # and nothing about the ORM's attributes
        finally:
            process = session.client._server
            await session.stop()
        assert process.returncode is not None and session.temp is None

    asyncio.run(flow())


@needs_server
def test_python_type_errors_stay_visible_and_odoo_idioms_do_not(odoo: PythonSetup):
    """Only reportAttributeAccessIssue is off: a wrong argument, assignment, return or operator is still an
    error; an Odoo idiom the analyser misreads (Selection's untyped SENTINEL default) is not shown."""
    loan = odoo.addons[0] / "library" / "models" / "loan.py"
    text = ("from odoo import fields\n\n\nclass Loan:\n"
            "    state = fields.Selection([('draft', 'Draft')], string='State')\n\n\n"
            "def total(days: int) -> int:\n    return 'many'\n\n\n"
            "limit: int = 'ten'\nresult = total('14') + 'x'\n")
    write(loan, text)
    published: dict[Path, list] = {}

    async def flow():
        session = lsp.LspSession(*SERVER, odoo.addons[0], odoo,
                                 on_diagnostics=lambda path, items: published.__setitem__(path, items))
        assert await session.start(), session.failed
        try:
            session.open(loan, text)
            for _ in range(150):
                if len(published.get(loan) or published.get(loan.resolve()) or []) >= 5:
                    break
                await asyncio.sleep(0.1)
        finally:
            await session.stop()

    asyncio.run(flow())
    raw = published.get(loan) or published.get(loan.resolve()) or []
    assert any("Sentinel" in d.message for d in raw)  # the server does misread Selection...
    shown = lsp.diagnostics_in(text, raw, "basedpyright")
    assert not any("Sentinel" in d.message for d in shown)  # ...and Turbodoo leaves it out
    errors = sorted((d.line, d.message) for d in shown if d.severity == "error")
    expected = [(8, 'Type "Literal[\'many\']" is not assignable to return type "int"'),
                (11, 'Type "Literal[\'ten\']" is not assignable to declared type "int"'),
                (12, 'Argument of type "Literal[\'14\']" cannot be assigned to parameter "days"'),
                (12, 'Operator "+" not supported for types "int" and "Literal[\'x\']"')]
    assert len(errors) == len(expected)
    assert all(line == want_line and message.startswith(want)
               for (line, message), (want_line, want) in zip(errors, expected)), errors


def lsp_text(hover) -> str:
    from turboframe.lsp import plain_markup

    return plain_markup(hover.contents) if hover else ""


@needs_server
async def test_f12_alt_left_references_and_problems_in_the_editor(odoo: PythonSetup):
    from turbodoo.tui.app import TurbodooApp

    member = odoo.addons[0] / "library" / "models" / "member.py"
    app = TurbodooApp(member, python=odoo)
    async with app.run_test(size=(150, 44)) as pilot:
        await wait_for(pilot, lambda: app.editors(), what="the editor")
        window = app.editors()[0]
        await wait_for(pilot, lambda: app.lsp_session() is not None, timeout=60, what="the language server")
        window.editor.go_to(5, len("    name = fields.C"))
        await pilot.press("f12")
        await wait_for(pilot, lambda: app.active_editor() is not None and app.active_editor().path.name == "fields.py",
                       timeout=30, what="fields.py")
        assert app.active_editor().editor.selected_text == "Char"
        await pilot.press("alt+left")
        await wait_for(pilot, lambda: app.active_editor() is window and window.editor.cursor_location == (5, 19),
                       what="the way back")

        window.editor.go_to(6, 5)
        await pilot.press("shift+f12")
        await wait_for(pilot, lambda: any(isinstance(w, ReferencesWindow) and len(w.items) == 4 for w in app.windows()),
                       timeout=30, what="the references")

        # the References list takes the focus a moment after it shows: the keys must go to the editor after that
        references = next(w for w in app.windows() if isinstance(w, ReferencesWindow))
        await wait_for(pilot, lambda: references.list.has_focus, what="the References list's focus")
        app.raise_window(window)
        window.editor.focus()
        await wait_for(pilot, lambda: window.editor.has_focus, what="the editor's focus")
        window.editor.go_to(10, 0)  # the module's end: code after a return is unreachable, so not checked
        await pilot.press("enter", *"x = undefined_name")
        await wait_for(pilot, lambda: "x = undefined_name" in window.editor.text, what="the typed line")
        await wait_for(pilot, lambda: any("undefined_name" in d.message for d in window.editor.diagnostics),
                       timeout=30, what="the diagnostic")
        app.show_problems()
        problems = next(w for w in app.windows() if isinstance(w, ProblemsWindow))
        assert any("undefined_name" in item.text for item in problems.items)

        await pilot.press("enter", "enter", *"y = fields.")
        # a list asked while "fields" was typed may show until the answer for "fields." comes (#25): wait for it
        await wait_for(pilot, lambda: window.editor.completing and "Char" in [c.label for c in window.editor._popup.items],
                       timeout=30, what="the completion list of fields.")
        await pilot.press("escape")
        session = app.lsp_session()
        await app.lsp_stop()
        assert not session.running


@needs_server
async def test_ctrl_space_completes_however_the_terminal_reports_it(odoo: PythonSetup):
    """#26: a terminal reports Ctrl+Space as NUL (ctrl+@), as CSI u (ctrl+space), or with xterm's modifyOtherKeys
    as ctrl+space *with the character " "*, which the editor typed as a space. Each opens the list and types
    nothing; so do Ctrl+N and Edit > Complete. Outside Python a message says why there is no list."""
    from textual import events

    from turbodoo.tui.app import CM_COMPLETE, TurbodooApp

    member = odoo.addons[0] / "library" / "models" / "member.py"
    app = TurbodooApp(member, python=odoo)
    async with app.run_test(size=(150, 44)) as pilot:
        await wait_for(pilot, lambda: app.editors(), what="the editor")
        editor = app.editors()[0].editor
        await wait_for(pilot, lambda: app.lsp_session() is not None, timeout=60, what="the language server")
        editor.focus()
        await wait_for(pilot, lambda: editor.has_focus, what="the editor's focus")
        editor.go_to(5, len("    name = fields.Ch"))
        text = editor.text
        for key, character in (("ctrl+space", " "), ("ctrl+space", None), ("ctrl+@", "\x00"), ("ctrl+n", "\x0e"),
                               ("menu", None)):
            if key == "menu":
                app.run_command(CM_COMPLETE)
            else:
                app.post_message(events.Key(key, character))  # as the driver posts what the terminal sent
            await wait_for(pilot, lambda: editor.completing, timeout=30, what=f"the completion list after {key}")
            assert "Char" in [c.label for c in editor._popup.items], key
            assert editor.text == text, f"{key} typed into the text"
            await pilot.press("escape")
            await wait_for(pilot, lambda: not editor.completing, what="the list closed")
        await app.lsp_stop()


async def test_complete_outside_python_says_why(tmp_path: Path):
    from turbodoo.tui.app import TurbodooApp

    notes = write(tmp_path / "notes.txt", "hello\n")
    app = TurbodooApp(notes)
    async with app.run_test(size=(120, 40)) as pilot:
        await wait_for(pilot, lambda: app.editors(), what="the editor")
        editor = app.editors()[0].editor
        editor.focus()
        await wait_for(pilot, lambda: editor.has_focus, what="the editor's focus")
        await pilot.press("ctrl+space")
        await wait_for(pilot, lambda: any("Python" in str(n.message) for n in app._notifications), what="the message")
        assert editor.text == "hello\n"
