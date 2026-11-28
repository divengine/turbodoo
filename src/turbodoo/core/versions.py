# SPDX-License-Identifier: GPL-3.0-or-later
"""Odoo server versions and what Turbodoo says about each one.

The *support level* says where a version stands in Turbodoo's plan of work
(docs/architecture/targets-and-capabilities.md, 6). It is information, never
a gate: whether an operation may run is decided by the capabilities of the
route it runs on, and whether a version was verified on an installation is
recorded per route kind and exact series (``turbodoo.core.sessions.VERIFIED``).
"""

from __future__ import annotations

import enum
import re
from collections.abc import Mapping
from dataclasses import dataclass

from turbodoo.core.problems import ErrorCode, Outcome, Problem


class SupportLevel(enum.Enum):
    INITIAL_TARGET = "initial_target"  # 19, 20: the first API targets, to be tested first
    PLANNED = "planned"                # 18: the legacy RPC adapter is planned, not available
    UNTESTED = "untested"              # any other version: nothing is promised, nothing is refused for it


INITIAL_TARGETS = frozenset({19, 20})
PLANNED = frozenset({18})


@dataclass(frozen=True, order=True)
class OdooVersion:
    """A server version as the server reports it (``GET /web/version``)."""

    major: int
    minor: int
    reported: str = ""  # the server's own string, kept as written (for example "19.0" or "saas~19.1")

    @property
    def series(self) -> str:
        return f"{self.major}.{self.minor}"

    @property
    def is_saas(self) -> bool:
        """An Odoo Online intermediate release (x.1, x.2...), which may differ from the x.0 release."""
        return self.minor != 0


def support_level(version: OdooVersion) -> SupportLevel:
    if version.major in INITIAL_TARGETS:
        return SupportLevel.INITIAL_TARGET
    if version.major in PLANNED:
        return SupportLevel.PLANNED
    return SupportLevel.UNTESTED


_SERIES = re.compile(r"(?:saas~)?(\d+)\.(\d+)")


def parse_version(answer: Mapping[str, object]) -> Outcome[OdooVersion]:
    """The version from ``/web/version``'s JSON: ``version_info`` first, the ``version`` string otherwise."""
    reported = answer.get("version")
    reported = reported if isinstance(reported, str) else ""
    info = answer.get("version_info")
    if isinstance(info, list) and len(info) >= 2 and all(isinstance(p, int) and not isinstance(p, bool) for p in info[:2]):
        return Outcome.success(OdooVersion(info[0], info[1], reported))
    match = _SERIES.match(reported)
    if match:
        return Outcome.success(OdooVersion(int(match.group(1)), int(match.group(2)), reported))
    return Outcome.failure(Problem(ErrorCode.UNEXPECTED_RESPONSE, "the server's version answer has no version"))
