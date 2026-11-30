# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, acceptance/conftest.py, dd1d00891f1e98bab93c8aa1c8ac1f696000568c;
# changes: TURBODOO_ variables; the language server and debugger preconditions instead of PHP and the generator example.
"""Fixtures of the acceptance tests (acceptance/journeys and acceptance/terminal).

Not collected by the unit and integration suite (``testpaths = ["tests"]``): this folder runs only
when it is named, ``pytest acceptance/journeys`` or ``pytest acceptance/terminal``.

On a failure, the test's evidence (the screen, the terminal's trace, the processes left) is kept
in ``$TURBODOO_ACCEPTANCE_ARTIFACTS/<test>/`` when that variable is set (CI uploads that folder),
and the path is printed. A scenario's checkpoints (its screens at meaningful moments) are kept
whatever the outcome in ``$TURBODOO_ACCEPTANCE_CHECKPOINTS/<test>/`` (:mod:`support.checkpoints`).
"""
from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import processes  # noqa: E402
from support.checkpoints import Checkpoints  # noqa: E402
from support.isolation import Sandbox, sandbox  # noqa: E402


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    setattr(item, f"report_{report.when}", report)


def mark_failed(node) -> None:
    """A failure found while the test ends (a fixture's teardown): its evidence is kept too."""
    node.acceptance_failed_in_teardown = True


@pytest.fixture
def evidence(request, tmp_path) -> Path:
    """A folder for what explains a failure. Copied out only when the test failed: in its setup,
    in its body, or in a fixture's teardown that found a problem (processes left behind).

    It is the first of the acceptance fixtures to start and the last to end, so every other
    fixture has written its evidence by the time it is copied."""
    folder = tmp_path / "evidence"
    folder.mkdir()
    yield folder
    failed = getattr(request.node, "acceptance_failed_in_teardown", False) or any(
        getattr(request.node, f"report_{when}", None) and getattr(request.node, f"report_{when}").failed
        for when in ("setup", "call"))
    target = os.environ.get("TURBODOO_ACCEPTANCE_ARTIFACTS")
    if failed and target and any(folder.iterdir()):
        dest = Path(target) / _folder_name(request.node.nodeid)
        shutil.copytree(folder, dest, dirs_exist_ok=True)
        print(f"\nevidence: {dest}")


def _folder_name(nodeid: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", nodeid)


@pytest.fixture
def checkpoint(request, evidence) -> Checkpoints:
    """The scenario's screens at its meaningful moments, kept whether it passes or fails.

    Ask for it after ``evidence``: on a failure, the checkpoints taken so far are part of the
    failure evidence too (they show how far the scenario got)."""
    folder = evidence.parent / "checkpoints"
    folder.mkdir()
    taken = Checkpoints(folder, request.node.nodeid)
    yield taken
    if not taken.taken:
        return
    shutil.copytree(folder, evidence / "checkpoints", dirs_exist_ok=True)
    target = os.environ.get("TURBODOO_ACCEPTANCE_CHECKPOINTS")
    if target:
        dest = Path(target) / _folder_name(request.node.nodeid)
        shutil.copytree(folder, dest, dirs_exist_ok=True)
        print(f"\ncheckpoints: {dest}")


def need(ok: bool, reason: str) -> None:
    """A scenario's precondition on the machine. Locally it is skipped without it; in CI
    (``TURBODOO_ACCEPTANCE_STRICT=1``) it fails, so a missing tool never passes as a skipped test."""
    if ok:
        return
    if os.environ.get("TURBODOO_ACCEPTANCE_STRICT") == "1":
        pytest.fail(f"cannot run: {reason}")
    pytest.skip(reason)


@pytest.fixture
def box(evidence, tmp_path) -> Sandbox:
    return sandbox(tmp_path)


@pytest.fixture
def language_server():
    """basedpyright, the Python language server (the ``[python]`` extra)."""
    from turbodoo.services import lsp
    need(lsp.find_server() is not None, "needs basedpyright (pip install -e '.[python]')")


@pytest.fixture
def debugpy():
    """debugpy, the Python debugger (the ``[python]`` extra), importable by this Python."""
    import importlib.util
    need(importlib.util.find_spec("debugpy") is not None, "needs debugpy (pip install -e '.[python]')")


@pytest.fixture
def no_process_left(request, box, evidence):
    """After the test: no process carrying this test's mark is alive. Those left are described in
    the evidence (``processes.txt``), the test is failed, and they are killed.

    Ask for it before ``terminal``: fixtures end in reverse order, so the terminal closes first."""
    yield
    left = processes.left_behind(box.run_id, evidence, timeout=10)
    if left:
        text = processes.describe(left)
        mark_failed(request.node)
        processes.kill(left)
        pytest.fail(f"processes left behind after the scenario:\n{text}")


@pytest.fixture
async def terminal(request, evidence):
    """A tui-test terminal for one test. On a failure, its trace and the screen go to the evidence."""
    try:
        import tui_test
    except ImportError:
        need(False, "needs pip install -r acceptance/requirements.txt (tui-test)")
    tt = tui_test.TuiTest(trace=tui_test.TraceOptions(mode="on-failure", directory=str(evidence / "trace")))
    try:
        yield tt
    finally:
        report = getattr(request.node, "report_call", None)
        failed = report is None or report.failed
        try:  # always: a later fixture (no_process_left) may still fail the test; copied only then
            (evidence / "screen.txt").write_text(await tt.text(), encoding="utf-8")
            await tt.screenshot(str(evidence / "screen.svg"))
        except Exception:  # the session may be gone: the evidence is best effort
            pass
        await tt.close(failed=failed)


def pytest_collection_modifyitems(items):
    """A scenario starts real servers and programs: five minutes each, not the unit tests' minute."""
    for item in items:
        if item.get_closest_marker("timeout") is None:
            item.add_marker(pytest.mark.timeout(300))
