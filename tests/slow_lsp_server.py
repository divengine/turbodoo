# SPDX-License-Identifier: GPL-3.0-or-later
"""A language server for tests that is slow on purpose, as basedpyright is on its first answers on a slow machine
(AT-030, divengine/turboframe#69).

``python slow_lsp_server.py DELAY LOG``: it answers completions one at a time, each after DELAY seconds, with
``Char`` and ``Chars``; with a negative DELAY it never answers them. A request cancelled (``$/cancelRequest``)
before its turn is not computed. LOG gets one line per completion: ``computed ID`` or ``skipped ID``.
Standard library only, so the tests need no server installed.
"""

import json
import queue
import sys
import threading
import time

DELAY = float(sys.argv[1])
LOG = sys.argv[2]
inp, out = sys.stdin.buffer, sys.stdout.buffer
cancelled: set = set()
requests: queue.Queue = queue.Queue()
write_lock = threading.Lock()


def read() -> dict | None:
    length = 0
    while True:
        line = inp.readline()
        if not line:
            return None
        line = line.strip()
        if not line:
            break
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":")[1])
    return json.loads(inp.read(length))


def send(message: dict) -> None:
    data = json.dumps(message).encode()
    with write_lock:
        out.write(b"Content-Length: %d\r\n\r\n" % len(data) + data)
        out.flush()


def log(text: str) -> None:
    with open(LOG, "a", encoding="utf-8") as file:
        file.write(text + "\n")


def complete() -> None:
    """One completion at a time, in the order asked, as a server busy with its analysis."""
    while True:
        mid = requests.get()
        if mid in cancelled:
            log(f"skipped {mid}")
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32800, "message": "cancelled"}})
            continue
        if DELAY < 0:
            continue  # never answers
        time.sleep(DELAY)
        log(f"computed {mid}")
        send({"jsonrpc": "2.0", "id": mid, "result": {"isIncomplete": False,
                                                      "items": [{"label": "Char"}, {"label": "Chars"}]}})


threading.Thread(target=complete, daemon=True).start()
while True:
    message = read()
    if message is None:
        sys.exit(0)
    method, mid = message.get("method"), message.get("id")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {"capabilities": {
            "textDocumentSync": 1, "completionProvider": {"triggerCharacters": ["."]}}}})
    elif method == "shutdown":
        send({"jsonrpc": "2.0", "id": mid, "result": None})
    elif method == "exit":
        sys.exit(0)
    elif method == "$/cancelRequest":
        cancelled.add(message["params"]["id"])
    elif method == "textDocument/completion":
        requests.put(mid)
    elif mid is not None:
        send({"jsonrpc": "2.0", "id": mid, "result": None})
