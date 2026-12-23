# SPDX-License-Identifier: GPL-3.0-or-later
"""The TUI's shell, driven headless through Textual's pilot: start, menus, a window, a dialog, exit."""

from __future__ import annotations

from textual_vision.frame import Frame
from textual_vision.menus import MenuBox
from textual_vision.status_line import StatusLine

from helpers import dialog_ready, wait_for
from turboframe.ui import contract
from turbodoo.tui.app import TurbodooApp, WelcomeWindow
from turbodoo.tui.dialogs import DialogScreen, MessageBox

SIZE = (100, 30)


def text_of(app, selector: str) -> str:
    return str(app.screen.query_one(selector).render())


async def test_starts_with_menu_bar_desktop_status_line_and_welcome_window():
    app = TurbodooApp()
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.windows(), what="the Welcome window")
        assert app.menu_bar is not None and app.desktop is not None
        assert app.screen.query(StatusLine)
        [window] = app.windows()
        assert isinstance(window, WelcomeWindow)
        assert app.active_window() is window
        assert "Turbodoo" in text_of(app, "#welcome-text")
        assert [item.command for item in app.status_line.current_items]  # F1, F10, Alt+X


async def test_alt_x_exits():
    app = TurbodooApp()
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.windows())
        await pilot.press("alt+x")
        await wait_for(pilot, lambda: app.return_code is not None, what="the app to exit")
    assert app.return_code == 0


async def test_file_exit_from_the_menu():
    app = TurbodooApp()
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.windows())
        await pilot.press("alt+f")
        await wait_for(pilot, lambda: app.screen.query(MenuBox), what="the File menu")
        await pilot.press("x")  # E~x~it
        await wait_for(pilot, lambda: app.return_code is not None, what="the app to exit")
    assert app.return_code == 0


async def test_f10_then_escape_leaves_the_menu_bar():
    app = TurbodooApp()
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.windows())
        await pilot.press("f10")
        await wait_for(pilot, lambda: app.menu_bar.active, what="the menu bar")
        await pilot.press("escape")
        await wait_for(pilot, lambda: not app.menu_bar.active, what="the menu bar to close")
        assert app.return_code is None


async def test_about_dialog_opens_with_f1_and_closes_with_enter():
    app = TurbodooApp()
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.windows())
        await pilot.press("f1")
        await wait_for(pilot, lambda: dialog_ready(app), what="the About dialog")
        box = app.screen.dialog
        assert isinstance(box, MessageBox) and box.title == "About"
        await pilot.press("enter")  # the default button, OK
        await wait_for(pilot, lambda: not isinstance(app.screen, DialogScreen), what="the dialog to close")
        assert app.windows()  # the desktop is still there


async def test_about_dialog_from_help_menu_and_escape_cancels():
    app = TurbodooApp()
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.windows())
        await pilot.press("alt+h")
        await wait_for(pilot, lambda: app.screen.query(MenuBox), what="the Help menu")
        await pilot.press("a")  # ~A~bout...
        await wait_for(pilot, lambda: dialog_ready(app), what="the About dialog")
        await pilot.press("escape")
        await wait_for(pilot, lambda: not isinstance(app.screen, DialogScreen), what="the dialog to close")


async def test_a_dialog_owns_the_keyboard_alt_x_does_not_quit_under_it():
    app = TurbodooApp()
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.windows())
        await pilot.press("f1")
        await wait_for(pilot, lambda: dialog_ready(app))
        await pilot.press("alt+x")
        await pilot.pause(0.1)
        assert app.return_code is None and isinstance(app.screen, DialogScreen)
        await pilot.press("escape")
        await wait_for(pilot, lambda: not isinstance(app.screen, DialogScreen))
        await pilot.press("alt+x")
        await wait_for(pilot, lambda: app.return_code is not None)


def window_ready(app) -> bool:
    windows = app.windows()
    return bool(windows) and windows[0].is_mounted and all(child.is_mounted for child in windows[0].children)


async def test_close_and_reopen_the_welcome_window():
    app = TurbodooApp()
    async with app.run_test(size=SIZE) as pilot:
        # the window is listed before its frame is mounted: Alt+F3 then finds no frame to close (#25)
        await wait_for(pilot, lambda: window_ready(app), what="the Welcome window")
        await pilot.press("alt+f3")
        await wait_for(pilot, lambda: not app.windows(), what="the window to close")
        assert app.active_window() is None
        await pilot.press("alt+w")
        await wait_for(pilot, lambda: any(box.is_mounted for box in app.screen.query(MenuBox)), what="the Window menu")
        await pilot.press("w")  # ~W~elcome
        await wait_for(pilot, lambda: app.windows(), what="the window again")
        assert app.active_window() is app.windows()[0]


async def test_frames_follow_while_a_window_is_closing():
    """Closing a window (Alt+F3) removes its frame before the window itself: a frame sync in that moment (the
    0.1 s timer that raise_window sets, or a focus change) finds a window still listed but without its frame,
    and goes on without it."""
    app = TurbodooApp()
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: window_ready(app), what="the Welcome window")
        window = app.windows()[0]
        await window.query_one(Frame).remove()  # the moment between the frame's removal and the window's
        assert window.is_mounted and window in app.windows()
        app._sync_frames()  # raised NoMatches: Window.frame is query_one while the window is mounted


async def test_resize_keeps_the_shell():
    app = TurbodooApp()
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.windows())
        await pilot.resize_terminal(70, 20)
        await wait_for(pilot, lambda: app.size.width == 70, what="the new size")
        assert app.windows() and app.menu_bar is not None


async def test_turboframes_texts_speak_turbodoos_language(tmp_path):
    """TurboFrame follows the system's language at import; Turbodoo is English, so on a Spanish system the
    Explorer's filter must still say "type to filter", not "escribe para filtrar"."""
    from turboframe import i18n

    i18n.use("es")  # as TurboFrame starts on a Spanish system
    try:
        app = TurbodooApp(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            def screen() -> str:
                return "\n".join(strip.text for strip in app.screen._compositor.render_strips())

            await wait_for(pilot, lambda: "type to filter" in screen() or "escribe para filtrar" in screen(),
                           what="the Explorer's filter line")
            assert "type to filter" in screen() and "escribe para filtrar" not in screen()
    finally:
        i18n.use("en")


async def test_interaction_contract_on_the_desktop_and_after_resizes(tmp_path):
    """TurboFrame's interaction contract (its docs/interaction-contract.md): every command reachable, no hotkey
    used twice, the focus where one types, and no window lost after the terminal is resized."""
    (tmp_path / "main.py").write_text("x = 1\n")
    app = TurbodooApp(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        # the Explorer has the focus before it is laid out: until then its region is empty ("outside the screen")
        await wait_for(pilot, lambda: app.focused is not None and bool(app.focused.region), what="the focus, laid out")
        assert contract.contract_problems(app) == [], "on the desktop"
        assert await contract.resize_problems(pilot) == [], "after resizes"
