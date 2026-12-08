# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, tools/screencast.py (Recorder, the captions, write_srt, write_concat, the GIF and
# MP4 filters, main), dd1d00891f1e98bab93c8aa1c8ac1f696000568c;
# changes: Turbodoo's own scenes on the demo addons of wiki_shots.py; English only.
"""Screencasts of Turbodoo: a scene, recorded frame by frame, as a GIF (and an MP4).

    .venv/bin/python tools/screencast.py --out ../turbodoo.wiki/images [--gif-only] [scene]

A scene drives the real app on the demo addons of wiki_shots.py with Textual's Pilot (same size, palette
and drawing). Each step is a frame with how long it stays on screen; captions are timed with them. Then
ffmpeg makes:

- DIR/<scene>.gif: the captions drawn in a band below the screen (a GIF has no text track), a palette of
  its own and no dithering: a text screen has flat colours;
- DIR/<scene>.mp4 (unless --gif-only): H.264 with the captions and a soft placeholder chord under it;
- DIR/<scene>.srt: the captions, for a player.

Needs rsvg-convert and ffmpeg (with libass; libx264 for the MP4). The debugging and completion scenes
need the ``[python]`` extra.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wiki_shots  # noqa: E402
from wiki_shots import (SIZE, app_on, check_private, configure, demo_folder, rasterise, screen,  # noqa: E402
                        settle, setup, work_root)

FONT = "Liberation Sans"


@dataclass
class Recorder:
    """The frames of a scene, each with its time on screen, and the captions."""

    app: object
    pilot: object
    work: Path
    frames: list[list] = field(default_factory=list)  # [png, seconds, svg]
    captions: list[list] = field(default_factory=list)  # [start, end, text]
    time: float = 0.0

    async def snap(self, seconds: float, settle_first: int = 4) -> None:
        """The screen as it is now, for ``seconds`` (a frame like the one before only lasts longer)."""
        await settle(self.pilot, settle_first)
        svg = self.app.export_screenshot(title="turbodoo")
        check_private(svg, f"frame {len(self.frames) + 1}")
        if self.frames and self.frames[-1][2] == svg:
            self.frames[-1][1] += seconds
        else:
            png = self.work / f"f{len(self.frames):04d}.png"
            rasterise(svg, png, self.work)
            self.frames.append([png, seconds, svg])
        self.time += seconds

    async def press(self, *keys: str, hold: float = 0.6) -> None:
        for key in keys:
            await self.pilot.press(key)
            await self.snap(hold)

    async def type(self, text: str, per: float = 0.1) -> None:
        """Typed letter by letter, as a person types."""
        for char in text:
            await self.pilot.press(char)
            await self.snap(per, 2)

    async def until(self, pred, step: float = 0.25, tries: int = 400) -> None:
        """Frames while the app works, until ``pred()``."""
        for _ in range(tries):
            if pred():
                return
            await self.pilot.pause(0.05)
            if _ % 4 == 0:
                await self.snap(step, 1)
        raise SystemExit(f"timed out waiting for the app; screen:\n{screen(self.app)}")

    def caption(self, text: str) -> None:
        """From now until the next caption (or the end)."""
        if self.captions and self.captions[-1][1] is None:
            self.captions[-1][1] = self.time
        self.captions.append([self.time, None, text])

    def finish(self) -> None:
        if self.captions and self.captions[-1][1] is None:
            self.captions[-1][1] = self.time


# ------------------------------------------------------------------ scenes
async def tour(addons: Path, work: Path) -> Recorder:
    """The desktop: an addon's model unfolded in the Explorer, the editor, the Outline, the models window."""
    app = app_on(addons)
    async with app.run_test(size=SIZE) as pilot:
        rec = Recorder(app, pilot, work)
        await rec.until(lambda: "library ♦" in screen(app))
        rec.caption("Turbodoo: an IDE for Odoo development, in the terminal")
        await rec.snap(2.5, 10)
        rec.caption("The Explorer marks each addon with its manifest's version")
        await rec.press("down", "right", hold=0.8)  # library
        await rec.press("down", "right", hold=0.8)  # its models folder
        rec.caption("A Python file unfolds into its models, fields and methods")
        await rec.press("down", "down", "right", hold=1.0)  # library_book.py
        await rec.snap(1.5)
        rec.caption("Enter opens it: the editor, and the Outline beside it")
        await pilot.press("enter")
        await rec.until(lambda: "class LibraryBook" in screen(app))
        await rec.snap(2.5, 10)
        rec.caption("Window > Odoo models: every model of the folder, by module")
        await rec.press("alt+w", hold=0.8)
        await pilot.press("m")
        await rec.until(lambda: "3 defined" in screen(app))
        await rec.snap(1.5, 6)
        await rec.type("library.book")
        await rec.press("home", "down", "right", hold=1.0)
        await rec.press("down", "down", "right", hold=1.0)
        rec.caption("Its fields, where each one is declared, its extensions and relations")
        await rec.snap(3.0, 6)
        rec.finish()
    return rec


async def new_module(addons: Path, work: Path) -> Recorder:
    """File > New Odoo module: the wizard, the preview, the files written and opened."""
    app = app_on(addons)
    async with app.run_test(size=(140, 44)) as pilot:
        rec = Recorder(app, pilot, work)
        await rec.until(lambda: "type to filter" in screen(app))
        rec.caption("File > New Odoo module")
        await rec.press("alt+f", hold=1.0)
        await pilot.press("m")
        await rec.until(lambda: "Technical name" in screen(app))
        await rec.snap(1.2)
        rec.caption("Odoo 19 or 20, the names, the dependencies, and a first model")
        await pilot.press("alt+t")
        await rec.type("helpdesk_lite", 0.07)
        await pilot.press("alt+d")
        await rec.type("Helpdesk Lite", 0.07)
        await pilot.press("alt+h")
        await rec.type("Turbodoo demo", 0.05)
        await pilot.press("alt+m")
        await rec.type("helpdesk.ticket", 0.07)
        await rec.snap(1.2)
        rec.caption("Preview: every file exactly as it will be written; nothing is on disk yet")
        await pilot.press("enter")
        await rec.until(lambda: "new files in" in screen(app))
        await rec.snap(1.5)
        await rec.press("down", "down", "down", "down", "down", hold=0.9)
        rec.caption("Generate writes them, never over anything, and opens the model")
        await pilot.press("alt+g")
        await rec.until(lambda: "class HelpdeskTicket" in screen(app))
        await rec.snap(3.0, 10)
        rec.finish()
    return rec


async def add_fields(addons: Path, work: Path) -> Recorder:
    """File > Add fields to model: the fields, the diff, Apply."""
    app = app_on(addons / "library" / "models" / "library_book.py")
    async with app.run_test(size=(140, 44)) as pilot:
        rec = Recorder(app, pilot, work)
        await rec.until(lambda: "class LibraryBook" in screen(app))
        await rec.snap(1.5, 10)
        rec.caption("File > Add fields to model, on the model's file")
        await rec.press("alt+f", hold=1.0)
        await pilot.press("i")
        await rec.until(lambda: "Add field" in screen(app))
        await rec.snap(1.0)
        rec.caption("A Date field: its name, its label, its type")
        await pilot.press("alt+n")
        await rec.type("published", 0.07)
        await pilot.press("alt+b")
        await rec.type("Published on", 0.06)
        await rec.press("alt+t", "down", "down", "down", "down", "down", "space", hold=0.4)
        await rec.press("alt+a", hold=1.2)
        rec.caption("And a Many2one to the publisher")
        await pilot.press("alt+n")
        await rec.type("publisher_id", 0.07)
        await rec.press("alt+t", "down", "down", "down", "space", hold=0.3)  # from Date (kept) to Many2one
        await pilot.press("alt+m")
        await rec.type("res.partner", 0.07)
        await rec.press("alt+a", hold=1.2)
        rec.caption("Preview: the changes as a diff, to the model and to its form and list views")
        await pilot.press("enter")
        await rec.until(lambda: "files still as shown" in screen(app))
        await rec.snap(3.5)
        rec.caption("Apply: only if every file is still as shown; the editor shows the result")
        await pilot.press("alt+a")
        await rec.until(lambda: "publisher_id = fields.Many2one(" in screen(app))
        await rec.snap(3.0, 10)
        rec.finish()
    return rec


async def debugging(addons: Path, work: Path) -> Recorder:
    """A breakpoint, the stop, the call stack and variables, a step."""
    app = app_on(addons / "invoice.py", python=setup(addons))
    async with app.run_test(size=(140, 44)) as pilot:
        rec = Recorder(app, pilot, work)
        await rec.until(lambda: "def subtotal" in screen(app))
        await rec.snap(1.5, 10)
        rec.caption("Ctrl+F8 sets a breakpoint on the line")
        await pilot.press("ctrl+g")
        await rec.until(lambda: "Go to Line Number" in screen(app))
        await pilot.press("end", "backspace", "backspace", "backspace", "5", "enter")
        await rec.press("ctrl+f8", hold=1.2)
        rec.caption("Ctrl+F9 runs it under debugpy, until the breakpoint")
        await pilot.press("ctrl+f9")
        await rec.until(lambda: "quantity = 2" in screen(app))
        await rec.snap(3.0, 8)
        rec.caption("F8 steps over; the variables follow")
        await pilot.press("f8")
        await rec.until(lambda: "subtotal  invoice.py:6" in screen(app))
        await rec.snap(2.5, 8)
        rec.caption("Ctrl+F9 goes on, to the next stop")
        await pilot.press("ctrl+f9")
        await rec.until(lambda: "quantity = 3" in screen(app))
        await rec.snap(2.5, 8)
        rec.caption("Ctrl+F2 ends the program")
        await pilot.press("ctrl+f2")
        await rec.until(lambda: "program reset" in screen(app))
        await rec.snap(2.5, 8)
        rec.finish()
        await app.lsp_stop()
    return rec


async def frontend(addons: Path, work: Path) -> Recorder:
    """An XML view's Outline, and F12 from its inherit_id to the view it extends."""
    app = app_on(addons / "library_web_extra" / "views" / "library_book_views.xml")
    async with app.run_test(size=SIZE) as pilot:
        rec = Recorder(app, pilot, work)
        await rec.until(lambda: "V view_library_book_form_ex" in screen(app))
        rec.caption("XML views, QWeb templates and menus, in the Outline")
        await rec.snap(2.5, 10)
        rec.caption("F12 on an inherit_id goes to the view it extends, in another module")
        await pilot.press("ctrl+f")
        await rec.until(lambda: "Text to find" in screen(app))
        await rec.type("library_web.view_library_book_form", 0.03)
        await rec.press("enter", hold=1.0)
        await pilot.press("f12")
        await rec.until(lambda: 'record id="view_library_book_form"' in screen(app))
        await rec.snap(3.0, 8)
        rec.caption("Alt+Left comes back")
        await pilot.press("alt+left")
        await rec.snap(2.0, 8)
        rec.caption("JavaScript: OWL components, their templates, registries")
        await app.open_file(addons / "library_web" / "static" / "src" / "js" / "book_dashboard.js")
        await rec.until(lambda: "BookDashboard" in screen(app))
        await rec.snap(3.0, 10)
        rec.finish()
    return rec


SCENES = {"tour": tour, "new-module": new_module, "add-fields": add_fields, "debugging": debugging,
          "frontend": frontend}


# ------------------------------------------------------------------ output
def _stamp(seconds: float) -> str:
    ms = round(seconds * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def write_srt(rec: Recorder, path: Path) -> None:
    lines = []
    for n, (start, end, text) in enumerate(rec.captions, 1):
        lines += [str(n), f"{_stamp(start)} --> {_stamp(end)}", text, ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def write_concat(rec: Recorder, path: Path) -> None:
    """ffmpeg's concat list: each frame and how long it stays (the last one twice, as it asks)."""
    lines = []
    for png, seconds, _svg in rec.frames:
        lines += [f"file '{png}'", f"duration {seconds:.3f}"]
    lines.append(f"file '{rec.frames[-1][0]}'")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def ffmpeg(*args: str) -> None:
    subprocess.run(["nice", "-n", "10", "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


BAND = 0.085  # the captions' band below the screen, as a part of the screen's height


def frame_size(png: Path) -> tuple[int, int]:
    data = png.read_bytes()[16:24]  # the PNG's IHDR: width, height
    return int.from_bytes(data[:4], "big"), int.from_bytes(data[4:], "big")


def _ass_time(seconds: float) -> str:
    cs = round(seconds * 100)
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def captions_ass(rec: Recorder, width: int, path: Path) -> tuple[int, int, int]:
    """The captions as ASS for a video ``width`` wide: centred in a dark band below the screen, never over it.
    Returns (screen height, band height, video height)."""
    w, h = frame_size(rec.frames[0][0])
    screen_h = round(h * width / w / 2) * 2
    band = round(screen_h * BAND / 2) * 2
    size = round(band * 0.5)
    lines = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {screen_h + band}",
             "WrapStyle: 0", "", "[V4+ Styles]",
             "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, Italic, "
             "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV",
             f"Style: Caption,{FONT},{size},&H00F0F0F0,&H00000000,&H00000000,0,0,1,0,0,2,20,20,{(band - size) // 2}",
             "", "[Events]", "Format: Layer, Start, End, Style, Text"]
    # A GIF counts in hundredths and ffmpeg floors each frame's start: captions start 15 ms early.
    early = 0.015
    for n, (start, end, text) in enumerate(rec.captions):
        end = end + 0.1 if n == len(rec.captions) - 1 else end - early
        lines.append(f"Dialogue: 0,{_ass_time(max(0.0, start - early))},{_ass_time(max(0.0, end))},Caption,{text}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return screen_h, band, screen_h + band


def captioned(rec: Recorder, width: int, work: Path) -> str:
    """The filters: the screen scaled to ``width``, the band below it, the captions in it."""
    ass = work / f"captions-{width}.ass"
    screen_h, band, _total = captions_ass(rec, width, ass)
    return (f"scale={width}:{screen_h}:flags=lanczos,pad={width}:{screen_h + band}:0:0:color=0x16181d,"
            f"ass={ass}")


def make_gif(rec: Recorder, concat: Path, work: Path, out: Path, width: int = 900, colors: int = 64) -> None:
    ffmpeg("-f", "concat", "-safe", "0", "-i", str(concat), "-vf",
           f"{captioned(rec, width, work)},"
           f"split[a][b];[a]palettegen=max_colors={colors}:stats_mode=full[p];[b][p]paletteuse=dither=none:diff_mode=rectangle",
           "-fps_mode", "vfr", str(out))


def make_music(seconds: float, out: Path) -> None:
    """A placeholder: a soft A minor chord that breathes, fading in and out."""
    chord = "+".join(f"{a}*sin(2*PI*{f}*t)" for a, f in ((0.10, 110), (0.07, 220), (0.05, 261.63), (0.04, 329.63)))
    ffmpeg("-f", "lavfi", "-i", f"aevalsrc='({chord})*(0.7+0.3*sin(2*PI*0.2*t))':s=44100:d={seconds:.2f}",
           "-af", f"afade=t=in:d=2,afade=t=out:st={max(0.0, seconds - 3):.2f}:d=3,volume=0.6", str(out))


def make_mp4(rec: Recorder, concat: Path, work: Path, music: Path, out: Path, width: int = 1280) -> None:
    ffmpeg("-f", "concat", "-safe", "0", "-i", str(concat), "-i", str(music), "-vf",
           f"fps=25,{captioned(rec, width, work)},format=yuv420p",
           "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-tune", "stillimage",
           "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart", str(out))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", required=True, type=Path, help="folder for the GIF, the MP4 and the SRT")
    parser.add_argument("--gif-width", type=int, default=900, help="the GIF's width in pixels (default 900)")
    parser.add_argument("--gif-colors", type=int, default=64, help="the GIF's palette (default 64 colours)")
    parser.add_argument("--gif-only", action="store_true", help="no MP4 (the wiki takes the GIF)")
    parser.add_argument("scene", nargs="?", default="tour", choices=sorted(SCENES))
    args = parser.parse_args()
    for tool in ("rsvg-convert", "ffmpeg"):
        if not shutil.which(tool):
            sys.exit(f"{tool} not found in PATH")
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    # under work_root(), as the shots: no frame may show a private path
    with tempfile.TemporaryDirectory(prefix="turbodoo-shots-", dir=work_root()) as work_dir:
        work = Path(work_dir)
        configure(work)
        wiki_shots.SVG_DIR = work
        addons = demo_folder(work / "demo")
        os.chdir(addons)
        frames = work / "frames"
        frames.mkdir()
        rec = asyncio.run(SCENES[args.scene](addons, frames))
        print(f"{len(rec.frames)} frames, {rec.time:.1f} s")
        srt, concat = out / f"{args.scene}.srt", work / "frames.txt"
        write_srt(rec, srt)
        write_concat(rec, concat)
        make_gif(rec, concat, work, out / f"{args.scene}.gif", args.gif_width, args.gif_colors)
        print("saved", out / f"{args.scene}.gif")
        if args.gif_only:
            return
        music = work / "music.wav"
        make_music(rec.time, music)
        make_mp4(rec, concat, work, music, out / f"{args.scene}.mp4")
        print("saved", out / f"{args.scene}.mp4")


if __name__ == "__main__":
    main()
