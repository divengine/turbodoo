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


def test_turbodoos_own_commands_stay_out_of_turboframes_range():
    """TurboFrame's components number their commands in ``FRAMEWORK_COMMANDS`` (``Command.USER + 10000`` to
    ``10999``): a command of Turbodoo's own there would run one of TurboFrame's."""
    import turboframe.ui
    from turboframe.ui.desktop import FRAMEWORK_COMMANDS

    framework = set()
    for info in pkgutil.iter_modules(turboframe.ui.__path__):
        module = importlib.import_module(f"turboframe.ui.{info.name}")
        framework |= {v for n, v in vars(module).items() if n.startswith("CM_") and isinstance(v, int)}
    inside = []
    for info in pkgutil.iter_modules(turbodoo.tui.__path__):
        module = importlib.import_module(f"turbodoo.tui.{info.name}")
        for name, value in vars(module).items():
            if name.startswith("CM_") and isinstance(value, int) and value in FRAMEWORK_COMMANDS \
                    and value not in framework:
                inside.append(f"{info.name}.{name} = {value}")
    assert not inside, inside
