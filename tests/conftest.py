# SPDX-License-Identifier: GPL-3.0-or-later
"""Every test runs with settings of its own, never the user's."""

from __future__ import annotations

import pytest

pytest_plugins = ["turboframe.testing"]  # isolated_config


def pytest_addoption(parser):
    # pyproject.toml's turboframe_acceptance_prefix is for acceptance/ (TurboFrame's plugin): known here too
    parser.addini("turboframe_acceptance_prefix", "the acceptance tests' variables' prefix (acceptance/)",
                  default="TURBODOO")


@pytest.fixture(autouse=True)
def own_settings(isolated_config, monkeypatch, tmp_path_factory):
    """The user's settings and caches are never read or written: TurboFrame's isolated_config (XDG on Linux
    and macOS, APPDATA and LOCALAPPDATA on Windows), and a state folder of its own (OQL's journal); the interface
    in English."""
    monkeypatch.setenv("LANGUAGE", "en")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))


@pytest.fixture(autouse=True)
def no_language_server(request, monkeypatch):
    """Only the tests of the language server start one (tests/test_lsp.py): elsewhere a Node.js process per
    opened Python file would only slow the interface down and make its timing tests flaky."""
    if request.node.path.name != "test_lsp.py":
        from turbodoo.tui.lsp import LspMixin

        monkeypatch.setattr(LspMixin, "lsp_server", lambda self: None)
