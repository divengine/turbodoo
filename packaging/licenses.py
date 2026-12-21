# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/turbops, packaging/licenses.py, 999d6a4c7ce1a2480cf8ae3e99d0a0c4ac01225b; changes:
# turbodoo as the root, debugpy (the [python] extra's part that the binary carries), Turbodoo's README.
"""The license texts of everything inside the standalone binary, gathered in one folder (releases/README.md).

packaging/turbodoo.spec runs it in the environment that builds the binary: it reads what is installed there. The
packages are those Turbodoo needs (its requirements, followed with their extras and markers: TurboFrame's lsp, web
and console extras), debugpy (its adapter runs from the binary), plus Python and PyInstaller's bootloader, which
are inside the binary too. For each: its own license files, and the parts listed in its
SBOM (the Rust parts of pyavt, cryptography, bcrypt...) with the standard texts of their licenses, from
packaging/license-texts (SPDX license list 3.27.0). A license with no text here stops the build."""
from __future__ import annotations

import json
import re
import shutil
import sys
import sysconfig
from importlib.metadata import Distribution, PackageNotFoundError, distribution
from pathlib import Path

from packaging.requirements import Requirement  # comes with PyInstaller; the build needs it, Turbodoo does not

TEXTS = Path(__file__).parent / "license-texts"
# Parts whose SBOM entry has no license: what it is, from the part's own project.
SBOM_GAPS = {"openssl": "Apache-2.0"}  # OpenSSL 3.0 and later (cryptography's wheels carry OpenSSL 3.x)
FILE = re.compile(r"(LICEN[CS]E|COPYING|NOTICE|AUTHORS)", re.IGNORECASE)


def canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def needed(root: str = "turbodoo") -> list[Distribution]:
    """``root`` and every distribution it needs here, each once, in the order found."""
    found: dict[str, Distribution] = {}
    seen: set[tuple[str, frozenset]] = set()
    queue: list[tuple[str, frozenset]] = [(root, frozenset())]
    while queue:
        name, extras = queue.pop(0)
        if (canonical(name), extras) in seen:
            continue
        seen.add((canonical(name), extras))
        try:
            dist = distribution(name)
        except PackageNotFoundError:
            raise SystemExit(f"licenses: {name} is needed but not installed") from None
        found.setdefault(canonical(dist.metadata["Name"]), dist)
        for text in dist.requires or []:
            req = Requirement(text)
            if req.marker is None or any(req.marker.evaluate({"extra": e}) for e in (extras or {""})):
                queue.append((req.name, frozenset(req.extras)))
    return list(found.values())


def license_of(dist: Distribution) -> str:
    meta = dist.metadata
    expression = meta.get("License-Expression")
    if expression:
        return expression
    short = (meta.get("License") or "").strip().splitlines()
    if short and len(short[0]) < 60:
        return short[0]
    classifiers = [c.rsplit(" :: ", 1)[-1] for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    return ", ".join(classifiers) or "see its files"


def covered(expression: str, known: set[str]) -> bool:
    """Whether the texts in ``known`` cover ``expression`` (SPDX: WITH binds tightest, then AND, then OR; one
    side of an OR is enough)."""
    tokens = re.findall(r"\(|\)|[A-Za-z0-9.+-]+", expression)
    at = 0

    def peek():
        return tokens[at] if at < len(tokens) else None

    def take():
        nonlocal at
        at += 1
        return tokens[at - 1]

    def term() -> bool:
        if peek() == "(":
            take()
            value = alternatives()
            if peek() == ")":
                take()
            return value
        value = take() in known
        if peek() == "WITH":
            take()
            value = take() in known and value
        return value

    def both() -> bool:
        value = term()
        while peek() == "AND":
            take()
            value = term() and value
        return value

    def alternatives() -> bool:
        value = both()
        while peek() == "OR":
            take()
            value = both() or value
        return value

    return bool(tokens) and alternatives()


def components(dist: Distribution) -> list[dict]:
    """The parts its SBOMs list (CycloneDX), if it carries any."""
    parts = []
    for f in dist.files or []:
        if "/sboms/" in f"/{f.as_posix()}" and f.name.endswith(".json"):
            data = json.loads(Path(dist.locate_file(f)).read_text(encoding="utf-8"))
            for c in data.get("components", []):
                expression = " OR ".join(x.get("expression") or x.get("license", {}).get("id", "") for x in
                                         c.get("licenses", [])) or SBOM_GAPS.get(c.get("name", ""), "unknown")
                parts.append({"name": c.get("name", "?"), "version": c.get("version", "?"),
                              "author": c.get("author", ""), "license": expression})
    return parts


def python_license() -> Path | None:
    for base in (Path(sysconfig.get_paths()["stdlib"]), Path(sys.base_prefix)):
        for name in ("LICENSE.txt", "LICENSE"):
            if (base / name).is_file():
                return base / name
    return None


def gather(dest: Path, extra: tuple[str, ...] = ("pyinstaller", "debugpy")) -> list[str]:
    """Write the folder; return the summary's lines."""
    if dest.exists():
        shutil.rmtree(dest)
    (dest / "texts").mkdir(parents=True)
    known = {p.stem for p in TEXTS.glob("*.txt")}
    for p in TEXTS.glob("*.txt"):
        shutil.copy2(p, dest / "texts" / p.name)
    lines, missing = [], set()
    dists = needed() + [distribution(n) for n in extra]
    for dist in dists:
        name, version = dist.metadata["Name"], dist.version
        folder = dest / f"{canonical(name)}-{version}"
        folder.mkdir()
        copied = 0
        for f in dist.files or []:
            if FILE.search(f.name) and not f.name.endswith((".py", ".pyc")):
                source = Path(dist.locate_file(f))
                if source.is_file():
                    shutil.copy2(source, folder / f"{f.parent.name}-{f.name}" if (folder / f.name).exists() else
                                 folder / f.name)
                    copied += 1
        expression = license_of(dist)
        if not copied:
            if not covered(expression, known):
                missing.add(f"{name}: no license file, and no text for {expression}")
            (folder / "LICENSE-NOTE.txt").write_text(
                f"{name} {version} carries no license file. Its license is {expression}: see ../texts.\n",
                encoding="utf-8")
        parts = components(dist)
        if parts:
            rows = [f"{p['name']} {p['version']}: {p['license']}" + (f" ({p['author']})" if p["author"] else "")
                    for p in parts]
            (folder / "components.txt").write_text(
                f"Parts built into {name} {version}, from its SBOM. Their license texts are in ../texts; "
                f"the copyright holders are the authors named here.\n\n" + "\n".join(rows) + "\n", encoding="utf-8")
            for p in parts:
                if not covered(p["license"], known):
                    missing.add(f"{name}, part {p['name']}: no text for {p['license']}")
        lines.append(f"{name} {version}: {expression}" + (f"; {len(parts)} parts in components.txt" if parts else ""))
    python = python_license()
    if python is None:
        missing.add("Python: its LICENSE file was not found")
    else:
        (dest / "python").mkdir()
        shutil.copy2(python, dest / "python" / "LICENSE.txt")
        lines.append(f"Python {sys.version.split()[0]}: PSF-2.0 and others, see python/LICENSE.txt")
    if missing:
        raise SystemExit("licenses: missing texts:\n  " + "\n  ".join(sorted(missing)))
    (dest / "README.txt").write_text(
        "The licenses of what this executable carries. Turbodoo itself is GPL-3.0-or-later (its LICENSE).\n"
        "Each package has a folder with its own license files; parts built into a package (its Rust parts)\n"
        "are listed in that folder's components.txt, and the standard texts of their licenses are in texts/.\n\n"
        + "\n".join(lines) + "\n", encoding="utf-8")
    return lines


if __name__ == "__main__":
    for line in gather(Path(sys.argv[1] if len(sys.argv) > 1 else "build/licenses")):
        print(line)
