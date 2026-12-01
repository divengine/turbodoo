# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, acceptance/conftest.py, dd1d00891f1e98bab93c8aa1c8ac1f696000568c;
# changes: TURBODOO_ variables; the language server and debugger preconditions instead of PHP and the generator example.
"""Fixtures of the acceptance tests (acceptance/journeys and acceptance/terminal).

Not collected by the unit and integration suite (``testpaths = ["tests"]``): this folder runs only
when it is named, ``pytest acceptance/journeys`` or ``pytest acceptance/terminal``.

The fixtures are TurboFrame's pytest plugin (``turboframe.testing.terminal``), with the prefix ``TURBODOO``
(``turboframe_acceptance_prefix`` in pyproject.toml): ``evidence``, ``checkpoint``, ``box``,
``no_process_left`` and ``terminal``. On a failure, the test's evidence (the screen, the terminal's trace, the
processes left) is kept in ``$TURBODOO_ACCEPTANCE_ARTIFACTS/<test>/`` when that variable is set (CI uploads that
folder); a scenario's checkpoints (its screens at meaningful moments) are kept whatever the outcome in
``$TURBODOO_ACCEPTANCE_CHECKPOINTS/<test>/``. Turbodoo adds its own preconditions (the language server, the
debugger) and a scenario's time limit.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

# The plugin is imported by pytest, not here: a module imported before pytest registers it is not rewritten
# for its assertions (PytestAssertRewriteWarning). Its helpers are imported where they are used.
pytest_plugins = ["turboframe.testing.terminal"]

__all__ = ["need"]


def need(ok: bool, reason: str) -> None:
    """TurboFrame's: a precondition, skipped locally and failed in CI (TURBODOO_ACCEPTANCE_STRICT=1)."""
    from turboframe.testing.terminal import need as tf_need

    tf_need(ok, reason)


@pytest.fixture
def language_server():
    """basedpyright, the Python language server (the ``[python]`` extra)."""
    from turbodoo.services import lsp
    need(lsp.find_server() is not None, "needs basedpyright (pip install -e '.[python]')")


@pytest.fixture
def debugpy():
    """debugpy, the Python debugger (the ``[python]`` extra), importable by this Python."""
    import importlib.util
    need(importlib.util.find_spec("debugpy") is not None, "needs debugpy (pip install -e '.[python]')")


def pytest_collection_modifyitems(items):
    """A scenario starts real servers and programs: five minutes each, not the unit tests' minute."""
    for item in items:
        if item.get_closest_marker("timeout") is None:
            item.add_marker(pytest.mark.timeout(300))
