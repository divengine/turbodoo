# SPDX-License-Identifier: GPL-3.0-or-later
"""``turbodoo --web``: the command line hands the interface to TurboFrame's web mode (``turboframe.web``) after
reading Turbodoo's own options, so a mistake is said once on the terminal and not in every browser tab. The
browser scenarios themselves are acceptance/web."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from turbodoo.cli import main as cli


@pytest.fixture
def launched(monkeypatch):
    """What ``turboframe.web.launch`` was given; nothing is served and no TUI starts."""
    given = []
    monkeypatch.setattr(cli.web, "launch", lambda argv, title=None: given.append((argv, title)) or True)
    monkeypatch.setattr(cli, "run_tui", lambda *a, **k: pytest.fail("the terminal interface started"))
    return given


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(argv, out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def test_web_serves_the_tui_with_turbodoos_options_and_nothing_else_starts(launched, tmp_path: Path):
    code, _, err = run(["--web", "127.0.0.1:9090", "--res", "120x40", str(tmp_path), "--palette", "turbo-c"])
    assert (code, err) == (0, "")
    assert launched == [(["turbodoo", "--web=127.0.0.1:9090", "--res=120x40", "tui", str(tmp_path),
                          "--palette", "turbo-c"], "Turbodoo")]


def test_web_alone_and_with_tui_name_the_same_interface(launched, tmp_path: Path):
    assert run(["--web"])[0] == 0
    assert run(["tui", "--web=:9091", str(tmp_path)])[0] == 0
    assert launched[0][0] == ["turbodoo", "--web=127.0.0.1:8000", "tui"]
    assert launched[1][0] == ["turbodoo", "--web=127.0.0.1:9091", "tui", str(tmp_path)]


def test_without_web_turbodoo_reads_its_options_as_always(monkeypatch, tmp_path: Path):
    started = []
    monkeypatch.setattr(cli.web, "launch", lambda *a, **k: pytest.fail("served without --web"))
    monkeypatch.setattr(cli, "run_tui", lambda err, path, palette, colors, **k: started.append((path, palette)) or 0)
    assert run([str(tmp_path), "--palette", "turbo-c"])[0] == 0
    assert started == [(tmp_path, "turbo-c")]


@pytest.mark.parametrize("argv, said", [
    (["addons", "--web", ":9090"], "does not go with a command"),
    (["about", "--web"], "does not go with a command"),
    (["--res", "120x40"], "--res goes with --web"),
    (["--web", "10.0.0.5:9090"], "only this machine's addresses"),
    (["--web", ":9090", "--res", "9x9"], "--res 9x9"),
    (["--web", ":9090", "no-such-folder"], "no such file or folder"),
])
def test_web_mistakes_are_said_once_on_the_terminal(launched, argv, said):
    code, _, err = run(argv)
    assert code == 2 and said in err, err
    assert launched == []


def test_a_wrong_python_setup_is_said_before_serving(launched, tmp_path: Path):
    code, _, err = run(["--web", ":9090", str(tmp_path), "--odoo", str(tmp_path / "missing")])
    assert code == 2 and "missing" in err
    assert launched == []


def test_what_turboframe_refuses_is_the_exit_code(monkeypatch, tmp_path: Path):
    """The web extra missing or the port taken: TurboFrame prints why and exits 2; main returns it."""
    def refuse(argv, title=None):
        raise SystemExit(2)

    monkeypatch.setattr(cli.web, "launch", refuse)
    assert run(["--web", ":9090", str(tmp_path)])[0] == 2


def test_a_web_session_needs_no_terminal_of_its_own(monkeypatch, tmp_path: Path):
    """Each tab runs ``turbodoo tui ...`` with TurboFrame's variable set and no terminal: Textual draws through
    the page, so the check for an interactive terminal does not apply there."""
    import turbodoo.tui.app as tui_app

    ran = []
    monkeypatch.setattr(tui_app, "run", lambda path, **k: ran.append(path) or 0)
    monkeypatch.setattr("sys.stdin", io.StringIO())
    monkeypatch.delenv(cli.web.WEB_CHILD_ENV, raising=False)
    assert run(["tui", str(tmp_path)])[0] == 1  # no terminal: refused as always
    monkeypatch.setenv(cli.web.WEB_CHILD_ENV, "1")
    assert run(["tui", str(tmp_path)])[0] == 0
    assert ran == [tmp_path]


def test_the_help_names_web_and_res(capsys):
    assert cli.main(["tui", "--help"]) == 0
    out = capsys.readouterr().out
    assert "--web [HOST:]PORT" in out and "--res COLSxROWS|auto" in out and "127.0.0.1:8000" in out
