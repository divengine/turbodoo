# SPDX-License-Identifier: GPL-3.0-or-later
"""Local source files: read them without altering a byte, save them without losing one.

Saving a file of the folder the user opened is the editor's ordinary work.
It has nothing to do with changing records in an Odoo database.

- A file is opened only if it is UTF-8 text. Binary or non-UTF-8 files are
  refused with a reason, never decoded with replacements: saving them would
  rewrite bytes the user never changed.
- A save writes a temporary file next to the target, then replaces the
  target. An interrupted save leaves the old file whole. The permissions are
  kept.
- A save first checks that the file on disk is still the one that was opened.
  If another program changed it, the save is refused (``ChangedOnDisk``), so
  the interface can ask before overwriting.
"""

from __future__ import annotations

import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

MAX_BYTES = 5_000_000  # larger files are not opened in the editor


class FileProblem(Exception):
    """A file could not be opened or saved; the message says why, for the user."""


class ChangedOnDisk(FileProblem):
    """The file changed on disk since it was opened or last saved."""


@dataclass(frozen=True)
class Stamp:
    """What the file on disk was when the editor read or wrote it."""

    mtime_ns: int
    size: int


@dataclass(frozen=True)
class SourceFile:
    path: Path
    text: str
    stamp: Stamp | None  # None: a new file, not on disk yet


def _stamp(path: Path) -> Stamp | None:
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    return Stamp(st.st_mtime_ns, st.st_size)


def read_source(path: Path) -> SourceFile:
    """The text of ``path``, exactly as on disk (newlines included)."""
    try:
        st = path.stat()
        if not stat.S_ISREG(st.st_mode):
            raise FileProblem(f"{path.name} is not a regular file")
        if st.st_size > MAX_BYTES:
            raise FileProblem(f"{path.name} is {st.st_size:,} bytes: larger than {MAX_BYTES:,}, not opened")
        data = path.read_bytes()
    except FileProblem:
        raise
    except OSError as exc:
        raise FileProblem(f"{path.name} cannot be read: {exc.strerror or exc}") from exc
    if b"\0" in data[:8192]:
        raise FileProblem(f"{path.name} looks binary: not opened")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FileProblem(f"{path.name} is not UTF-8 (byte {exc.start}): not opened, so that saving "
                          "cannot rewrite it") from exc
    # Python's universal newlines are not used: the text keeps \r\n if the file has it
    return SourceFile(path, text, Stamp(st.st_mtime_ns, st.st_size))


def changed_on_disk(path: Path, stamp: Stamp | None) -> bool:
    """The file on disk is not the one described by ``stamp`` (created, changed or deleted since)."""
    return _stamp(path) != stamp


def write_source(path: Path, text: str, *, expected: Stamp | None, overwrite: bool = False) -> SourceFile:
    """Save ``text`` to ``path``, atomically.

    ``expected`` is what the file was when it was read (None for a new one).
    If the disk no longer matches, ``ChangedOnDisk`` is raised unless
    ``overwrite`` says the user chose to replace it.
    """
    if not overwrite and changed_on_disk(path, expected):
        raise ChangedOnDisk(f"{path.name} was changed on disk by another program since it was opened")
    data = text.encode("utf-8")
    folder = path.parent
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        mode = None
    except OSError as exc:
        raise FileProblem(f"{path.name} cannot be saved: {exc.strerror or exc}") from exc
    try:
        fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".turbodoo-save", dir=folder)
    except OSError as exc:
        raise FileProblem(f"{path.name} cannot be saved in {folder}: {exc.strerror or exc}") from exc
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if mode is not None:
            os.chmod(temporary, mode)
        os.replace(temporary, path)
    except OSError as exc:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise FileProblem(f"{path.name} cannot be saved: {exc.strerror or exc}") from exc
    return SourceFile(path, text, _stamp(path))
