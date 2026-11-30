# SPDX-License-Identifier: GPL-3.0-or-later
"""Every command number of the TUI is its own: two features with one number would run each other's command
(Window > Odoo models and Instances > Workspace once shared Command.USER + 400)."""

from __future__ import annotations

import importlib
import pkgutil

from textual_vision.constants import Command

import turbodoo.tui


def test_command_numbers_are_unique():
    seen: dict[int, str] = {}
    clashes = []
    for info in pkgutil.iter_modules(turbodoo.tui.__path__):
        module = importlib.import_module(f"turbodoo.tui.{info.name}")
        for name, value in vars(module).items():
            if not name.startswith("CM_") or not isinstance(value, int) or value < Command.USER:
                continue
            if getattr(module, "__name__", "") and value in seen and seen[value] != name:
                owner = seen[value]
                if owner.split(".")[-1] != name:  # the same constant imported by another module is fine
                    clashes.append(f"{owner} and {info.name}.{name} are both {value}")
            seen.setdefault(value, f"{info.name}.{name}")
    assert not clashes, clashes
