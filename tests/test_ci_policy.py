# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, tests/test_ci_policy.py, dd1d00891f1e98bab93c8aa1c8ac1f696000568c;
# changes: Turbodoo's paths; docs/ that the tests read is code; TURBODOO_ACCEPTANCE_STRICT; the binary job's RT-004 and licenses.
"""The CI policy (.github/scripts/ci_policy.py): what a change is, what ci-ok accepts,
and the documentation checks. Everything that decides what is required fails closed."""
import importlib.util
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ci_policy", ROOT / ".github" / "scripts" / "ci_policy.py")
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)

OK = {"result": "success"}


def needs(tests="success", docs_only="false", ff="true", **over):
    """What ci-ok's needs look like; ``tests`` is the result of every job that tests the code."""
    n = {
        "changes": {"result": "success", "outputs": {"docs_only": docs_only, "fast_forward": ff}},
        "docs": OK, "release-note": OK,
        **{job: {"result": tests} for job in policy.TESTED_JOBS},
    }
    n.update(over)
    return n


# ------------------------------------------------------------------ classify
@pytest.mark.parametrize("paths, expected", [
    (["docs/vision.md"], True),
    (["docs/vision.md", "docs/sub/new.md"], True),
    ([], False),  # nothing changed: never "docs only"
    (None, False),  # git failed
    (["docs/vision.md", "README.md"], False),  # README is not in the allow-list (yet)
    (["docs/vision.md", "src/turbodoo/tui/app.py"], False),
    (["docs/third-party.md"], False),  # the licensing tests read it
    (["docs/architecture/examples/local-addons/.turbodoo/settings.json"], False),  # the workspace tests read them
    (["releases/0.1.0.md"], False),
    ([".github/workflows/tests.yml"], False),
    (["docs/../src/turbodoo/tui/app.py"], False),
    (["documentation.md"], False),  # a prefix of "docs", not docs/
    (["Docs/vision.md"], False),
])
def test_only_docs_is_documentation_only(paths, expected):
    assert policy.docs_only(paths) is expected


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "ci@example.invalid")
    git(tmp_path, "config", "user.name", "ci")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# A\n", encoding="utf-8")
    (tmp_path / "tool.py").write_text("x = 1\n", encoding="utf-8")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "base")
    return tmp_path


def commit(repo, message):
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", message)
    return git(repo, "rev-parse", "HEAD")


def test_a_rename_out_of_docs_counts_its_new_path(repo):
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "mv", "docs/a.md", "a.md")  # docs/a.md -> a.md: the new path is outside docs/
    head = commit(repo, "rename")
    paths = policy.changed_paths(base, head, cwd=repo)
    assert sorted(paths) == ["a.md", "docs/a.md"] and not policy.docs_only(paths)


def test_a_rename_into_docs_counts_its_old_path(repo):
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "mv", "tool.py", "docs/tool.py")  # code moved under docs/: still a code change
    head = commit(repo, "rename")
    assert not policy.docs_only(policy.changed_paths(base, head, cwd=repo))


def test_a_docs_change_is_docs_only_and_a_fast_forward(repo):
    base = git(repo, "rev-parse", "HEAD")
    (repo / "docs" / "a.md").write_text("# A\n\nMore.\n", encoding="utf-8")
    head = commit(repo, "docs")
    assert policy.docs_only(policy.changed_paths(base, head, cwd=repo))
    assert policy.is_ancestor(base, head, cwd=repo) and policy.same_tree(head, head, cwd=repo)


def test_git_failing_is_not_docs_only(repo):
    assert policy.changed_paths("0" * 40, "HEAD", cwd=repo) is None
    assert not policy.docs_only(policy.changed_paths("0" * 40, "HEAD", cwd=repo))


def test_a_head_behind_its_base_is_not_a_fast_forward(repo):
    start = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-qb", "topic")
    (repo / "docs" / "a.md").write_text("# A\n\nTopic.\n", encoding="utf-8")
    head = commit(repo, "topic")
    git(repo, "checkout", "-q", "main")
    (repo / "tool.py").write_text("x = 2\n", encoding="utf-8")
    base = commit(repo, "main moved")
    assert start != base and not policy.is_ancestor(base, head, cwd=repo)


def test_classify_outside_a_pull_request_is_the_full_matrix(capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    assert policy.main(["classify", "--base", "", "--head", "", "--tested", ""]) == 0
    assert capsys.readouterr().out == "docs_only=false\nfast_forward=false\n"


# ---------------------------------------------------------------------- gate
def test_a_code_change_needs_every_job():
    assert policy.gate("pull_request", needs()) == []


def test_the_tested_jobs_are_the_matrix_and_the_acceptance_jobs():
    assert policy.TESTED_JOBS == ("tests", "acceptance", "terminal", "web", "binary")


@pytest.mark.parametrize("job", ["tests", "acceptance", "terminal", "web", "binary"])
@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped", "missing"])
def test_a_code_change_without_any_tested_job_fails(job, result):
    n = needs()
    if result == "missing":
        del n[job]
    else:
        n[job] = {"result": result}
    problems = policy.gate("pull_request", n)
    assert problems and all(p.startswith(f"{job}:") for p in problems), problems
    assert policy.gate("push", n)  # main too


@pytest.mark.parametrize("job", ["tests", "acceptance", "terminal", "web", "binary"])
def test_docs_only_may_skip_each_tested_job_but_not_fail_it(job):
    for result in ("failure", "cancelled", "missing"):
        n = needs(tests="skipped", docs_only="true")
        if result == "missing":
            del n[job]
        else:
            n[job] = {"result": result}
        assert policy.gate("pull_request", n), (job, result)


def test_docs_only_may_skip_the_matrix_and_nothing_else():
    assert policy.gate("pull_request", needs(tests="skipped", docs_only="true")) == []
    assert policy.gate("pull_request", needs(tests="failure", docs_only="true"))
    assert policy.gate("pull_request", needs(tests="cancelled", docs_only="true"))
    assert policy.gate("pull_request", needs(tests="skipped", docs_only="true", docs={"result": "failure"}))
    assert policy.gate("pull_request", needs(tests="skipped", docs_only="true", docs={"result": "skipped"}))


@pytest.mark.parametrize("value", ["", "TRUE", "yes", "1", None])
def test_anything_but_an_explicit_true_is_code(value):
    assert policy.gate("pull_request", needs(tests="skipped", docs_only=value))


def test_a_failed_or_missing_classification_fails():
    n = needs()
    n["changes"] = {"result": "failure", "outputs": {}}
    assert policy.gate("pull_request", n)
    n = needs()
    del n["changes"]
    assert policy.gate("pull_request", n)
    assert policy.gate("pull_request", {})


def test_a_pull_request_needs_its_release_note_check_and_a_fast_forward():
    assert policy.gate("pull_request", needs(**{"release-note": {"result": "skipped"}}))
    assert any("rebase" in p for p in policy.gate("pull_request", needs(ff="false")))


def test_on_push_docs_only_is_ignored_and_the_release_note_is_not_needed():
    push = needs(tests="success", **{"release-note": {"result": "skipped"}})
    assert policy.gate("push", push) == []
    assert policy.gate("push", needs(tests="skipped", docs_only="true", **{"release-note": {"result": "skipped"}}))


def test_gate_command_reads_needs_and_fails_closed(monkeypatch, capsys):
    monkeypatch.setenv("EVENT", "pull_request")
    monkeypatch.setenv("NEEDS", "not json")
    assert policy.main(["gate"]) == 1
    assert "::error title=ci-ok::" in capsys.readouterr().out


# ---------------------------------------------------------------------- docs
def test_slug_follows_github():
    assert policy.slug("4.1 Mechanisms (Run, Debug)") == "41-mechanisms-run-debug"
    assert policy.slug("The `ci-ok` gate") == "the-ci-ok-gate"
    assert policy.slug("Función simulada") == "función-simulada"


def test_doc_checks_find_what_leads_nowhere(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("# A\n\n## Same\n\n## Same\n\n```\n[not](checked.md)\n```\n", encoding="utf-8")
    (docs / "b.md").write_text(
        "# B\n\n[ok](a.md#same-1) [ok](a.md#a) [ok](#b) [web](https://example.com/x#y) `[code](no.md)`\n"
        "[bad](a.md#none) [gone](gone.md) [out](../../etc/passwd)\n\n```mermaid\nflowchart\n",
        encoding="utf-8",
    )
    (docs / "c.md").write_bytes(b"# C\n\xff\n")
    problems = policy.check_docs(tmp_path)
    assert any("b.md:4: a.md#none" in p for p in problems)
    assert any("b.md:4: gone.md: no such file" in p for p in problems)
    assert any("outside the repository" in p for p in problems)
    assert any("never closed" in p for p in problems)
    assert any("c.md: not UTF-8" in p for p in problems)
    assert len(problems) == 5, problems


def test_the_repository_docs_pass():
    assert policy.check_docs(ROOT) == []


# ------------------------------------------------- the workflow keeps the policy
# A change under .github/ is never documentation-only, so it runs the full matrix and
# these tests: weakening the gate makes them fail, unless the same diff changes them too,
# in plain sight of its review.
WORKFLOW = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")


def job(name):
    m = re.search(rf"^  {re.escape(name)}:\n((?:    .*\n|\n)*)", WORKFLOW, re.M)
    assert m, f"no job {name}"
    return m.group(1)


def test_the_allow_list_is_docs_only():
    assert policy.DOCS_ONLY == ("docs/",)


def test_the_workflow_triggers_on_every_pull_request():
    on = WORKFLOW.split("\nconcurrency:")[0]
    assert re.search(r"^  pull_request:\s*$", on, re.M), "pull_request with no filter"
    assert "paths" not in on.split("pull_request:")[1], "no paths filter on pull requests"


def test_ci_ok_always_runs_and_needs_every_job():
    gate = job("ci-ok")
    assert re.search(r"^    if: always\(\)\s*$", gate, re.M)
    assert re.search(r"^    needs: \[changes, docs, tests, acceptance, terminal, web, binary, release-note\]\s*$", gate, re.M)
    assert "ci_policy.py gate" in gate and "toJSON(needs)" in gate
    assert "continue-on-error" not in WORKFLOW


@pytest.mark.parametrize("name", ["tests", "acceptance", "terminal", "web", "binary"])
def test_only_documentation_skips_a_tested_job(name):
    tested = job(name)
    assert re.search(r"^    needs: changes\s*$", tested, re.M)
    assert re.search(r"^    if: needs\.changes\.outputs\.docs_only != 'true'\s*$", tested, re.M)


def test_the_acceptance_jobs_run_on_linux_each_its_own_folder_and_nothing_twice():
    """acceptance/ is outside the tests job's testpaths, and each acceptance job names one folder."""
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r'^testpaths = \["tests"\]\s*$', pyproject, re.M)
    assert re.search(r"python -m pytest [^\n]*-o faulthandler_timeout=300\s*$", job("tests"), re.M)  # no folder named
    for name, folder in (("acceptance", "acceptance/journeys"), ("terminal", "acceptance/terminal")):
        body = job(name)
        assert re.search(r"^    runs-on: ubuntu-latest\s*$", body, re.M) and "matrix" not in body
        runs = re.findall(r"python -m pytest .*$", body, re.M)
        assert len(runs) == 1 and runs[0].rstrip().endswith(folder), runs
        assert 'TURBODOO_ACCEPTANCE_STRICT: "1"' in body  # a scenario that cannot run fails, never skips


def test_the_web_jobs_run_on_linux_and_windows_the_launcher_and_the_binary():
    """acceptance/web, strict, on both systems: once with the installed launcher, once with the executable, which
    also opens an Odoo shell in a real terminal (RT-004, Linux) and carries the console's license texts."""
    for name in ("web", "binary"):
        body = job(name)
        assert re.search(r"^        os: \[ubuntu-latest, windows-latest\]\s*$", body, re.M), name
        runs = [r.rstrip() for r in re.findall(r"python -m pytest .*$", body, re.M)]
        expected = 1 if name == "web" else 2
        assert len(runs) == expected and runs[-1].endswith("acceptance/web"), runs
        assert 'TURBODOO_ACCEPTANCE_STRICT: "1"' in body
    assert job("binary").count("acceptance/terminal/test_rt_004_odoo_shell.py") == 1
    assert "about --licenses" in job("binary")
    assert "TURBODOO_ACCEPTANCE_COMMAND" not in job("web")
    assert "packaging/turbodoo.spec" in job("binary") and "TURBODOO_ACCEPTANCE_COMMAND" in job("binary")


def test_only_documentation_skips_the_matrix():
    tests = job("tests")
    assert "ci_policy.py classify" in job("changes") and "ci_policy.py docs" in job("docs")
    assert not re.search(r"^    if:", job("docs"), re.M) and not re.search(r"^    if:", job("changes"), re.M)


# ------------------------------------- what may not pass as documentation
def test_a_plain_docs_edit_reports_its_modes(repo):
    base = git(repo, "rev-parse", "HEAD")
    (repo / "docs" / "a.md").write_text("# A\n\nEdited.\n", encoding="utf-8")
    head = commit(repo, "edit")
    assert policy.changes(base, head, cwd=repo) == [("docs/a.md", "100644", "100644")]
    assert policy.docs_only(policy.changes(base, head, cwd=repo))


def test_a_symlink_under_docs_is_code(repo):
    base = git(repo, "rev-parse", "HEAD")
    blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=repo, input="../tool.py",
                          capture_output=True, text=True, check=True).stdout.strip()
    git(repo, "update-index", "--add", "--cacheinfo", f"120000,{blob},docs/link.md")  # no symlink on disk needed
    git(repo, "commit", "-qm", "symlink")
    found = policy.changes(base, "HEAD", cwd=repo)
    assert found == [("docs/link.md", "000000", "120000")] and not policy.docs_only(found)


def test_a_submodule_under_docs_is_code(repo):
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},docs/sub")
    git(repo, "commit", "-qm", "gitlink")
    found = policy.changes(base, "HEAD", cwd=repo)
    assert found == [("docs/sub", "000000", "160000")] and not policy.docs_only(found)


def test_an_executable_under_docs_is_code(repo):
    base = git(repo, "rev-parse", "HEAD")
    (repo / "docs" / "run.md").write_text("# Run\n", encoding="utf-8")
    git(repo, "add", "--chmod=+x", "docs/run.md")
    git(repo, "commit", "-qm", "exec")
    found = policy.changes(base, "HEAD", cwd=repo)
    assert found == [("docs/run.md", "000000", "100755")] and not policy.docs_only(found)


def test_a_deleted_doc_is_documentation(repo):
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "rm", "-q", "docs/a.md")
    head = commit(repo, "delete")
    assert policy.changes(base, head, cwd=repo) == [("docs/a.md", "100644", "000000")]
    assert policy.docs_only(policy.changes(base, head, cwd=repo))


@pytest.mark.parametrize("entry", [("docs/a.md", "100644", "120000"), ("docs/a.md", "120000", "100644"),
                                   ("docs/a.md", "100644", "100755"), ("docs/a.md", "100644", "160000"),
                                   ("docs/a.md", "100644", "040000")])
def test_any_mode_but_a_plain_file_is_code(entry):
    assert not policy.docs_only([entry])


def test_a_sibling_folder_with_the_same_prefix_is_outside(tmp_path):
    # /x/repo and /x/repo-evil: a string prefix would take the second for the first
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    (tmp_path / "repo-evil").mkdir()
    (tmp_path / "repo-evil" / "a.md").write_text("# A\n", encoding="utf-8")
    (root / "docs" / "b.md").write_text("# B\n\n[x](../../repo-evil/a.md)\n", encoding="utf-8")
    assert policy.check_docs(root) == ["docs/b.md:3: ../../repo-evil/a.md: outside the repository"]


def _symlink(link, target, is_dir=False):
    try:
        os.symlink(target, link, target_is_directory=is_dir)
    except (OSError, NotImplementedError):
        pytest.skip("no symbolic links here")


def test_symlinks_in_docs_are_reported_and_not_followed(tmp_path):
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("# S\n\n[gone](nowhere.md)\n", encoding="utf-8")
    _symlink(root / "docs" / "file.md", outside / "secret.md")
    _symlink(root / "docs" / "folder", outside, is_dir=True)
    problems = policy.check_docs(root)
    assert sorted(problems) == ["docs/file.md: a symbolic link (documentation holds ordinary files only)",
                                "docs/folder: a symbolic link (documentation holds ordinary files only)"], problems


def test_a_link_through_a_symlink_out_of_the_repository_is_outside(tmp_path):
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    (tmp_path / "outside.md").write_text("# O\n", encoding="utf-8")
    _symlink(root / "inside.md", tmp_path / "outside.md")  # outside docs/, pointing out of the repository
    (root / "docs" / "b.md").write_text("# B\n\n[x](../inside.md)\n", encoding="utf-8")
    assert policy.check_docs(root) == ["docs/b.md:3: ../inside.md: outside the repository"]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no named pipes here")
def test_a_named_pipe_in_docs_is_reported_not_read(tmp_path):
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    os.mkfifo(root / "docs" / "pipe.md")  # reading it would block
    assert policy.check_docs(root) == ["docs/pipe.md: not an ordinary file"]
