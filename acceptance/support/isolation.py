# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, acceptance/support/isolation.py, dd1d00891f1e98bab93c8aa1c8ac1f696000568c;
# changes: Turbodoo's synthetic fixtures instead of the examples.
"""Each test runs turbodoo on a folder of its own, with settings of its own.

The sandbox is TurboFrame's (``turboframe.testing.terminal``, the ``box`` fixture): the user's preferences,
histories and global settings (``XDG_CONFIG_HOME``, and ``APPDATA`` on Windows) and caches are replaced by
empty folders of the test, outside the project, and ``TURBODOO_ACCEPTANCE_RUN`` marks every process the test
starts (children inherit it). Turbodoo adds its synthetic fixtures. Trust is never inherited: a test that needs
a trust decision makes it through the UI.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # not imported before pytest registers it as a plugin
    from turboframe.testing.terminal import Sandbox

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "tests" / "fixtures"  # synthetic addons, shared with the unit tests
MARK = "TURBODOO_ACCEPTANCE_RUN"


def copy_fixture(box: Sandbox, fixture: str) -> Path:
    """``tests/fixtures/<fixture>`` (synthetic, made for the tests) into the sandbox's project."""
    shutil.copytree(FIXTURES / fixture, box.root, dirs_exist_ok=True)
    return box.root
