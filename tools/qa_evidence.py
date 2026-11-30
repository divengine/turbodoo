# SPDX-License-Identifier: GPL-3.0-or-later
"""An evidence set for divengine/qa-evidence, cut from one CI run of the acceptance tests.

    python3 tools/qa_evidence.py RUN_ID --qa ../qa-evidence [--repo divengine/turbodoo]

From the run (with ``gh``, public data only) it takes:

- the pytest ``-v`` session of the ``Acceptance journeys (Linux)`` and ``Real terminal (Linux)`` jobs, cut
  from the jobs' logs, as ``logs/acceptance-journeys.txt`` and ``logs/real-terminal.txt``;
- the screens of the ``acceptance-checkpoints`` and ``terminal-checkpoints`` artifacts, as the run produced
  them, under ``cases/<ID>/``;
- the run, its attempt, its jobs, their results and times, the commit, and each case's title (the first line
  of its test's docstring at that commit) and result (from the log).

It writes ``projects/turbodoo/sets/<date>-<commit7>-acceptance-linux/`` with its ``manifest.json``
(qa-evidence's manifest version 1), adds the set to ``projects/turbodoo/README.md`` (made the first time,
with the project's row in the repository's README), and runs qa-evidence's validator on it. It commits
nothing and pushes nothing: the set is published through a pull request, reviewed as POLICY.md says.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJECT, SUITE = "turbodoo", "acceptance-linux"
JOBS = {"Acceptance journeys (Linux)": ("acceptance-journeys.txt", "acceptance-checkpoints"),
        "Real terminal (Linux)": ("real-terminal.txt", "terminal-checkpoints")}
STAMP = re.compile(r"^\ufeff?(?:\S+\t[^\t]*\t)?\d{4}-\d\d-\d\dT[\d:.]+Z ?")  # a log line's time (job, step)
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")  # pytest's colours, when the log has them
CASE = re.compile(r"test_(at|rt)_(\d{3})_")
MEDIA = {".txt": "text/plain", ".svg": "image/svg+xml", ".json": "application/json"}


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def session(log: str) -> str:
    """The pytest session in a job's log: from "test session starts" to its summary line."""
    lines = [ANSI.sub("", STAMP.sub("", line)) for line in log.splitlines()]
    start = next(i for i, line in enumerate(lines) if "test session starts" in line)
    end = next(i for i in range(len(lines) - 1, start, -1) if re.search(r"=+ .*(passed|failed).* in [\d.]+s", lines[i]))
    return "\n".join(lines[start:end + 1]) + "\n"


def case_of(name: str) -> str | None:
    found = CASE.search(name)
    return f"{found.group(1).upper()}-{found.group(2)}" if found else None


def title_of(commit: str, test: str) -> str:
    """The first line of the test file's docstring at ``commit``, without its ID."""
    text = subprocess.run(["git", "-C", str(ROOT), "show", f"{commit}:{test}"], check=True, capture_output=True,
                          text=True).stdout
    first = text.split('"""', 2)[1].strip().splitlines()[0]
    return re.sub(r"^[A-Z]{2}-\d{3} ", "", first).rstrip(".")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("run", type=int, help="the run of the tests workflow")
    parser.add_argument("--qa", type=Path, required=True, help="a clone of divengine/qa-evidence")
    parser.add_argument("--repo", default="divengine/turbodoo")
    args = parser.parse_args()
    run = json.loads(gh("api", f"repos/{args.repo}/actions/runs/{args.run}"))
    commit, attempt = run["head_sha"], run["run_attempt"]
    jobs = {j["name"]: j for j in json.loads(gh("api", f"repos/{args.repo}/actions/runs/{args.run}/attempts/"
                                                        f"{attempt}/jobs?per_page=100"))["jobs"] if j["name"] in JOBS}
    if set(jobs) != set(JOBS):
        sys.exit(f"the run has no {', '.join(sorted(set(JOBS) - set(jobs)))} job")
    started = min(j["started_at"] for j in jobs.values())
    finished = max(j["completed_at"] for j in jobs.values())
    name = f"{started[:10]}-{commit[:7]}-{SUITE}"
    folder = args.qa / "projects" / PROJECT / "sets" / name
    if folder.exists():
        sys.exit(f"{folder} exists: a set is never changed (a correction is a new set that supersedes it)")
    (folder / "logs").mkdir(parents=True)
    results: dict[str, tuple[str, str]] = {}  # case: (result, test file)
    files: list[dict] = []
    python = pytest = ""
    with tempfile.TemporaryDirectory() as work:
        for job_name, (log_name, artifact) in JOBS.items():
            job = jobs[job_name]
            text = session(gh("api", "--allow-escape-sequences", f"repos/{args.repo}/actions/jobs/{job['id']}/logs"))
            (folder / "logs" / log_name).write_text(text, encoding="utf-8")
            files.append({"path": f"logs/{log_name}", "description": f"The pytest -v session of the {job_name} "
                                                                     "job, cut from the run's public log"})
            found = re.search(r"Python ([\d.]+), pytest-([\d.]+)", text)
            if found:
                python, pytest = found.groups()
            for line in text.splitlines():
                hit = re.match(r"(acceptance/\S+\.py)::\S+ (PASSED|FAILED|ERROR|SKIPPED)", line)
                if hit and case_of(hit.group(1)):
                    results[case_of(hit.group(1))] = (hit.group(2).lower(), hit.group(1))
            target = Path(work) / artifact
            subprocess.run(["gh", "run", "download", str(args.run), "--repo", args.repo, "--name", artifact,
                            "--dir", str(target)], check=True, capture_output=True)
            for test_dir in sorted(p for p in target.iterdir() if p.is_dir()):
                case = case_of(test_dir.name)
                if case is None:
                    continue
                dest = folder / "cases" / case
                shutil.copytree(test_dir, dest)
                order = json.loads((dest / "checkpoints.json").read_text(encoding="utf-8"))["checkpoints"]
                for point in order:
                    for kind, key in (("screen as SVG (Textual's or tui-test's export)", "screen"),
                                      ("screen as text", "text")):
                        files.append({"path": f"cases/{case}/{point[key]}",
                                      "description": f"Checkpoint {point['order']}, {point['name']}: "
                                                     f"{point['caption']} ({kind})"})
                files.append({"path": f"cases/{case}/checkpoints.json",
                              "description": "The checkpoints' order, names and captions"})
    for entry in files:
        path = folder / entry["path"]
        entry.update(sha256=sha256(path), bytes=path.stat().st_size, media_type=MEDIA[path.suffix])
    cases = []
    for case, (result, test) in sorted(results.items()):
        case_files = [f["path"] for f in files if f["path"].startswith(f"cases/{case}/")]
        log = "logs/real-terminal.txt" if case.startswith("RT") else "logs/acceptance-journeys.txt"
        cases.append({"id": case, "title": title_of(commit, test), "result": result if result != "error" else "failed",
                      "files": [log, *case_files]})
    requirements = (ROOT / "acceptance" / "requirements.txt").read_text(encoding="utf-8")
    tools = {"pytest": pytest, **{m.group(1): m.group(2) for m in re.finditer(r"^([\w-]+)==([\d.]+)", requirements, re.M)}}
    passed = all(c["result"] == "passed" for c in cases) and all(j["conclusion"] == "success" for j in jobs.values())
    manifest = {
        "manifest_version": 1, "set": name, "project": PROJECT, "suite": SUITE,
        "subject": {"repository": args.repo, "commit": commit, "ref": run["head_branch"]},
        "catalogue": {"repository": args.repo, "path": "docs/acceptance-catalogue.md", "commit": commit},
        "execution": {"kind": "github-actions", "repository": args.repo, "workflow": run["name"], "run_id": args.run,
                      "run_attempt": attempt, "url": run["html_url"],
                      "jobs": [{"name": n, "result": jobs[n]["conclusion"], "url": jobs[n]["html_url"]} for n in JOBS]},
        "environment": {"os": "ubuntu-latest", "python": python, "tools": tools},
        "started_at": started, "finished_at": finished, "result": "passed" if passed else "failed",
        "supersedes": None,
        "notes": (f"The acceptance tests of Turbodoo, run in CI on Linux in strict mode ({run['event']} event). The "
                  "screens are the run's acceptance-checkpoints and terminal-checkpoints artifacts, published as "
                  "produced: each is a screen at a moment the scenario's own checks had just confirmed. The SVG "
                  "screens name the FiraCode web font (SIL Open Font License 1.1) by URL; the font is not included. "
                  "The journeys log also holds the checks of the tests' own support code "
                  "(test_support_checks.py), which are not catalogue cases."),
        "cases": cases, "files": files,
    }
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    index(args.qa, name, commit, args.repo, args.run, run["event"], cases)
    check = subprocess.run([sys.executable, "tools/validate.py", str(folder.relative_to(args.qa))], cwd=args.qa)
    print(f"{folder}: {len(cases)} cases, {len(files)} files, {'valid' if check.returncode == 0 else 'NOT VALID'}")
    sys.exit(check.returncode)


PAGE = """# turbodoo

[Turbodoo](https://github.com/divengine/turbodoo) is a terminal IDE for Odoo development.

## Cases

The case identifiers come from Turbodoo's acceptance catalogue, [docs/acceptance-catalogue.md](https://github.com/divengine/turbodoo/blob/main/docs/acceptance-catalogue.md), which also gives each case's preconditions, actions and expected results.

| Prefix | Layer |
|---|---|
| `AT-` | User journeys with Textual's Pilot |
| `RT-` | Turbodoo in a real terminal (tui-test) |

The acceptance tests run on Linux, in the `acceptance` and `terminal` jobs of Turbodoo's `tests` workflow. A set records one such run, cut from it by Turbodoo's `tools/qa_evidence.py`.

## Sets

| Set | Commit | Execution | Result |
|---|---|---|---|

## Removals

None.
"""


def index(qa: Path, name: str, commit: str, repo: str, run: int, event: str, cases: list[dict]) -> None:
    page = qa / "projects" / PROJECT / "README.md"
    if not page.exists():
        page.write_text(PAGE, encoding="utf-8")
        readme = qa / "README.md"
        text = readme.read_text(encoding="utf-8")
        row = f"| {PROJECT} | [{repo}](https://github.com/{repo}) | [projects/{PROJECT}](projects/{PROJECT}/README.md) |"
        if row not in text:
            lines = text.splitlines()
            last = max(i for i, line in enumerate(lines) if line.startswith("| ") and "projects/" in line)
            lines.insert(last + 1, row)
            readme.write_text("\n".join(lines) + "\n", encoding="utf-8")
    text = page.read_text(encoding="utf-8")
    passed = [c["id"] for c in cases if c["result"] == "passed"]
    row = (f"| [{name}](sets/{name}/manifest.json) | [{commit[:7]}](https://github.com/{repo}/commit/{commit}) | "
           f"[tests run {run}](https://github.com/{repo}/actions/runs/{run}), {event} to main | "
           f"{'passed' if len(passed) == len(cases) else 'failed'}: {', '.join(c['id'] for c in cases)}, "
           "with the screens at their checkpoints |")
    lines = text.split("\n")
    at = lines.index("|---|---|---|---|") + 1  # the Sets table: its rows follow the header
    while at < len(lines) and lines[at].startswith("|"):
        at += 1
    lines.insert(at, row)
    page.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
