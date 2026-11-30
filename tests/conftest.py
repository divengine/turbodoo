# SPDX-License-Identifier: GPL-3.0-or-later
"""Every test runs with settings of its own, never the user's."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def own_settings(tmp_path_factory, monkeypatch):
    """Turbodoo has no settings yet; this keeps every later setting out of the user's folders from the start."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("config")))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path_factory.mktemp("cache")))
    monkeypatch.setenv("LANGUAGE", "en")


@pytest.fixture(autouse=True)
def no_language_server(request, monkeypatch):
    """Only the tests of the language server start one (tests/test_lsp.py): elsewhere a Node.js process per
    opened Python file would only slow the interface down and make its timing tests flaky."""
    if request.node.path.name != "test_lsp.py":
        from turbodoo.tui.lsp import LspMixin

        monkeypatch.setattr(LspMixin, "lsp_server", lambda self: None)
