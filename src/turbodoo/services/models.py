# SPDX-License-Identifier: GPL-3.0-or-later
"""The Odoo models of a folder of addons, from their Python source: read, parsed with ``ast``, never run.

``scan_models(root)`` scans the addons (``turbodoo.services.addons.scan``), reads each addon's Python files
(not its tests, migrations or static files) and builds a ``turbodoo.core.models.ModelIndex`` in the
addons' load order. Bounded: at most ``ModelBounds.max_files`` files and ``max_file_bytes`` each; a file
that does not mention ``_name`` or ``_inherit`` is not parsed (it cannot declare a model). A file that
cannot be read or parsed is listed in ``index.errors``; nothing stops the scan. A large folder (Odoo's
own addons: some 5,000 files) is parsed by a few processes, as parsing is CPU work; where processes cannot
be started the same work is done in this one.
"""

from __future__ import annotations

import multiprocessing
import os
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from turbodoo.core.addons import Inventory, load_order
from turbodoo.core.models import ModelDecl, ModelIndex, declarations
from turbodoo.services.addons import Bounds, scan

NOT_MODELS = ("migrations/", "upgrades/", "upgrade/", "static/")


@dataclass(frozen=True)
class ModelBounds:
    max_files: int = 30_000          # Python files read
    max_file_bytes: int = 2_000_000  # a larger file is skipped (and listed in the errors)
    processes: int = 8               # parsing processes for a large folder (1: none, in this process only)
    parallel_from: int = 400         # files: fewer are parsed here, where starting processes would cost more


@dataclass(frozen=True)
class ModelScan:
    root: Path               # the paths of the index are relative to it
    inventory: Inventory
    index: ModelIndex
    files_read: int
    files_parsed: int
    seconds: float

    def source(self, relative: str) -> Path:
        return self.root / relative


def _read_and_parse(path: str, module: str, relative: str, max_bytes: int) -> tuple[list[ModelDecl], str | None, bool]:
    """One file: its model classes, its problem, and whether it was parsed (it mentions a model)."""
    try:
        if os.stat(path).st_size > max_bytes:
            return [], f"{relative}: larger than {max_bytes // 1_000_000} MB, not read", False
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError as exc:
        return [], f"{relative}: {exc.strerror or exc}", False
    if b"_name" not in data and b"_inherit" not in data:
        return [], None, False
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return [], f"{relative}: not UTF-8 text", False
    found, error = declarations(text, module, relative)
    return found, error, True


def _parse_chunk(jobs: list[tuple[str, str, str]], max_bytes: int) -> list[tuple[list[ModelDecl], str | None, bool]]:
    return [_read_and_parse(path, module, relative, max_bytes) for path, module, relative in jobs]


def _in_processes(jobs: list[tuple[str, str, str]], bounds: ModelBounds):
    """The jobs parsed by up to ``bounds.processes`` processes (parsing is CPU work: threads would not help);
    None when processes cannot be used here (then the caller parses them itself)."""
    workers = min(bounds.processes, os.cpu_count() or 1)
    if workers < 2 or len(jobs) < bounds.parallel_from:
        return None
    size = max(50, len(jobs) // (workers * 4))
    chunks = [jobs[i:i + size] for i in range(0, len(jobs), size)]
    try:
        # spawn: a fresh interpreter that imports this module only (never a fork of the interface's threads)
        with ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn")) as pool:
            return [r for chunk in pool.map(_parse_chunk, chunks, [bounds.max_file_bytes] * len(chunks)) for r in chunk]
    except Exception:  # noqa: BLE001 - no process could be started here (a sandbox, replaced standard streams...)
        return None


def scan_models(root: Path, inventory: Inventory | None = None, bounds: ModelBounds = ModelBounds(),
                addon_bounds: Bounds = Bounds()) -> ModelScan:
    started = time.perf_counter()
    inventory = inventory if inventory is not None else scan(root, addon_bounds)
    base = Path(inventory.root)
    jobs: list[tuple[str, str, str]] = []
    truncated = inventory.truncated
    for addon in inventory.addons:
        for file in addon.files["python"]:
            if file == "__manifest__.py" or file.startswith(NOT_MODELS):
                continue
            if len(jobs) >= bounds.max_files:
                truncated = True
                break
            relative = f"{addon.path}/{file}" if addon.path else file
            jobs.append((str(base / relative), addon.name, relative))
    results = _in_processes(jobs, bounds)
    if results is None:
        results = _parse_chunk(jobs, bounds.max_file_bytes)
    decls: list[ModelDecl] = []
    errors: list[str] = []
    parsed = 0
    for found, error, was_parsed in results:
        decls.extend(found)
        parsed += was_parsed
        if error is not None:
            errors.append(error)
    index = ModelIndex.build(decls, load_order(inventory), errors, truncated)
    return ModelScan(base, inventory, index, len(jobs), parsed, time.perf_counter() - started)
