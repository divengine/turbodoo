# SPDX-License-Identifier: GPL-3.0-or-later
"""The *about* service: the runtime facts, described by the core."""

from __future__ import annotations

import platform
import sys

import turbodoo
from turbodoo.services.about import about


def test_about_reports_this_runtime():
    info = about()
    assert info.version == turbodoo.__version__
    assert info.python == ".".join(map(str, sys.version_info[:3]))
    assert platform.system() in info.platform


def test_version_matches_the_version_file(tmp_path):
    from helpers import ROOT

    assert turbodoo.__version__ == (ROOT / "VERSION").read_text(encoding="utf-8").strip()
