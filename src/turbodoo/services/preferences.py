# SPDX-License-Identifier: GPL-3.0-or-later
"""The user's interface preferences: the theme, the colour depth, the input histories, the file marks.

They live in ``$XDG_CONFIG_HOME/turbodoo/preferences.json`` (``~/.config`` by default, ``%APPDATA%`` on
Windows), for this user only: TurboFrame's ``JsonStore("turbodoo", "preferences.json")``, the same path and
format this module kept. They are not the workspace settings of the design in docs/architecture (#10), and never
hold a secret: only how the interface looks and what was typed in its dialogs.

The module is the store TurboFrame's components take (``load()`` and ``save(dict)``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from turboframe.config import JsonStore

STORE = JsonStore("turbodoo", "preferences.json")


def preferences_path() -> Path:
    return STORE.path


def load() -> dict[str, Any]:
    return STORE.load()


def save(preferences: dict[str, Any]) -> None:
    STORE.save(preferences)


def get(key: str, default: Any = None) -> Any:
    return STORE.get(key, default)


def set_value(key: str, value: Any) -> None:
    STORE.set_value(key, value)
