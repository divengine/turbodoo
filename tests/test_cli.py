# SPDX-License-Identifier: GPL-3.0-or-later
"""The command line: help, version, ``about``, exit codes, and no Textual outside the TUI."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

import turbodoo
from turbodoo.cli import main as cli
from turbodoo.services.about import about


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(list(argv), out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def test_version(capsys):
    assert cli.main(["--version"]) == cli.EXIT_OK
    assert capsys.readouterr().out.strip() == f"turbodoo {turbodoo.__version__}"


def test_help(capsys):
    assert cli.main(["--help"]) == cli.EXIT_OK
    text = capsys.readouterr().out
    assert "usage: turbodoo" in text and "about" in text and "tui" in text
    assert "--web" in text and "github.com/divengine/turbodoo/wiki" in text  # the web mode and the manual


def test_unknown_command_is_a_usage_error(capsys):
    assert cli.main(["no-such-command"]) == cli.EXIT_USAGE
    assert "invalid choice" in capsys.readouterr().err


def test_unknown_option_is_a_usage_error(capsys):
    assert cli.main(["about", "--no-such-option"]) == cli.EXIT_USAGE


def test_about_text():
    code, out, err = run("about")
    assert code == cli.EXIT_OK and not err
    assert out.splitlines()[0] == f"Turbodoo {turbodoo.__version__}"


def test_about_json_is_the_service_result():
    code, out, _err = run("about", "--json")
    assert code == cli.EXIT_OK
    assert json.loads(out) == about().to_dict()


def test_tui_without_a_terminal_fails_cleanly(monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    code, out, err = run("tui")
    assert code == cli.EXIT_FAILURE and not out
    assert "interactive terminal" in err


def test_no_command_means_the_tui(monkeypatch):
    called = []
    monkeypatch.setattr(cli, "run_tui", lambda err, path=None, palette=None, colors=None, setup=None, workspace=None: called.append(path) or cli.EXIT_OK)
    assert run()[0] == cli.EXIT_OK and called == [None]


def test_a_path_opens_the_tui_on_it(monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(cli, "run_tui", lambda err, path=None, palette=None, colors=None, setup=None, workspace=None: called.append(path) or cli.EXIT_OK)
    assert run(str(tmp_path))[0] == cli.EXIT_OK and run("tui", str(tmp_path))[0] == cli.EXIT_OK
    assert called == [tmp_path, tmp_path]


def test_the_tuis_options_work_without_its_name(monkeypatch, tmp_path):
    """``turbodoo --python PY PATH`` is ``turbodoo tui --python PY PATH`` (RT-002 found it refused)."""
    called = []
    monkeypatch.setattr(cli, "run_tui", lambda err, path=None, palette=None, colors=None, setup=None, **_:
                        called.append((path, setup.python)) or cli.EXIT_OK)
    assert run("--python", sys.executable, str(tmp_path))[0] == cli.EXIT_OK
    assert called == [(tmp_path, Path(sys.executable).absolute())]
    assert run("--no-such-option")[0] == cli.EXIT_USAGE


def test_a_missing_path_is_a_usage_error(tmp_path):
    code, _out, err = run("tui", str(tmp_path / "nope"))
    assert code == cli.EXIT_USAGE and "no such file or folder" in err


def test_ctrl_c_is_exit_130(monkeypatch):
    def interrupted(as_json, out):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "run_about", interrupted)
    assert run("about")[0] == cli.EXIT_INTERRUPTED


@pytest.mark.parametrize("argv", [["--version"], ["about", "--json"]])
def test_the_cli_never_loads_textual(argv):
    """Only the TUI needs Textual: the other commands start fast and work without a terminal."""
    probe = (
        "import sys, io\n"
        "from turbodoo.cli.main import main\n"
        "try:\n"
        f"    main({argv!r}, out=io.StringIO())\n"
        "except SystemExit:\n"
        "    pass\n"
        "loaded = sorted(m for m in sys.modules if m.split('.')[0] in ('textual', 'textual_vision', 'rich'))\n"
        "print('LOADED:' + ','.join(loaded))\n"
    )
    result = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=60, check=True)
    assert result.stdout.strip().splitlines()[-1] == "LOADED:"


def test_python_dash_m(tmp_path):
    result = subprocess.run([sys.executable, "-m", "turbodoo", "--version"], capture_output=True, text=True,
                            timeout=60)
    assert result.returncode == 0
    assert result.stdout.strip() == f"turbodoo {turbodoo.__version__}"
