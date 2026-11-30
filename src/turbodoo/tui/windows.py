# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/ui/windows.py (_overlay, RuleFrame, IndicatorFrame, Rule, VRule,
# HRule, WheelList, PassiveScrollBar, FrameScrollBar, _TVWindow, MessageItem, MessageList, LocationsWindow),
# ecad7e0b70df57a09eba89454430cb8191ffa5a5;
# changes: only the generic window chrome and the list of locations; no editor, project tree, output or
# messages windows of Divide's here; LocationsWindow goes to a location through the app's goto_location;
# RuleFrame draws a title that textual-vision leaves out when the border and the icons share one style.
"""Turbo Vision windows: the frame with the window number and the ``* 12:5`` indicator, the scroll bars
drawn on the border of the active window, inner rules, and a list of places in files (Find in files).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from rich.segment import Segment
from rich.style import Style
from textual import events
from textual.app import ComposeResult
from textual.containers import Container
from textual.strip import Strip
from textual.widget import Widget
from textual_vision.constants import OptionFlag
from textual_vision.frame import Frame
from textual_vision.list_box import ListBox
from textual_vision.list_viewer import ListViewer
from textual_vision.scroll_bar import ScrollBar as TVScrollBar
from textual_vision.window import Window

from turbodoo.tui.filter import Filtered, FilteredList


def _overlay(strip: Strip, x: int, text: str, style: Style) -> Strip:
    """Write ``text`` over ``strip`` starting at cell ``x``."""
    width = strip.cell_length
    if x < 0 or x + len(text) > width:
        return strip
    return Strip.join([strip.crop(0, x), Strip([Segment(text, style)]), strip.crop(x + len(text), width)])


# Textual runs the handler of every class in the MRO unless prevent_default()
# is called, so handlers here never call super(): they prevent_default() when
# they replace the base behaviour and simply return when they extend it.


class RuleFrame(Frame):
    """A frame that joins the inner rules of its window (VRule / HRule) in Ts."""

    def render_line(self, y: int) -> Strip:
        strip = super().render_line(y)
        width, height = self.size
        if width < 2 or height < 2:
            return strip
        if y == 0:
            strip = self._title_kept(strip, width)
        style = self.get_component_rich_style("frame--active" if self.active else "frame--passive")
        return self._junctions(strip, y, width, height, style)

    def _title_kept(self, strip: Strip, width: int) -> Strip:
        """textual-vision leaves out the title where the border's style is the very style of the icons (a
        theme that gives both one colour, as the Phosphor dialogs do): the title is drawn here then."""
        title = f" {self._title} " if self._title else ""
        inner = width - 2
        if not title or title in strip.text or len(title) > inner:
            return strip
        return _overlay(strip, 1 + (inner - len(title)) // 2, title, self.get_component_rich_style("frame--title"))

    # Inner rules (VRule / HRule) meet the border in a T: ╤ ╧ ╟ ╢ (┬ ┴ ├ ┤ when passive).
    def _junctions(self, strip: Strip, y: int, width: int, height: int, style: Style) -> Strip:
        window = self.parent
        if window is None or not self.region.width:
            return strip
        ox, oy = self.region.x, self.region.y
        h, v = self._chars["h"], self._chars["v"]
        top, bottom, left, right = ("╤", "╧", "╟", "╢") if self.active else ("┬", "┴", "├", "┤")
        for rule in window.query(Rule):
            r = rule.region
            if not r.width or not r.height:
                continue
            if isinstance(rule, VRule):
                x = r.x - ox
                if y == 0 and r.y - oy == 1:
                    strip = _put(strip, x, top, h, style)
                elif y == height - 1 and r.bottom - oy == height - 1:
                    strip = _put(strip, x, bottom, h, style)
            elif r.y - oy == y:
                if r.x - ox == 1:
                    strip = _put(strip, 0, left, v, style)
                if r.right - ox == width - 1:
                    strip = _put(strip, width - 1, right, v, style)
        return strip

    def watch_active(self, active: bool) -> None:
        if self.parent is not None:
            for rule in self.parent.query(Rule):
                rule.refresh()
            update = getattr(self.parent, "update_scroll_bars", None)
            if update is not None:
                update()  # only the active window shows its scroll bars


class IndicatorFrame(RuleFrame):
    """Frame with the window number on the top border and a Borland-style
    ``* 12:5`` indicator (modified flag, line:column) on the bottom border."""

    def __init__(self, *args, number: int = 0, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.number = number
        self.indicator = ""

    def set_indicator(self, text: str) -> None:
        if text != self.indicator:
            longer = len(text) != len(self.indicator)
            self.indicator = text
            self.refresh()
            update = getattr(self.parent, "update_scroll_bars", None)
            if longer and update is not None:
                update()  # the horizontal bar starts after the indicator

    def render_line(self, y: int) -> Strip:
        strip = super().render_line(y)
        width, height = self.size
        if width < 12 or height < 2:
            return strip
        style = self.get_component_rich_style("frame--active" if self.active else "frame--passive")
        if y == 0 and 0 < self.number < 10:
            zoom = self._zoom_icon_range(width)
            x = (zoom[0] if zoom else width - 1) - 2
            strip = _overlay(strip, x, str(self.number), style)
        elif y == height - 1 and self.indicator:
            strip = _overlay(strip, 2, f" {self.indicator} ", style)
        return strip


def _put(strip: Strip, x: int, char: str, over: str, style: Style) -> Strip:
    """``char`` at ``x`` only where the border shows its plain line (not a title or icon)."""
    if 0 <= x < strip.cell_length and strip.crop(x, x + 1).text == over:
        return _overlay(strip, x, char, style)
    return strip


class Rule(Widget):
    """An inner dividing line of a window, drawn like its frame (single line).

    Where a rule meets the frame, the frame draws the T (see IndicatorFrame);
    where an HRule meets a VRule, the VRule draws it."""

    def _frame(self) -> Frame | None:
        node = self.parent
        while node is not None and not isinstance(node, Window):
            node = node.parent
        if node is None:
            return None
        frames = node.query(Frame)  # none while its window is being taken off the desktop
        return frames.first() if frames else None

    def _line_style(self) -> Style:
        frame = self._frame()
        base = self.rich_style
        if frame is None:
            return base
        color = frame.get_component_rich_style("frame--active" if frame.active else "frame--passive").color
        return base + Style(color=color)

    def on_resize(self) -> None:
        # the regions settle after this event: redraw the Ts once they have
        self.call_after_refresh(self._refresh_joins)

    def _refresh_joins(self) -> None:
        frame = self._frame()
        if frame is not None:
            frame.refresh()
            frame.parent.query(VRule).refresh()


class VRule(Rule):
    DEFAULT_CSS = "VRule { width: 1; height: 1fr; }"

    def render_line(self, y: int) -> Strip:
        r = self.region
        row = r.y + y
        left = right = False
        node = self.parent
        while node is not None and not isinstance(node, Window):
            node = node.parent
        for rule in node.query(HRule) if node is not None else ():
            hr = rule.region
            if hr.height and hr.y == row:
                left |= hr.right == r.x
                right |= hr.x == r.right
        char = "┼" if left and right else "┤" if left else "├" if right else "│"
        return Strip([Segment(char, self._line_style())])


class HRule(Rule):
    DEFAULT_CSS = "HRule { height: 1; width: 1fr; }"

    def render_line(self, y: int) -> Strip:
        return Strip([Segment("─" * self.size.width, self._line_style())])


class WheelList:
    """The mouse wheel on a Turbo Vision list (a ListViewer, which draws its own rows and is not one of
    Textual's scrolling views): a notch moves the bar three rows, as the list's scroll bar moves it."""

    WHEEL_ROWS = 3

    def _wheel(self, event, rows: int) -> None:
        event.stop()
        event.prevent_default()
        count = self.range  # type: ignore[attr-defined]
        if count:
            self.focus_item(max(0, min(count - 1, self.focused + rows)))  # type: ignore[attr-defined]
            self.refresh()  # type: ignore[attr-defined]

    def on_mouse_scroll_down(self, event: events.MouseScrollDown) -> None:
        self._wheel(event, self.WHEEL_ROWS)

    def on_mouse_scroll_up(self, event: events.MouseScrollUp) -> None:
        self._wheel(event, -self.WHEEL_ROWS)


class PassiveScrollBar(TVScrollBar):
    """textual-vision's TScrollBar (▲ ▒ ■ ▼, ◄ ►) that never takes the focus:
    a click on it scrolls its view and leaves the focus where it was."""

    # as Textual's own scroll bars: a click on one does not move the focus (to the window)
    DEFAULT_CLASSES = "-textual-system"

    def __init__(self, horizontal: bool = False, **kwargs) -> None:
        super().__init__(horizontal=horizontal, **kwargs)
        self.tv_options = OptionFlag(0)
        self.can_focus = False

    def tv_select_self(self) -> None:
        pass


class FrameScrollBar(PassiveScrollBar):
    """Turbo Vision's standard scroll bar: drawn over the window's border.

    As ``TWindow::standardScrollBar`` does, the vertical bar takes the right
    border and the horizontal one the bottom border (after the indicator, up to
    the resize corner), so the text keeps the column and the row a bar inside
    the window would take. Only the active window shows them, and only on an
    axis there is something to scroll. The bar is textual-vision's port of
    TScrollBar (▲ ▒ ■ ▼, ◄ ►): arrows a line, the track a page, the ■ dragged.
    """

    DEFAULT_CSS = """
    FrameScrollBar { layer: bars; position: absolute; display: none; width: 1; height: 1; }
    """

    def __init__(self, horizontal: bool = False) -> None:
        super().__init__(horizontal=horizontal)
        self.view: Widget | None = None
        self.shown = False  # the window wants the bar (active, on the border)

    def get_component_rich_style(self, *names: str, partial: bool = False) -> Style:
        # the border's colours, whatever the window's palette
        frame = self.parent.frame if isinstance(self.parent, Window) else None
        if frame is None:
            return super().get_component_rich_style(*names, partial=partial)
        return frame.get_component_rich_style("frame--active")

    def sync(self, max_val: int, page: int, value: int) -> None:
        """The view's state, without scrolling it back."""
        self._min_val, self._max_val = 0, max(0, max_val)
        self._page_step, self._arrow_step = max(1, page), 1
        self.set_reactive(TVScrollBar.value, max(0, min(value, self._max_val)))
        self.update_display()
        self.refresh()

    def set_params(self, min_val: int, max_val: int, page_step: int = 1, arrow_step: int = 1) -> None:
        super().set_params(min_val, max_val, page_step, arrow_step)  # a list keeps its bar up to date itself
        self.update_display()
        self.refresh()

    def update_display(self) -> None:
        self.display = self.shown and self._max_val > self._min_val

    def scroll_to_value(self, value: int) -> None:
        view = self.view
        if isinstance(view, ListViewer):
            view.scroll_to_value(value)
        elif view is not None:
            if self.horizontal:
                view.scroll_to(x=value, animate=False)
            else:
                view.scroll_to(y=value, animate=False)


HBAR_AFTER_INDICATOR = 18  # TEditWindow's: the line:column indicator is before it


class _TVWindow(Window):
    """Window whose frame is an IndicatorFrame and whose content is composed.

    Its scrolling view (the largest one) gets the standard scroll bars on the
    border where the view reaches it; the view's own bars go away there."""

    DEFAULT_CSS = "_TVWindow { layers: frame content bars; }"

    def __init__(self, title: str = "", *, number: int = 0, **kwargs) -> None:
        super().__init__(title=title, **kwargs)
        self.number = number
        self.tv_options |= OptionFlag.TILEABLE  # Window > Tile only arranges tileable windows
        self.v_bar = FrameScrollBar()
        self.h_bar = FrameScrollBar(horizontal=True)
        self._scrolled: Widget | None = None  # the view the bars are bound to

    def compose_content(self) -> ComposeResult:
        yield from ()

    # The frame and the content as textual_vision gives them, or None while the window opens or
    # closes: a window being closed loses its children before it goes, and work still under way
    # (a worker, a timer, a repaint) may ask for them then.
    @property
    def frame(self) -> Frame | None:
        found = list(self.query(Frame)) if self.is_mounted else []
        return found[0] if found else None

    @property
    def content(self) -> Container | None:
        found = list(self.query(".tv-window-content")) if self.is_mounted else []
        return found[0] if found else None  # type: ignore[return-value]

    @property
    def closing(self) -> bool:
        """Being taken off (Textual marks it and all it holds before its children go) or gone:
        work that ends then (a check with Div, a theme change) has nothing left to paint."""
        return self._pruning or (self.is_mounted and not self.is_attached)

    def compose(self) -> ComposeResult:
        yield IndicatorFrame(title=self._title, flags=self._window_flags, active=True, number=self.number)
        with Container(classes="tv-window-content"):
            yield from self.compose_content()
        yield self.v_bar
        yield self.h_bar

    # ------------------------------------------------------------ scroll bars
    def scroll_view(self) -> Widget | None:
        """The view the border's bars scroll: the largest scrolling one."""
        content = self.content
        if content is None:
            return None
        views = [
            w for w in content.query("*")
            if w.display and w.region.area and (isinstance(w, ListViewer) or w.styles.overflow_y in ("auto", "scroll") or w.styles.overflow_x in ("auto", "scroll"))
        ]
        return max(views, key=lambda w: w.region.area, default=None)

    def on_mount(self) -> None:
        self.call_after_refresh(self.update_scroll_bars)

    def on_resize(self) -> None:
        self.call_after_refresh(self.update_scroll_bars)

    def on_scroll_bar_changed(self, message: TVScrollBar.Changed) -> None:
        message.stop()  # the bar has already scrolled its view

    def _bind(self, view: Widget | None) -> None:
        old = self._scrolled
        if view is old:
            return
        if old is not None and isinstance(old, ListViewer) and old.v_scroll_bar is self.v_bar:
            old.v_scroll_bar = None
        self._scrolled = view
        self.v_bar.view = self.h_bar.view = view
        if view is None:
            return
        if isinstance(view, ListViewer):
            view.v_scroll_bar = self.v_bar  # the list sets its bar's range and value itself
            self.v_bar.scroll_target = view
        else:
            self.v_bar.scroll_target = self.v_bar  # its scroll_to_value scrolls the view
            self.h_bar.scroll_target = self.h_bar
            for name in ("scroll_x", "scroll_y", "virtual_size"):
                self.watch(view, name, lambda *_: self.sync_scroll_bars(), init=False)

    def update_scroll_bars(self) -> None:
        """Bind, place and show the bars (after a layout change, or the window's activation)."""
        if not self.is_mounted:
            return
        frames = self.query(Frame)
        if not frames:  # the window is being taken off the desktop (File > Open folder closes them all)
            return
        frame = frames.first()
        view = self.scroll_view()
        self._bind(view)
        active = bool(frame is not None and frame.active)
        right = bottom = False
        if view is not None and view.region.area:
            wr, vr = self.region, view.region
            right = vr.right == wr.right - 1 and wr.width > 4
            bottom = vr.bottom == wr.bottom - 1 and wr.height > 3
            if right:
                self.v_bar.styles.offset = (wr.width - 1, vr.y - wr.y)
                self.v_bar.styles.height = vr.height
            if bottom:
                start = vr.x - wr.x
                if isinstance(frame, IndicatorFrame) and frame.indicator:
                    start = max(start, HBAR_AFTER_INDICATOR, 2 + len(frame.indicator) + 3)
                end = min(vr.right - wr.x, wr.width - 2)  # the ─┘ of the resize corner stays
                bottom = end - start >= 4
                if bottom:
                    self.h_bar.styles.offset = (start, wr.height - 1)
                    self.h_bar.styles.width = end - start
            if not isinstance(view, ListViewer):
                view.styles.scrollbar_size_vertical = 0 if right else 1
                view.styles.scrollbar_size_horizontal = 0 if bottom else 1
        self.v_bar.shown = active and right
        self.h_bar.shown = active and bottom and not isinstance(view, ListViewer)
        self.sync_scroll_bars()

    def sync_scroll_bars(self) -> None:
        view = self._scrolled
        if view is None:
            self.v_bar.update_display()
            self.h_bar.update_display()
            return
        if isinstance(view, ListViewer):
            self.v_bar.update_display()
            self.h_bar.update_display()
            return
        region = view.scrollable_content_region
        self.v_bar.sync(view.max_scroll_y, region.height, round(view.scroll_y))
        self.h_bar.sync(view.max_scroll_x, region.width, round(view.scroll_x))




@dataclass(frozen=True)
class MessageItem:
    """One line of the Messages window; with a location it jumps to the editor."""

    text: str
    path: Path | None = None
    start: int | None = None
    end: int | None = None


class MessageList(WheelList, FilteredList, ListBox):
    DEFAULT_CSS = """
    MessageList { background: $panel; }
    MessageList > .list-viewer--normal { color: $text; background: $panel; }
    MessageList > .list-viewer--focused { color: $foreground; background: $background; }
    """
    can_focus = True  # textual-vision's ListViewer does not set it: keys would go to the editor

    def select_item(self, item: int) -> None:
        super().select_item(item)
        window = next((a for a in self.ancestors if isinstance(a, LocationsWindow)), None)
        if window is not None:
            window.activate(self.original(item))

    def on_click(self, event) -> None:
        if event.chain >= 2:
            self.select_item(self.focused)


class LocationsWindow(_TVWindow):
    """A list of lines, each one maybe a place in a file: Enter (or a double click)
    on a located line jumps to it in the editor."""

    EMPTY = "(empty)"

    def __init__(self, title: str, number: int = 0) -> None:
        super().__init__(title, number=number)
        self.list = MessageList([])
        self.items: list[MessageItem] = []

    def compose_content(self) -> ComposeResult:
        yield Filtered(self.list)

    def show(self, items: list[MessageItem]) -> None:
        if items == self.items:
            return
        keep = self.list.current if self.items and len(items) == len(self.items) else 0
        self.items = items or [MessageItem(self.EMPTY)]
        self.list.set_list([item.text for item in self.items])
        if keep > 0:
            self.list.focus_original(min(keep, len(self.items) - 1))

    def activate(self, index: int) -> None:
        if 0 <= index < len(self.items):
            item = self.items[index]
            if item.path is not None and item.start is not None:
                # After the key (Enter) is done, or the editor would receive it.
                self.app.call_later(self.app.goto_location, item.path, item.start, item.end)  # type: ignore[attr-defined]
