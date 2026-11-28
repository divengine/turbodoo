# SPDX-License-Identifier: GPL-3.0-or-later
"""Odoo server versions and what Turbodoo says about each one.

The *support level* is a policy of Turbodoo (docs/architecture/reuse-study.md,
5.1); it is not a claim that a version works. What has been verified on an
installation is recorded per exact version elsewhere (5.3), never derived here.
"""

from __future__ import annotations

import enum
import re
from collections.abc import Mapping
from dataclasses import dataclass

from turbodoo.core.problems import ErrorCode, Outcome, Problem


class SupportLevel(enum.Enum):
    INITIAL_TARGET = "initial_target"  # 19, 20: implemented and tested first
    PLANNED = "planned"                # 18: designed for (legacy RPC adapter), not available
    OUT_OF_SCOPE = "out_of_scope"      # 17 and older
    UNKNOWN = "unknown"                # newer than Turbodoo knows: never assumed to work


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
    if version.major < min(PLANNED):
        return SupportLevel.OUT_OF_SCOPE
    return SupportLevel.UNKNOWN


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
