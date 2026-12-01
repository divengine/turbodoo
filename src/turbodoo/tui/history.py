# SPDX-License-Identifier: GPL-3.0-or-later
"""The histories of the input lines (folders, file names, texts to find, line numbers...): TurboFrame's
(``turboframe.ui.history``), kept in Turbodoo's preferences under ``"history"`` so they outlive the session.

Importing this module gives TurboFrame the store; the dialogs import it before the first line is shown."""

from __future__ import annotations

from turboframe.ui.history import (
    MAX_ENTRIES,
    MAX_SHOWN,
    HistoryArrow,
    HistoryInput,
    HistoryList,
    add,
    entries,
    set_store,
)

from turbodoo.services import preferences

__all__ = ["MAX_ENTRIES", "MAX_SHOWN", "HistoryArrow", "HistoryInput", "HistoryList", "add", "entries"]

set_store(preferences)  # load() -> dict and save(dict): the preferences module is the store as it is
