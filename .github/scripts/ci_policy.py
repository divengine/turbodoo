#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, .github/scripts/ci_policy.py, dd1d00891f1e98bab93c8aa1c8ac1f696000568c;
# changes: Turbodoo's name; docs/ files the tests read (READ_BY_TESTS) are code.
"""Turbodoo's CI policy: which checks a change needs, and whether they all passed.

Three commands, used by .github/workflows/tests.yml (standard library only):

    ci_policy.py classify --base SHA --head SHA --tested SHA   # writes docs_only=, fast_forward=
    ci_policy.py gate                                           # NEEDS (toJSON(needs)), EVENT
    ci_policy.py docs [ROOT]                                    # the documentation checks

The rules:
- A pull request is *documentation-only* when every path it changes is in DOCS_ONLY,
  the old and the new path of a rename alike, and is an ordinary file before and after
  (git mode 100644, or absent): a symbolic link, a submodule or an executable under
  docs/ is code. Anything else, an empty diff, or any doubt (git failing, a path that
  cannot be read) means the full test matrix: classification fails closed.
- Nothing in Turbodoo reads its own docs/ but the files in READ_BY_TESTS (the tests
  read docs/third-party.md and the example workspaces): docs/ without them may skip the
  matrix. A change that makes something read more of docs/ belongs in READ_BY_TESTS.
- ``ci-ok`` passes only on explicit results: every job that applies must be
  ``success``; the test matrix may be ``skipped`` only on a documentation-only pull
  request. A missing, failed, cancelled or unexpected result fails it.
- On a pull request the head must contain its base (a fast-forward), so the tree the
  checks ran on (GitHub's merge commit) is the tree of the commit pushed to main.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

DOCS_ONLY = ("docs/",)  # path prefixes a documentation-only pull request may touch
READ_BY_TESTS = ("docs/third-party.md", "docs/architecture/examples/")  # docs/ the tests read: code
PLAIN = {"000000", "100644"}  # git modes of a documentation file: absent, or an ordinary file


# ------------------------------------------------------------------ classify
def changes(base: str, tested: str, cwd: str | None = None) -> list[tuple[str, str, str]] | None:
    """(path, mode before, mode after) for every path that differs between the base and
    the tested tree; a rename gives both its old and its new path (no rename
    detection). None when git fails or its output cannot be read."""
    try:
        out = subprocess.run(
            ["git", "-c", "core.quotepath=off", "diff", "--raw", "--no-renames", "--no-abbrev", "-z", base, tested],
            cwd=cwd, capture_output=True, check=True,
        ).stdout.decode("utf-8")
    except (OSError, subprocess.CalledProcessError, UnicodeDecodeError):
        return None
    fields = out.split("\0")
    if fields and fields[-1] == "":
        fields.pop()
    if len(fields) % 2:
        return None
    found = []
    for meta, path in zip(fields[::2], fields[1::2]):
        parts = meta.lstrip(":").split()
        if not meta.startswith(":") or len(parts) != 5 or not path:
            return None
        found.append((path, parts[0], parts[1]))
    return found


def changed_paths(base: str, tested: str, cwd: str | None = None) -> list[str] | None:
    found = changes(base, tested, cwd)
    return None if found is None else [path for path, _, _ in found]


def docs_only(changed: list[tuple[str, str, str]] | list[str] | None) -> bool:
    """True only for a non-empty list of changes all under DOCS_ONLY, each an ordinary
    file before and after (a bare path is taken as one); fail closed."""
    if not changed:
        return False
    for c in changed:
        path, before, after = (c, "100644", "100644") if isinstance(c, str) else c
        if not path.startswith(DOCS_ONLY) or path.startswith(READ_BY_TESTS) or ".." in path.split("/") or before not in PLAIN or after not in PLAIN:
            return False
    return True


def is_ancestor(base: str, head: str, cwd: str | None = None) -> bool:
    try:
        return subprocess.run(["git", "merge-base", "--is-ancestor", base, head], cwd=cwd).returncode == 0
    except OSError:
        return False


def same_tree(a: str, b: str, cwd: str | None = None) -> bool:
    try:
        trees = [subprocess.run(["git", "rev-parse", f"{x}^{{tree}}"], cwd=cwd, capture_output=True,
                                text=True, check=True).stdout.strip() for x in (a, b)]
    except (OSError, subprocess.CalledProcessError):
        return False
    return trees[0] == trees[1] and bool(trees[0])


# ---------------------------------------------------------------------- gate
# The jobs that test the code: each runs on every change but a documentation-only pull request.
# tests: the unit and integration matrix (Linux and Windows); acceptance: the user journeys
# (acceptance/journeys) and terminal: turbodoo in a real terminal (acceptance/terminal), both on Linux;
# web: turbodoo served to a browser (acceptance/web) by its installed launcher, and binary: the packaged
# executable served the same way, both on Linux and Windows.
TESTED_JOBS = ("tests", "acceptance", "terminal", "web", "binary")


def gate(event: str, needs: dict) -> list[str]:
    """What keeps ``ci-ok`` from passing (empty: it passes)."""
    problems: list[str] = []

    def result(job: str) -> str:
        return str((needs.get(job) or {}).get("result", "missing"))

    def output(job: str, key: str) -> str:
        return str(((needs.get(job) or {}).get("outputs") or {}).get(key, ""))

    if result("changes") != "success":
        problems.append(f"changes: {result('changes')}")
    if result("docs") != "success":
        problems.append(f"docs: {result('docs')}")
    pr = event == "pull_request"
    docs = output("changes", "docs_only") == "true" and pr  # anything but an explicit "true" is code
    for job in TESTED_JOBS:
        got = result(job)
        if docs:
            if got not in ("skipped", "success"):
                problems.append(f"{job}: {got} (documentation-only: skipped expected)")
        elif got != "success":
            problems.append(f"{job}: {got} (this change needs it)")
    if pr:
        if result("release-note") != "success":
            problems.append(f"release-note: {result('release-note')}")
        if output("changes", "fast_forward") != "true":
            problems.append("the head does not contain its base: rebase it onto main, so the tree tested is the commit pushed")
    return problems


# ---------------------------------------------------------------------- docs
LINK = re.compile(r"(?<!!)\[(?:[^\]\\]|\\.)*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
FENCE = re.compile(r"^(\s*)(`{3,}|~{3,})(.*)$")


def slug(heading: str) -> str:
    """GitHub's anchor for a heading: lower case, punctuation dropped, spaces to hyphens."""
    text = re.sub(r"<[^>]+>", "", heading)  # inline HTML
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)  # links: their text
    text = text.replace("`", "").strip().lower()
    text = "".join(c for c in text if c.isalnum() or c in " -_" or unicodedata.category(c).startswith("M"))
    return text.replace(" ", "-")


def _prose(lines: list[str]) -> tuple[list[tuple[int, str]], str]:
    """The lines outside fenced code blocks, numbered, and what is wrong with the fences ("" if nothing)."""
    out, fence, opened = [], None, 0
    for n, line in enumerate(lines, 1):
        m = FENCE.match(line)
        if fence is None and m:
            fence, opened = m.group(2), n
            continue
        if fence is not None:
            if m and m.group(2)[0] == fence[0] and len(m.group(2)) >= len(fence) and not m.group(3).strip():
                fence = None
            continue
        out.append((n, line))
    return out, (f"line {opened}: code fence {fence} never closed" if fence is not None else "")


def anchors(text: str) -> set[str]:
    seen: dict[str, int] = {}
    found = set(re.findall(r"<a\s+(?:name|id)=\"([^\"]+)\"", text))
    for _, line in _prose(text.splitlines())[0]:
        m = re.match(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$", line)
        if not m:
            continue
        base = slug(m.group(1))
        n = seen.get(base, 0)
        seen[base] = n + 1
        found.add(base if n == 0 else f"{base}-{n}")
    return found


def check_docs(root: Path, files: list[Path] | None = None) -> list[str]:
    """Problems in the documentation: symbolic links and other files that are not
    ordinary ones, encoding, unclosed fences, relative links and anchors that lead
    nowhere or out of the repository. Offline: external links are not fetched, and no
    symbolic link is followed."""
    root = root.resolve()
    problems: list[str] = []
    if files is None:
        files = []
        for top, dirs, names in os.walk(root / "docs", followlinks=False):
            for name in sorted(dirs + names):
                entry = Path(top) / name
                rel = entry.relative_to(root).as_posix()
                if entry.is_symlink():
                    problems.append(f"{rel}: a symbolic link (documentation holds ordinary files only)")
                elif name in names and not entry.is_file():
                    problems.append(f"{rel}: not an ordinary file")
                elif name in names and name.endswith(".md"):
                    files.append(entry)
            dirs[:] = [d for d in dirs if not (Path(top) / d).is_symlink()]
        files.sort()
    cache: dict[Path, set[str]] = {}

    def anchors_of(p: Path) -> set[str]:
        if p not in cache:
            cache[p] = anchors(p.read_text(encoding="utf-8"))
        return cache[p]

    for f in files:
        rel = f.relative_to(root).as_posix()
        raw = f.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            problems.append(f"{rel}: not UTF-8 ({exc})")
            continue
        bad = sorted({hex(ord(c)) for c in text if unicodedata.category(c) == "Cc" and c not in "\n\t\r"})
        if bad:
            problems.append(f"{rel}: control characters {', '.join(bad)}")
        prose, fences = _prose(text.splitlines())
        if fences:
            problems.append(f"{rel}: {fences}")
        for n, line in prose:
            for target in LINK.findall(re.sub(r"`[^`]*`", "", line)):
                if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.I):  # http:, mailto:, ...
                    continue
                path, _, frag = target.partition("#")
                dest = (f.parent / path).resolve() if path else f
                if path and not dest.is_relative_to(root):
                    problems.append(f"{rel}:{n}: {target}: outside the repository")
                    continue
                if not dest.exists():
                    problems.append(f"{rel}:{n}: {target}: no such file")
                    continue
                if frag and dest.suffix == ".md" and frag not in anchors_of(dest):
                    problems.append(f"{rel}:{n}: {target}: no heading #{frag}")
    return problems


# ----------------------------------------------------------------------- CLI
def _output(**values: str) -> None:
    lines = "".join(f"{k}={v}\n" for k, v in values.items())
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(lines)
    sys.stdout.write(lines)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv.pop(0) if argv else ""
    if cmd == "classify":
        args = dict(zip(argv[::2], argv[1::2]))
        base, head, tested = args.get("--base", ""), args.get("--head", ""), args.get("--tested", "")
        if not (base and head and tested):  # not a pull request, or something is missing: the full matrix
            _output(docs_only="false", fast_forward="false")
            return 0
        found = changes(base, tested)
        print("changed:", *([f"{b} {a} {p}" for p, b, a in found] if found is not None else ["<git failed>"]), sep="\n  ")
        ff = is_ancestor(base, head) and same_tree(head, tested)
        _output(docs_only="true" if docs_only(found) else "false", fast_forward="true" if ff else "false")
        return 0
    if cmd == "gate":
        try:
            needs = json.loads(os.environ.get("NEEDS", ""))
        except ValueError:
            needs = {}
        problems = gate(os.environ.get("EVENT", ""), needs if isinstance(needs, dict) else {})
        print(json.dumps(needs, indent=1))
        for p in problems:
            print(f"::error title=ci-ok::{p}")
        print("ci-ok: " + ("FAILED" if problems else "every check that applies passed"))
        return 1 if problems else 0
    if cmd == "docs":
        problems = check_docs(Path(argv[0] if argv else "."))
        for p in problems:
            print(f"::error title=docs::{p}")
        print(f"docs: {len(problems)} problem(s)")
        return 1 if problems else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
