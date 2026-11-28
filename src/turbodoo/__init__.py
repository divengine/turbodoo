# SPDX-License-Identifier: GPL-3.0-or-later
"""Turbodoo: a keyboard-first terminal workbench for Odoo development and technical operations."""

from __future__ import annotations

from importlib import metadata
from pathlib import Path


def _version() -> str:
    """The version of the installed distribution, else the checkout's VERSION file."""
    try:
        return metadata.version("turbodoo")
    except metadata.PackageNotFoundError:
        pass
    checkout = Path(__file__).resolve().parent.parent.parent / "VERSION"
    if checkout.is_file():
        return checkout.read_text(encoding="utf-8").strip()
    return "0+unknown"


__version__ = _version()
