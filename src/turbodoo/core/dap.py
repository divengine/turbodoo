# SPDX-License-Identifier: GPL-3.0-or-later
"""The Debug Adapter Protocol's wire format, and the text of a command line (standard library only).

A DAP message is JSON after a ``Content-Length: N`` header and a blank line, as in the Language
Server Protocol. ``encode`` frames one; ``Framer`` takes bytes as they arrive and hands back the
messages that are complete.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys

_HEADER_END = b"\r\n\r\n"
_LENGTH = re.compile(rb"content-length\s*:\s*(\d+)", re.I)
# a line of a Python traceback: File "/path/x.py", line 12, in name
_TRACEBACK = re.compile(r'^\s*File "([^"]+)", line (\d+)')


class ProtocolError(ValueError):
    """The adapter sent something that is not a DAP message."""


def encode(message: dict) -> bytes:
    body = json.dumps(message, separators=(",", ":")).encode("utf-8")
    return b"Content-Length: %d\r\n\r\n" % len(body) + body


class Framer:
    """Bytes in, whole messages out (a message may come in pieces, or several in one piece)."""

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes) -> list[dict]:
        self._buffer += data
        messages = []
        while True:
            end = self._buffer.find(_HEADER_END)
            if end < 0:
                return messages
            match = _LENGTH.search(bytes(self._buffer[:end]))
            if match is None:
                raise ProtocolError(f"no Content-Length in {bytes(self._buffer[:end])[:80]!r}")
            start, length = end + len(_HEADER_END), int(match.group(1))
            if len(self._buffer) < start + length:
                return messages
            body = bytes(self._buffer[start:start + length])
            del self._buffer[:start + length]
            try:
                messages.append(json.loads(body))
            except ValueError as exc:
                raise ProtocolError(f"not JSON: {body[:80]!r}") from exc


def command_line(argv: list[str]) -> str:
    """``argv`` as the shell of this system would take it (what the user is shown before a launch)."""
    return subprocess.list2cmdline(argv) if sys.platform == "win32" else shlex.join(argv)


def split_arguments(text: str) -> list[str]:
    """Arguments typed on one line, as a shell splits them (quotes keep spaces)."""
    return shlex.split(text, posix=sys.platform != "win32")


def traceback_place(line: str) -> tuple[str, int] | None:
    """The file and line a traceback's ``File "…", line N`` names, else None."""
    match = _TRACEBACK.match(line)
    return (match.group(1), int(match.group(2))) if match else None
