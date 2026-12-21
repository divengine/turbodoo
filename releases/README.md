# Releases

One note per version: `releases/<version>.md` (for example `releases/0.2.0.md`), in Markdown. It is the text of
that version's release on GitHub.

To release a version:

1. Raise the number in `VERSION` (the root of the repository) and write `releases/<version>.md`, in the same
   change. A pull request that changes `VERSION` without its note fails its checks.
2. Merge it into `main`. When the tests pass on `main`, the Release workflow sees a version that has no tag yet
   and its note, builds turbodoo for every platform, tags the commit `v<version>` and publishes the release with
   the note and the files below. A version with a letter in it (`0.2.0rc1`) is published as a pre-release.

A version already tagged is not released again; a new version without its note is not released (the workflow
says so in its summary).

## What a release publishes

| File | For |
|---|---|
| `turbodoo-<version>-linux-x86_64.tar.gz`, `-linux-arm64.tar.gz` | Linux: the standalone binary, no Python needed |
| `turbodoo-<version>-linux-x86_64`, `-linux-arm64` | the same binary, alone, for `curl` |
| `turbodoo-<version>-linux-x86_64.AppImage`, `-linux-arm64.AppImage` | Linux, as an AppImage |
| `turbodoo_<version>_amd64.deb`, `_arm64.deb` | Debian, Ubuntu (`sudo apt install ./turbodoo_*.deb`) |
| `turbodoo-<version>-1.x86_64.rpm`, `.aarch64.rpm` | Fedora, RHEL, openSUSE (`sudo dnf install ./turbodoo-*.rpm`) |
| `turbodoo_<version>_x86_64.apk`, `_aarch64.apk` | Alpine (`apk add --allow-untrusted turbodoo_*.apk`) |
| `turbodoo-<version>-1-x86_64.pkg.tar.zst`, `-aarch64.pkg.tar.zst` | Arch Linux (`sudo pacman -U turbodoo-*.pkg.tar.zst`) |
| `turbodoo-<version>-windows-x86_64.zip` | Windows: `turbodoo.exe` |
| `turbodoo-<version>-windows-x86_64.msi` | Windows installer: Program Files, on the PATH |
| `turbodoo.rb` | the Homebrew formula, for Linux (`brew install divengine/tap/turbodoo`) |
| `turbodoo.json` | the Scoop manifest (`scoop install https://github.com/divengine/turbodoo/releases/latest/download/turbodoo.json`) |
| `turbodoo-<version>-py3-none-any.whl`, `turbodoo-<version>.tar.gz` | the Python package (`pip install`, `uv tool install`), with or without the `[python]` extra |
| `SHA256SUMS` | the checksums of all of them |

The binaries are not signed: Windows SmartScreen asks before the first run of the `.exe` or the `.msi`.

**Platforms.** Linux and Windows are the supported platforms: CI, the checks a pull request needs and the
releases cover only them. macOS is not built nor tested by itself; `.github/workflows/macos.yml` runs its tests
and builds its binaries by hand. Releases up to 0.1.0 kept their macOS archives.

The Homebrew formula also goes to the tap, [divengine/homebrew-tap](https://github.com/divengine/homebrew-tap),
when the repository has the `HOMEBREW_TAP_DEPLOY_KEY` secret: the private half of an SSH key that the tap
has as a deploy key with write access.

## What the binaries carry

The standalone binary carries Python, Textual, debugpy (the debugger runs from it), aiohttp (the web mode, `--web`, serves from it) and the console (pyavt, and pywinpty on Windows: Run > Odoo shell and Instances > Odoo shell). The Python language
server, basedpyright, is not inside: the binary uses the one in the configured interpreter's environment
or on the `PATH` (`pip install basedpyright`). The Python package with its extra,
`uv tool install 'turbodoo[python]'`, brings both.

The binaries bundle Turbodoo's dependencies, each under its own licence: Python (PSF), Textual and Rich
(MIT), TurboFrame (GPL-3.0-or-later), aiohttp (Apache-2.0) with its dependencies, textual-vision (Apache-2.0), pygls (Apache-2.0) and lsprotocol (MIT), the tree-sitter grammars (MIT), debugpy
(MIT), and pyavt (Apache-2.0) and pywinpty (MIT) with the Rust parts compiled into them. Turbodoo itself is GPL-3.0-or-later.

The license texts of everything inside travel with the binary: `turbodoo about --licenses` lists them and
`turbodoo about --licenses DIR` copies them out, and the `.tar.gz` and `.zip` archives have them in `licenses/`.
`packaging/licenses.py` gathers them while the binary is built, from every package inside and the parts its SBOM
lists; a license without its text stops the build.
