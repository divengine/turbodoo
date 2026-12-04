# SPDX-License-Identifier: GPL-3.0-or-later
"""Completion from a slow language server (AT-030, divengine/turboframe#69, fixed in TurboFrame v0.3.0).

A server that does not answer in time is not a server with nothing to complete: an explicit Ctrl+Space says so.
Typing fast does not pile requests up in the server: the superseded ones are cancelled there and not computed,
so the explicit one is not left waiting behind them. The server is ``slow_lsp_server.py``: no basedpyright needed.
"""

from __future__ import annotations

import sys
from pathlib import Path

from helpers import wait_for
from turbodoo.services import lsp
from turbodoo.tui.app import TurbodooApp

SERVER = Path(__file__).with_name("slow_lsp_server.py")


class SlowServerApp(TurbodooApp):
    """Turbodoo with the slow test server as its Python language server."""

    def __init__(self, path: Path, delay: float, log: Path, **kwargs) -> None:
        self.stub = [sys.executable, str(SERVER), str(delay), str(log)]
        super().__init__(path, **kwargs)

    def lsp_server(self):
        return lsp.ServerSpec("slowls", tuple(self.stub), language="Python"), list(self.stub)


def project(tmp_path: Path) -> Path:
    (tmp_path / "fields_demo.py").write_text("class Fields:\n    def Char(self):\n        return 1\n\n"
                                             "    def Chars(self):\n        return 2\n", encoding="utf-8")
    use = tmp_path / "use.py"
    use.write_text("from fields_demo import Fields\n\n", encoding="utf-8")
    return use


def messages(app) -> list[str]:
    return [str(n.message) for n in app._notifications]


async def open_at_the_end(app, pilot):
    await wait_for(pilot, lambda: app.editors(), what="the editor")
    editor = app.editors()[0].editor
    editor.focus()
    await wait_for(pilot, lambda: editor.has_focus, what="the editor's focus")
    await wait_for(pilot, lambda: app.lsp_session() is not None, timeout=30, what="the language server")
    editor.go_to(3, 0)
    return editor


async def test_ctrl_space_with_no_answer_says_so_and_types_nothing(tmp_path: Path):
    """Before v0.3.0 a request out of time came back as an empty list: nothing showed and nothing was said."""
    log = tmp_path / "server.log"
    app = SlowServerApp(project(tmp_path), -1, log)
    app.COMPLETION_TIMEOUT = app.COMPLETION_RETRY = 1.0
    async with app.run_test(size=(120, 34)) as pilot:
        editor = await open_at_the_end(app, pilot)
        text = editor.text
        await pilot.press("ctrl+space")
        await wait_for(pilot, lambda: any("slowls did not answer in time" in m for m in messages(app)), timeout=15,
                       what="the message that the server did not answer")
        assert not editor.completing
        assert editor.text == text
        await app.lsp_stop()


async def test_typing_fast_does_not_queue_completions_ahead_of_ctrl_space(tmp_path: Path):
    """Each key asks again; a request still waiting when the next key comes is cancelled in the server. The
    explicit request is answered after at most the one being computed, not after every key typed."""
    log = tmp_path / "server.log"
    app = SlowServerApp(project(tmp_path), 1.5, log)
    async with app.run_test(size=(120, 34)) as pilot:
        editor = await open_at_the_end(app, pilot)
        await pilot.press(*"Fields.Ch")
        await pilot.press("escape", "ctrl+space")
        await wait_for(pilot, lambda: editor.completing, timeout=10,  # TurboFrame's COMPLETION_TIMEOUT
                       what="the list after Ctrl+Space")
        assert "Chars" in [c.label for c in editor._popup.items]
        lines = log.read_text(encoding="utf-8").splitlines()
        assert any(line.startswith("skipped") for line in lines), lines
        # the one under way when typing started, maybe one more, and Ctrl+Space's
        assert sum(line.startswith("computed") for line in lines) <= 3, lines
        await pilot.press("escape")
        await app.lsp_stop()
