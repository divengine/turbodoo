# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, acceptance/support/isolation.py, dd1d00891f1e98bab93c8aa1c8ac1f696000568c;
# changes: Turbodoo's settings folders (XDG_CONFIG_HOME, APPDATA); synthetic fixtures instead of the examples.
"""Each test runs turbodoo on a folder of its own, with settings of its own.

- The user's preferences, histories and global settings (``XDG_CONFIG_HOME``, and ``APPDATA`` on
  Windows) are replaced by empty folders of the test, outside the project (a search inside the
  project would find them).
- Trust is never inherited: a test that needs a trust decision makes it through the UI.
- ``TURBODOO_ACCEPTANCE_RUN`` marks every process the test starts, and every process those start
  (children inherit the environment). :mod:`.processes` finds them by that mark.
"""
from __future__ import annotations

import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "tests" / "fixtures"  # synthetic addons, shared with the unit tests
MARK = "TURBODOO_ACCEPTANCE_RUN"


@dataclass
class Sandbox:
    root: Path      # the project turbodoo opens
    home: Path      # settings and Div setup of this test only
    run_id: str     # the value of MARK in every process of this test

    def env(self, base: dict | None = None) -> dict:
        env = dict(os.environ if base is None else base)
        env.update({
            "XDG_CONFIG_HOME": str(self.home / "config"),
            "APPDATA": str(self.home / "config"),
            MARK: self.run_id,
        })
        return env

    def apply(self, monkeypatch) -> None:
        """The same, for a turbodoo that runs in the test's own process (Pilot)."""
        for key, value in self.env({}).items():
            monkeypatch.setenv(key, value)


def sandbox(tmp_path: Path, name: str = "project") -> Sandbox:
    home = tmp_path / "profile"  # not "home": a path with /home/ in it reads like a person's home folder
    for sub in ("config",):
        (home / sub).mkdir(parents=True)
    root = tmp_path / name
    root.mkdir()
    return Sandbox(root.resolve(), home.resolve(), uuid.uuid4().hex)


def copy_fixture(box: Sandbox, fixture: str) -> Path:
    """``tests/fixtures/<fixture>`` (synthetic, made for the tests) into the sandbox's project."""
    shutil.copytree(FIXTURES / fixture, box.root, dirs_exist_ok=True)
    return box.root
