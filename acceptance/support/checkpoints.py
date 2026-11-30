# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, acceptance/support/checkpoints.py, dd1d00891f1e98bab93c8aa1c8ac1f696000568c;
# changes: turbodoo's name and variables.
"""Screens of a scenario at its meaningful moments, kept whether it passes or fails.

The failure evidence (``evidence``) explains a failure. A checkpoint shows what a passing
scenario did: the screen at a moment the scenario's own checks have just confirmed (a dialog
open, a file saved, a run done). Each one is kept as the screen as SVG (what a terminal shows),
the screen as text, and a line of ``checkpoints.json`` with its order, name and caption.

A checkpoint never waits or checks anything itself: it records the screen as it is when the
scenario reaches it, after the scenario's own wait. It is kept in
``$TURBODOO_ACCEPTANCE_CHECKPOINTS/<test>/`` when that variable is set (CI uploads that folder as
the run's success evidence, apart from the failure evidence).
"""
from __future__ import annotations

import json
import re
from pathlib import Path


class Checkpoints:
    def __init__(self, folder: Path, test: str) -> None:
        self.folder = folder
        self.test = test
        self.taken: list[dict] = []

    def _entry(self, name: str, caption: str) -> tuple[str, dict]:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
            raise ValueError(f"a checkpoint's name is lower-case words with hyphens: {name!r}")
        stem = f"{len(self.taken) + 1:02d}-{name}"
        entry = {"order": len(self.taken) + 1, "name": name, "caption": caption,
                 "screen": f"{stem}.svg", "text": f"{stem}.txt"}
        return stem, entry

    def _save(self, entry: dict) -> None:
        self.taken.append(entry)
        (self.folder / "checkpoints.json").write_text(
            json.dumps({"test": self.test, "checkpoints": self.taken}, indent=1) + "\n", encoding="utf-8")

    def pilot(self, app, name: str, caption: str) -> None:
        """The screen of a turbodoo driven by Pilot (in the test's process)."""
        from support.pilot import screen
        stem, entry = self._entry(name, caption)
        (self.folder / entry["screen"]).write_text(app.export_screenshot(title=caption), encoding="utf-8")
        (self.folder / entry["text"]).write_text(screen(app) + "\n", encoding="utf-8")
        self._save(entry)

    async def terminal(self, tt, name: str, caption: str) -> None:
        """The screen of turbodoo in a real terminal (tui-test)."""
        stem, entry = self._entry(name, caption)
        await tt.screenshot(str(self.folder / entry["screen"]))
        (self.folder / entry["text"]).write_text(await tt.text() + "\n", encoding="utf-8")
        self._save(entry)
