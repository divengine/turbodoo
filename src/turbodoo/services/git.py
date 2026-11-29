# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/run/git.py, ecad7e0b70df57a09eba89454430cb8191ffa5a5;
# changes: Turbodoo's names; left out: discard, switch, branches (list, create, delete), fetch, pull, push,
# merge and its abort, stashes, amend - this slice changes nothing but the index and new commits;
# a cancelled run's gather error is read (no warning when the app closes during git).
"""Git for the open folder (UI-independent): what changed, the history, and git's own commands.

Turbodoo runs the ``git`` of the system for everything, as a person would in a
terminal: it reads what git prints in its machine formats (``status
--porcelain=v2``, ``log`` with separators) and lets git do every change it
makes (``add``, ``restore --staged``, ``commit``), with its output line by line.

This first slice only reads, stages, unstages and commits: nothing here
discards changes, rewrites history, switches or deletes branches, merges,
stashes or talks to a remote.

git never asks anything here: there is no terminal to answer it. Its own
prompts are off (``GIT_TERMINAL_PROMPT=0``) and, on Linux and macOS, it runs in
a session of its own, so ssh cannot ask for a passphrase on Turbodoo's screen:
a remote that needs one fails and says so (an ssh agent or a credential
helper answers for you).
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from turbodoo.i18n import _
from turbodoo.services import children

MAX_DIFF_LINES = 20000  # a longer diff is cut there (the rest is not shown)
SEP = "\x1f"  # between the fields git prints for us (str.splitlines() would cut at \x1e: see lines())
REC = "\x1e"  # before each commit of the log (the graph is before it)


def lines(text: str) -> list[str]:
    """The lines of git's output: only \n ends one (str.splitlines() also cuts at the separators)."""
    out = text.split("\n")
    if out and out[-1] == "":
        out.pop()
    return [line.removesuffix("\r") for line in out]


class GitError(RuntimeError):
    """git could not do it (not found, or it failed: the message is git's)."""


def program() -> str | None:
    """The git command, or None when it is not installed."""
    return shutil.which("git")


def find_root(path: Path) -> Path | None:
    """The repository holding ``path`` (the folder with ``.git``), or None. Without running git."""
    try:
        here = path.resolve()
    except OSError:
        return None
    for folder in (here, *here.parents):
        if (folder / ".git").exists():
            return folder
    return None


@dataclass(frozen=True)
class Result:
    code: int
    output: str

    @property
    def ok(self) -> bool:
        return self.code == 0


def _env() -> dict[str, str]:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "PAGER": "cat", "GCM_INTERACTIVE": "never"}
    env.pop("GIT_DIR", None)  # the repository is the one of cwd
    env.pop("GIT_WORK_TREE", None)
    return env


def _options() -> dict:
    options = children.options()
    if sys.platform != "win32":
        options["start_new_session"] = True  # no terminal of Turbodoo's for ssh to ask on
    return options


BASE = ["-c", "core.quotepath=false", "-c", "color.ui=false", "--no-pager"]


async def run(args: list[str], cwd: Path, on_line: Callable[[str], None] | None = None,
              on_progress: Callable[[str], None] | None = None, stdin: str | None = None,
              timeout: float | None = None) -> Result:
    """``git args`` in ``cwd``. Its output (both streams) goes line by line to ``on_line``;
    the lines git rewrites in place (``Receiving objects: 45%``) go to ``on_progress``.
    Cancelling the task stops git."""
    git = program()
    if git is None:
        raise GitError(_('git was not found: install it (https://git-scm.com) and start Turbodoo again'))
    try:
        proc = children.track(await asyncio.create_subprocess_exec(
            git, *BASE, *args, cwd=str(cwd), env=_env(),
            stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, **_options(),
        ))
    except OSError as exc:
        raise GitError(_('git could not start: {exc}').format(exc=exc)) from None
    output: list[str] = []

    async def feed() -> None:
        if stdin is not None and proc.stdin is not None:
            proc.stdin.write(stdin.encode("utf-8"))
            await proc.stdin.drain()
            proc.stdin.close()

    async def pump() -> None:
        assert proc.stdout is not None
        pending = b""
        while True:
            chunk = await proc.stdout.read(4096)
            if not chunk:
                break
            pending += chunk
            while True:
                match = re.search(rb"[\r\n]", pending)
                if match is None:
                    break
                end = match.start()
                text = pending[:end].decode("utf-8", "replace")
                ending = pending[end:end + 1]
                pending = pending[end + 1:]
                if ending == b"\r":
                    if pending.startswith(b"\n"):  # \r\n: a whole line
                        pending = pending[1:]
                    else:
                        if text and on_progress is not None:
                            on_progress(text)
                        continue
                output.append(text)
                if on_line is not None:
                    on_line(text)
        if pending:
            text = pending.decode("utf-8", "replace")
            output.append(text)
            if on_line is not None:
                on_line(text)

    gathered = asyncio.gather(feed(), pump(), proc.wait())
    # a cancelled run (the app closing during git) leaves the gather's error unread: read it, quietly
    gathered.add_done_callback(lambda done: done.cancelled() or done.exception())
    try:
        await asyncio.wait_for(gathered, timeout)
    except (asyncio.CancelledError, TimeoutError):
        children.kill(proc)
        await asyncio.shield(proc.wait())
        raise
    return Result(proc.returncode or 0, "\n".join(output))


async def capture(args: list[str], cwd: Path, timeout: float = 60.0) -> str:
    """What ``git args`` prints; GitError (with git's message) when it fails."""
    result = await run(args, cwd, timeout=timeout)
    if not result.ok:
        raise GitError(result.output.strip() or _('git {command} failed').format(command=args[0]))
    return result.output


async def must(args: list[str], cwd: Path, stdin: str | None = None) -> str:
    """Run a change (``add``, ``switch``...): GitError with git's message when it fails."""
    result = await run(args, cwd, stdin=stdin, timeout=120.0)
    if not result.ok:
        raise GitError(result.output.strip() or _('git {command} failed').format(command=args[0]))
    return result.output


# ------------------------------------------------------------------ status
@dataclass(frozen=True)
class Change:
    """A file in one of the areas: ``staged`` (in the index), ``changes`` (the working
    tree), ``untracked`` or ``conflicts``. ``code``: git's letter (M, A, D, R, C, T, U, ?)."""

    area: str
    path: str  # relative to the repository, with /
    code: str
    orig: str = ""  # a rename's or a copy's old path


@dataclass
class Status:
    branch: str = ""  # "" when detached
    oid: str = ""  # "" before the first commit
    upstream: str = ""
    ahead: int = 0
    behind: int = 0
    changes: list[Change] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)  # what .gitignore leaves out (a folder ends in /)

    @property
    def detached(self) -> bool:
        return not self.branch

    def area(self, name: str) -> list[Change]:
        return [c for c in self.changes if c.area == name]

    @property
    def clean(self) -> bool:
        return not self.changes


def parse_status(text: str) -> Status:
    """``git status --porcelain=v2 --branch -z``."""
    status = Status()
    fields = text.split("\0")
    i = 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if not entry:
            continue
        if entry.startswith("# "):
            key, _sep, value = entry[2:].partition(" ")
            if key == "branch.oid":
                status.oid = "" if value == "(initial)" else value
            elif key == "branch.head":
                status.branch = "" if value == "(detached)" else value
            elif key == "branch.upstream":
                status.upstream = value
            elif key == "branch.ab":
                ahead, _sep, behind = value.partition(" ")
                status.ahead, status.behind = int(ahead.lstrip("+") or 0), int(behind.lstrip("-") or 0)
            continue
        kind = entry[0]
        if kind == "?":
            status.changes.append(Change("untracked", entry[2:], "?"))
        elif kind == "!":
            status.ignored.append(entry[2:])
        elif kind == "1":
            parts = entry.split(" ", 8)
            _add(status, parts[1], parts[8])
        elif kind == "2":
            parts = entry.split(" ", 9)
            orig = fields[i] if i < len(fields) else ""
            i += 1
            _add(status, parts[1], parts[9], orig)
        elif kind == "u":
            parts = entry.split(" ", 10)
            status.changes.append(Change("conflicts", parts[10], "U"))
    return status


def _add(status: Status, xy: str, path: str, orig: str = "") -> None:
    x, y = xy[0], xy[1]
    if x != ".":
        status.changes.append(Change("staged", path, x, orig))
    if y != ".":
        status.changes.append(Change("changes", path, y, orig if x == "." else ""))


async def status(root: Path, ignored: bool = False) -> Status:
    """What changed; with ``ignored``, also what .gitignore leaves out (a whole ignored folder
    is one entry, ``vendor/``)."""
    args = ["--no-optional-locks", "status", "--porcelain=v2", "--branch", "-z", "--untracked-files=all"]
    out = await capture([*args, *(["--ignored=matching"] if ignored else [])], root)
    return parse_status(out)


def marks(status: Status, root: Path) -> tuple[dict[Path, str], set[Path], set[Path]]:
    """For the project window: each changed file's letter (a conflict first, then the
    working tree's, then the index's), the folders that hold changes, the ignored paths."""
    files: dict[Path, str] = {}
    rank = {"conflicts": 0, "untracked": 1, "changes": 2, "staged": 3}
    best: dict[Path, int] = {}
    for change in status.changes:
        path = root / change.path
        if rank[change.area] < best.get(path, 9):
            best[path] = rank[change.area]
            files[path] = change.code
    folders: set[Path] = set()
    for path in files:
        for parent in path.parents:
            if parent == root or root not in parent.parents:
                break
            folders.add(parent)
    ignored = {root / entry.rstrip("/") for entry in status.ignored}
    return files, folders, ignored


# ------------------------------------------------------------------ history
@dataclass(frozen=True)
class Commit:
    """A row of the log: the graph's drawing at its left, then the commit (none on a
    row that only carries the graph's lines on)."""

    graph: str
    oid: str = ""
    short: str = ""
    parents: tuple[str, ...] = ()
    author: str = ""
    email: str = ""
    time: int = 0
    refs: tuple[str, ...] = ()
    subject: str = ""


LOG_FORMAT = REC + SEP.join(["%H", "%h", "%P", "%an", "%ae", "%at", "%D", "%s"])


def parse_log(text: str) -> list[Commit]:
    """``git log --graph --format=LOG_FORMAT``."""
    rows = []
    for line in lines(text):
        graph, sep, rest = line.partition(REC)
        if not sep:
            if line.strip():
                rows.append(Commit(graph=line.rstrip()))
            continue
        parts = rest.split(SEP)
        if len(parts) < 8:
            continue
        oid, short, parents, author, email, at, refs, subject = parts[:8]
        rows.append(Commit(
            graph=graph.rstrip(), oid=oid, short=short, parents=tuple(parents.split()), author=author, email=email,
            time=int(at or 0), refs=tuple(r.strip() for r in refs.split(",") if r.strip()), subject=subject,
        ))
    return rows


async def log(root: Path, limit: int = 400, path: str | None = None, everything: bool = True) -> list[Commit]:
    """The history, newest first, with its graph: every branch and tag (``everything``) or the current one;
    only the commits that touched ``path`` when it is given (following its renames)."""
    args = ["log", "--graph", f"--format={LOG_FORMAT}", f"--max-count={limit}"]
    if path:
        args = ["log", f"--format={LOG_FORMAT}", f"--max-count={limit}", "--follow", "--", path]
    elif everything:
        args += ["--exclude=refs/stash", "--all"]  # the stashes have their own place (Branches), not the graph
    try:
        return parse_log(await capture(args, root))
    except GitError as exc:
        if "does not have any commits" in str(exc) or "bad default revision" in str(exc):
            return []
        raise


@dataclass(frozen=True)
class Details:
    message: str
    committer: str
    committed: int
    files: list[tuple[str, str]]  # (code, path): what the commit changed (a merge: against its first parent)


async def details(root: Path, oid: str) -> Details:
    head = await capture(["show", "-s", f"--format=%cn <%ce>{SEP}%ct{SEP}%B", oid], root)
    committer, _sep, rest = head.partition(SEP)
    when, _sep, message = rest.partition(SEP)
    names = await capture(["show", "--format=", "--name-status", "-z", "--diff-merges=first-parent", oid], root)
    files: list[tuple[str, str]] = []
    parts = names.strip("\0\n").split("\0")
    i = 0
    while i < len(parts):
        code = parts[i].strip()
        i += 1
        if not code:
            continue
        if code[0] in "RC" and i + 1 < len(parts):
            files.append((code[0], f"{parts[i]} -> {parts[i + 1]}"))
            i += 2
        elif i < len(parts):
            files.append((code[0], parts[i]))
            i += 1
    return Details(message.strip(), committer, int(when or 0), files)


# ------------------------------------------------------------------ blame
@dataclass(frozen=True)
class BlameLine:
    """A line of a file and the commit that last changed it (``oid`` all zeros: not committed yet)."""

    oid: str
    author: str
    time: int
    summary: str
    text: str

    @property
    def committed(self) -> bool:
        return self.oid.strip("0") != ""


def parse_blame(text: str) -> list[BlameLine]:
    """``git blame --porcelain``: a header per line, the commit's details the first time it comes."""
    out: list[BlameLine] = []
    info: dict[str, dict[str, str]] = {}
    oid = ""
    for line in lines(text):
        if line.startswith("\t"):
            d = info.get(oid, {})
            out.append(BlameLine(oid, d.get("author", ""), int(d.get("author-time", "0") or 0), d.get("summary", ""), line[1:]))
            continue
        head, _sep, rest = line.partition(" ")
        if len(head) == 40 and all(c in "0123456789abcdef" for c in head):
            oid = head
            info.setdefault(oid, {})
        elif oid:
            info[oid][head] = rest
    return out


async def blame(root: Path, path: str, contents: str | None = None) -> list[BlameLine]:
    """Who changed each line last; with ``contents`` (an editor's unsaved text), of that text."""
    args = ["blame", "--porcelain", *(["--contents", "-"] if contents is not None else []), "--", path]
    result = await run(args, root, stdin=contents, timeout=120.0)
    if not result.ok:
        raise GitError(result.output.strip() or _('git blame failed'))
    return parse_blame(result.output)


# ------------------------------------------------------------------ diffs
async def diff_of(root: Path, change: Change) -> str:
    """What changed in a file: the index against HEAD (staged), the working tree
    against the index (changes, conflicts), or the whole new file (untracked)."""
    if change.area == "untracked":
        return new_file_diff(root, change.path)
    args = ["diff", "--no-ext-diff", "--find-renames"]
    if change.area == "staged":
        args.append("--cached")
    return _cut(await capture([*args, "--", change.path, *([change.orig] if change.orig else [])], root))


async def diff_of_commit(root: Path, oid: str, path: str | None = None) -> str:
    """A commit: its header, the files it changed and their diff (a merge: against its first parent)."""
    args = ["show", "--no-ext-diff", "--format=fuller", "--stat", "--patch", "--diff-merges=first-parent", oid]
    return _cut(await capture([*args, *(["--", path] if path else [])], root))


async def head_text(root: Path, path: str) -> str | None:
    """The file as the last commit has it (None: not in it, or no commit yet)."""
    result = await run(["show", f"HEAD:{path}"], root, timeout=30.0)
    return result.output + "\n" if result.ok else None


def line_changes(old: str, new: str) -> dict[int, str]:
    """The rows of ``new`` (0-based) that differ from ``old``: ``add`` (new lines), ``mod``
    (changed ones) and ``del`` (lines were removed just before this row; after the last
    row, on the last one)."""
    import difflib

    a, b = old.splitlines(), new.splitlines()
    rows: dict[int, str] = {}
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "insert":
            rows.update({j: "add" for j in range(j1, j2)})
        elif tag == "replace":  # as many changed as there were, the rest new
            rows.update({j: "mod" if j - j1 < i2 - i1 else "add" for j in range(j1, j2)})
        elif tag == "delete" and b:
            rows.setdefault(min(j1, len(b) - 1), "del")
    return rows


def new_file_diff(root: Path, path: str) -> str:
    """The diff git would show for a new file (``git diff`` does not show untracked ones)."""
    file = root / path
    header = f"diff --git a/{path} b/{path}\nnew file\n--- /dev/null\n+++ b/{path}\n"
    try:
        data = file.read_bytes() if file.is_file() else b""
    except OSError as exc:
        return header + f"({exc})\n"
    if b"\0" in data[:8000]:
        return f"diff --git a/{path} b/{path}\nnew file\nBinary files /dev/null and b/{path} differ\n"
    rows = data.decode("utf-8", "replace").splitlines()
    if not rows:
        return header
    return _cut(header + f"@@ -0,0 +1,{len(rows)} @@\n" + "".join(f"+{line}\n" for line in rows))


def _cut(text: str) -> str:
    rows = lines(text)
    if len(rows) <= MAX_DIFF_LINES:
        return text
    rest = len(rows) - MAX_DIFF_LINES
    return "\n".join(rows[:MAX_DIFF_LINES]) + "\n" + _('... {count} more lines not shown').format(count=rest) + "\n"


@dataclass
class DiffLine:
    kind: str  # " " context, "-" removed, "+" added, "\\" a note (no newline at the end)
    text: str
    old: int | None = None  # its number before / after
    new: int | None = None


@dataclass
class Hunk:
    header: str  # what follows the @@ ... @@: the function or section it is in
    old_start: int
    new_start: int
    lines: list[DiffLine] = field(default_factory=list)


@dataclass
class DiffFile:
    old_path: str
    new_path: str
    status: str = "modified"  # modified, added, deleted, renamed, binary, mode
    hunks: list[Hunk] = field(default_factory=list)

    @property
    def path(self) -> str:
        return self.new_path if self.status != "deleted" else self.old_path

    @property
    def added(self) -> int:
        return sum(1 for h in self.hunks for line in h.lines if line.kind == "+")

    @property
    def removed(self) -> int:
        return sum(1 for h in self.hunks for line in h.lines if line.kind == "-")


@dataclass
class Diff:
    preamble: list[str]  # a commit's header, message and stat, before the files
    files: list[DiffFile]


def _strip_prefix(path: str) -> str:
    path = path.strip()
    if path.startswith('"') and path.endswith('"'):
        path = path[1:-1]
    return path[2:] if path[:2] in ("a/", "b/") else path


def parse_diff(text: str) -> Diff:
    """git's unified diff (``diff``, ``show``) as files, hunks and numbered lines."""
    preamble: list[str] = []
    files: list[DiffFile] = []
    current: DiffFile | None = None
    hunk: Hunk | None = None
    old_left = new_left = 0
    old_no = new_no = 0
    for line in lines(text):
        if hunk is not None and (old_left > 0 or new_left > 0) and line[:1] not in (" ", "+", "-", "\\", ""):
            old_left = new_left = 0  # the counts were wrong: the hunk ended
        if hunk is not None and (old_left > 0 or new_left > 0):
            first = line[:1]
            if first == "+":
                hunk.lines.append(DiffLine("+", line[1:], None, new_no))
                new_no += 1
                new_left -= 1
                continue
            if first == "-":
                hunk.lines.append(DiffLine("-", line[1:], old_no, None))
                old_no += 1
                old_left -= 1
                continue
            if first == "\\":
                hunk.lines.append(DiffLine("\\", line[1:].strip()))
                continue
            hunk.lines.append(DiffLine(" ", line[1:], old_no, new_no))
            old_no += 1
            new_no += 1
            old_left -= 1
            new_left -= 1
            continue
        if line.startswith("\\") and hunk is not None:
            hunk.lines.append(DiffLine("\\", line[1:].strip()))
            continue
        if line.startswith("diff --git "):
            rest = line[len("diff --git "):]
            half = rest.find(" b/")
            a, b = (rest[:half], rest[half + 1:]) if half >= 0 else (rest, rest)
            current = DiffFile(_strip_prefix(a), _strip_prefix(b))
            files.append(current)
            hunk = None
            continue
        if current is None:
            preamble.append(line)
            continue
        match = HUNK.match(line)
        if match:
            old_no, new_no = int(match.group(1)), int(match.group(3))
            old_left = int(match.group(2)) if match.group(2) is not None else 1
            new_left = int(match.group(4)) if match.group(4) is not None else 1
            hunk = Hunk(line[match.end():].strip(), old_no, new_no)
            current.hunks.append(hunk)
        elif line.startswith(("new file", "--- /dev/null")):
            current.status = "added"
        elif line.startswith(("deleted file", "+++ /dev/null")):
            current.status = "deleted"
        elif line.startswith("rename from "):
            current.old_path, current.status = line[len("rename from "):], "renamed"
        elif line.startswith("rename to "):
            current.new_path = line[len("rename to "):]
        elif line.startswith("Binary files") or line.startswith("GIT binary patch"):
            current.status = "binary"
        elif line.startswith("old mode") and current.status == "modified":
            current.status = "mode"
    return Diff(preamble, files)


def changed_spans(old: str, new: str) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """Where two versions of a line differ, word by word: (spans in ``old``, spans in ``new``)."""
    import difflib

    def words(text: str) -> list[str]:
        return re.findall(r"\w+|\s+|[^\w\s]", text)

    a, b = words(old), words(new)
    a_at, b_at = [0], [0]
    for w in a:
        a_at.append(a_at[-1] + len(w))
    for w in b:
        b_at.append(b_at[-1] + len(w))
    old_spans, new_spans = [], []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if i2 > i1:
            old_spans.append((a_at[i1], a_at[i2]))
        if j2 > j1:
            new_spans.append((b_at[j1], b_at[j2]))
    return old_spans, new_spans


def pairs(hunk: Hunk) -> list[tuple[DiffLine | None, DiffLine | None]]:
    """The hunk side by side: context on both sides; a run of removed lines next to the run
    of added ones that replaced them, one with one; the rest beside nothing."""
    out: list[tuple[DiffLine | None, DiffLine | None]] = []
    removed: list[DiffLine] = []
    added: list[DiffLine] = []

    def flush() -> None:
        for i in range(max(len(removed), len(added))):
            out.append((removed[i] if i < len(removed) else None, added[i] if i < len(added) else None))
        removed.clear()
        added.clear()

    for line in hunk.lines:
        if line.kind == "-":
            if added:
                flush()
            removed.append(line)
        elif line.kind == "+":
            added.append(line)
        else:
            flush()
            if line.kind == " ":
                out.append((line, line))
    flush()
    return out


HUNK = re.compile(r"^@@+ -(\d+)(?:,(\d+))? .*?\+(\d+)(?:,(\d+))? @@")
META = ("diff ", "index ", "--- ", "+++ ", "new file", "deleted file", "old mode", "new mode", "similarity ",
        "dissimilarity ", "rename ", "copy ", "Binary files", "commit ", "Author:", "AuthorDate:", "Commit:",
        "CommitDate:", "Date:", "Merge:", "\\ ")


def diff_kinds(text: str) -> list[str]:
    """What each line of a diff is: ``add``, ``del``, ``hunk``, ``meta`` (headers) or ``""``
    (context, a commit's message, the stat). Inside a hunk the counts in its ``@@`` say where
    it ends, so a removed line that reads ``-- x`` is not taken for a header."""
    kinds = []
    old = new = 0
    for line in lines(text):
        if old > 0 or new > 0:
            first = line[:1]
            if first == "+":
                new -= 1
                kinds.append("add")
            elif first == "-":
                old -= 1
                kinds.append("del")
            elif first == "\\":
                kinds.append("meta")
            else:
                old -= 1
                new -= 1
                kinds.append("")
            continue
        match = HUNK.match(line)
        if match:
            old = int(match.group(2)) if match.group(2) is not None else 1
            new = int(match.group(4)) if match.group(4) is not None else 1
            kinds.append("hunk")
        elif line.startswith(META):
            kinds.append("meta")
        else:
            kinds.append("")
    return kinds


# ------------------------------------------------------------------ branches


async def remotes(root: Path) -> list[str]:
    return (await capture(["remote"], root)).split()


# ------------------------------------------------------------------ changes
async def has_commits(root: Path) -> bool:
    return (await run(["rev-parse", "--verify", "-q", "HEAD"], root)).ok


async def stage(root: Path, paths: list[str]) -> None:
    await must(["add", "--all", "--", *paths], root)


async def unstage(root: Path, paths: list[str]) -> None:
    if await has_commits(root):
        await must(["restore", "--staged", "--", *paths], root)
    else:  # nothing to restore from yet
        await must(["rm", "--cached", "-r", "-q", "--", *paths], root)


async def commit(root: Path, message: str, on_line: Callable[[str], None] | None = None) -> Result:
    """``git commit`` with ``message`` (its hooks run: their output goes to ``on_line``). A new commit only:
    amending one (rewriting history) is not offered here."""
    return await run(["commit", "--file=-"], root, on_line=on_line, stdin=message, timeout=600.0)


async def last_message(root: Path) -> str:
    return (await capture(["log", "-1", "--format=%B"], root)).strip()


# ------------------------------------------------------------------ remotes


# ------------------------------------------------------------------ merging
async def merging(root: Path) -> bool:
    """A merge stopped halfway (its conflicts to solve, then a commit)."""
    return (await run(["rev-parse", "-q", "--verify", "MERGE_HEAD"], root)).ok


async def merge_message(root: Path) -> str:
    """The message git prepared for the merge's commit (its comment lines left out)."""
    path = (await capture(["rev-parse", "--git-path", "MERGE_MSG"], root)).strip()
    file = Path(path) if Path(path).is_absolute() else root / path
    try:
        text = file.read_text(encoding="utf-8")
    except OSError:
        return ""
    return "\n".join(line for line in text.splitlines() if not line.startswith("#")).strip()


def conflict_kinds(text: str) -> list[str]:
    """A file in conflict: git's markers (``meta``), our side (``mod``), theirs (``add``)."""
    kinds, side = [], ""
    for line in lines(text):
        if line.startswith("<<<<<<<"):
            kinds.append("meta")
            side = "mod"
        elif line.startswith("|||||||") and side:
            kinds.append("meta")
            side = "base"
        elif line.startswith("=======") and side:
            kinds.append("meta")
            side = "add"
        elif line.startswith(">>>>>>>") and side:
            kinds.append("meta")
            side = ""
        else:
            kinds.append("" if side == "base" else side)
    return kinds


# ------------------------------------------------------------------ stashes


