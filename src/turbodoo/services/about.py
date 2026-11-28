# SPDX-License-Identifier: GPL-3.0-or-later
"""The *about* service: gathers the runtime facts and asks the core to describe them."""

from __future__ import annotations

import platform
import sys

from turbodoo import __version__
from turbodoo.core.about import AboutInfo, make_about


def about() -> AboutInfo:
    """Turbodoo's identity and the Python and operating system it runs on."""
    python = ".".join(str(part) for part in sys.version_info[:3])
    return make_about(version=__version__, python=python, platform=f"{platform.system()} {platform.machine()}".strip())
