# SPDX-License-Identifier: GPL-3.0-or-later
"""The core's *about*: pure data, no system calls."""

from __future__ import annotations

import json

from turbodoo.core.about import LICENSE, AboutInfo, about_lines, make_about


def test_make_about_keeps_what_it_is_given():
    info = make_about(version="1.2.3", python="3.11.9", platform="Linux x86_64")
    assert info == AboutInfo(name="Turbodoo", version="1.2.3", license=LICENSE,
                             homepage="https://github.com/divengine/turbodoo",
                             python="3.11.9", platform="Linux x86_64")
    assert LICENSE == "GPL-3.0-or-later"


def test_about_lines():
    info = make_about(version="1.2.3", python="3.12.1", platform="Windows AMD64")
    assert about_lines(info) == [
        "Turbodoo 1.2.3",
        "License: GPL-3.0-or-later",
        "Python 3.12.1 on Windows AMD64",
        "https://github.com/divengine/turbodoo",
    ]


def test_to_dict_is_json_ready_and_keeps_unicode():
    info = make_about(version="1.0", python="3.11.0", platform="Darwin arm64 – Société 株式会社")
    data = info.to_dict()
    assert json.loads(json.dumps(data, ensure_ascii=False)) == data
    assert data["platform"].endswith("Société 株式会社")
