# SPDX-License-Identifier: GPL-3.0-or-later
"""What Turbodoo says about itself: plain data in, plain data out."""

from __future__ import annotations

from dataclasses import asdict, dataclass

NAME = "Turbodoo"
LICENSE = "GPL-3.0-or-later"
HOMEPAGE = "https://github.com/divengine/turbodoo"


@dataclass(frozen=True)
class AboutInfo:
    """The program's identity and the runtime it runs on."""

    name: str
    version: str
    license: str
    homepage: str
    python: str
    platform: str

    def to_dict(self) -> dict[str, str]:
        """The same fields as a JSON-ready mapping, for ``--json`` and other interfaces."""
        return asdict(self)


def make_about(version: str, python: str, platform: str) -> AboutInfo:
    """``AboutInfo`` from facts the caller has gathered (the core never asks the system)."""
    return AboutInfo(name=NAME, version=version, license=LICENSE, homepage=HOMEPAGE,
                     python=python, platform=platform)


def about_lines(info: AboutInfo) -> list[str]:
    """The text shown by the CLI and the TUI, line by line, in English (callers translate labels)."""
    return [
        f"{info.name} {info.version}",
        f"License: {info.license}",
        f"Python {info.python} on {info.platform}",
        info.homepage,
    ]
