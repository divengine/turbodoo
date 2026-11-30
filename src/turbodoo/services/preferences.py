# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/config.py, ecad7e0b70df57a09eba89454430cb8191ffa5a5;
# changes: Turbodoo's own file (preferences.json); %APPDATA% on Windows without XDG_CONFIG_HOME; an atomic
# write; a value that is not a JSON object is ignored.
"""The user's interface preferences: the theme, the colour depth, the input histories, the file marks.

They live in ``$XDG_CONFIG_HOME/turbodoo/preferences.json`` (``~/.config`` by
default, ``%APPDATA%`` on Windows), for this user only. They are not the
workspace settings of the design in docs/architecture (#10), and never hold a
secret: only how the interface looks and what was typed in its dialogs.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any


def preferences_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    if not base and sys.platform == "win32" and os.environ.get("APPDATA"):
        base = os.environ["APPDATA"]
    return Path(base or Path.home() / ".config") / "turbodoo" / "preferences.json"


def load() -> dict[str, Any]:
    try:
        data = json.loads(preferences_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(preferences: dict[str, Any]) -> None:
    path = preferences_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".preferences.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(preferences, indent=2, ensure_ascii=False) + "\n")
        os.replace(temporary, path)
    except OSError:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def get(key: str, default: Any = None) -> Any:
    return load().get(key, default)


def set_value(key: str, value: Any) -> None:
    data = load()
    data[key] = value
    try:
        save(data)
    except OSError:
        pass  # a read-only home: the preference holds for this session only
