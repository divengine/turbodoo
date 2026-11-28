# SPDX-License-Identifier: GPL-3.0-or-later
"""Server versions from /web/version (synthetic answers shaped as Odoo documents them) and the support policy."""

from __future__ import annotations

import pytest

from turbodoo.core.problems import ErrorCode
from turbodoo.core.versions import OdooVersion, SupportLevel, parse_version, support_level


def test_the_documented_answer():
    """The example of Odoo's JSON-2 documentation (19.0 and 20.0 pages)."""
    outcome = parse_version({"version_info": [19, 0, 0, "final", 0, ""], "version": "19.0"})
    assert outcome.value == OdooVersion(19, 0, "19.0")
    assert not outcome.value.is_saas


def test_version_info_wins_and_the_reported_string_is_kept():
    version = parse_version({"version_info": [20, 0, 0, "final", 0, "e"], "version": "20.0+e"}).value
    assert (version.major, version.minor, version.reported) == (20, 0, "20.0+e")


def test_a_saas_string_without_version_info():
    """An assumed Online form, kept apart: an intermediate release may differ from its x.0 (D4: db removed in 19.1)."""
    version = parse_version({"version": "saas~19.1"}).value
    assert version.series == "19.1" and version.is_saas


@pytest.mark.parametrize("answer", [{}, {"version": "unknown"}, {"version_info": ["19", 0]},
                                    {"version_info": [True, 0]}])
def test_answers_without_a_version(answer):
    outcome = parse_version(answer)
    assert not outcome.ok and outcome.problems[0].code is ErrorCode.UNEXPECTED_RESPONSE


@pytest.mark.parametrize("major, level", [(20, SupportLevel.INITIAL_TARGET), (19, SupportLevel.INITIAL_TARGET),
                                          (18, SupportLevel.PLANNED), (17, SupportLevel.UNTESTED),
                                          (16, SupportLevel.UNTESTED), (21, SupportLevel.UNTESTED)])
def test_support_levels(major, level):
    """Information for the interface, not a gate: tests/test_sessions.py shows 17 and 21 are not refused."""
    assert support_level(OdooVersion(major, 0)) is level
