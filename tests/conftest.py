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
