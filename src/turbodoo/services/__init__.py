# SPDX-License-Identifier: GPL-3.0-or-later
"""Application services: the operations every interface (CLI, TUI, later MCP) calls.

Rule (tests/test_layers.py): services import the core, never ``turbodoo.cli``,
``turbodoo.tui`` or a user-interface library.
"""
