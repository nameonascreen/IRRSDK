"""The individual pages of the mods menu, shown in place of the main menu's button list."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from mods_base import (
    BaseOption,
    BoolOption,
    ButtonOption,
    DropdownOption,
    GroupedOption,
    HiddenOption,
    KeybindOption,
    KeybindType,
    Mod,
    NestedOption,
    SliderOption,
    SpinnerOption,
    get_ordered_mod_list,
    html_to_plain_text,
)
from unrealsdk import logging

if TYPE_CHECKING:
    from unrealsdk.unreal import UObject

    from . import MainMenuInjection

# Keep this in sync with the package level constant - duplicated to avoid a circular import
ROWS_PER_PAGE: int = 8
# Descriptions get cut down to this many characters in the menu (full text is in the tooltip)
MAX_DESCRIPTION_LEN: int = 280


def plain(text: str) -> str:
    """Converts a mod's (html) text to plain text."""
    try:
        return html_to_plain_text(text).strip()
    except Exception:  # noqa: BLE001
        return text.strip()


def shorten(text: str, length: int = MAX_DESCRIPTION_LEN) -> str:
    """Shortens text to fit in the menu."""
    text = " ".join(text.split())
    if len(text) <= length:
        return text
    return text[: length - 3].rstrip() + "..."


class Row:
    """A description of a single row in a screen, which gets turned into a widget when shown."""

    text: str
    callback: Callable[[], None] | None
    tooltip: str

    def __init__(
        self,
        text: str,
        callback: Callable[[], None] | None = None,
        tooltip: str = "",
    ) -> None:
        self.text = text
        self.callback = callback
        self.tooltip = tooltip


class Screen(ABC):
    """A single page of the mods menu."""

    injection: MainMenuInjection
    page: int

    def __init__(self, injection: MainMenuInjection) -> None:
        self.injection = injection
        self.page = 0

    @abstractmethod
    def get_header(self) -> list[Row]:
        """Gets the rows to show above the paginated section. Callback-less rows become labels."""
        raise NotImplementedError

    @abstractmethod
    def get_rows(self) -> list[Row]:
        """Gets the rows in the paginated section."""
        raise NotImplementedError

    def on_close(self) -> None:
        """Called when this screen is popped off the stack."""

    def refresh(self) -> None:
        """Rebuilds this screen's widgets."""
        self.injection.stack.redraw()

    def build(self) -> list[UObject]:
        """Creates all the widgets for this screen."""
        widgets: list[UObject] = []

        for row in self.get_header():
            if row.callback is None:
                widgets.append(self.injection.create_label(row.text))
            else:
                widgets.append(
                    self.injection.create_button(row.text, row.callback, tooltip=row.tooltip),
                )

        rows = self.get_rows()
        num_pages = max(1, (len(rows) + ROWS_PER_PAGE - 1) // ROWS_PER_PAGE)
        self.page = min(self.page, num_pages - 1)
        start = self.page * ROWS_PER_PAGE

        for row in rows[start : start + ROWS_PER_PAGE]:
            if row.callback is None:
                widgets.append(self.injection.create_label(row.text))
            else:
                widgets.append(
                    self.injection.create_button(row.text, row.callback, tooltip=row.tooltip),
                )

        if num_pages > 1:

            def change_page(delta: int) -> None:
                self.page = (self.page + delta) % num_pages
                self.refresh()

            widgets.append(
                self.injection.create_button(
                    f"NEXT PAGE ({self.page + 1}/{num_pages})",
                    lambda: change_page(1),
                ),
            )
            if self.page > 0:
                widgets.append(
                    self.injection.create_button("PREVIOUS PAGE", lambda: change_page(-1)),
                )

        widgets.append(self.injection.create_button("BACK", self.injection.stack.pop))
        return widgets


class ScreenStack:
    """Tracks which screens are open, so that back goes to the right place."""

    injection: MainMenuInjection
    screens: list[Screen]
    last_pop_time: float

    def __init__(self, injection: MainMenuInjection) -> None:
        self.injection = injection
        self.screens = []
        self.last_pop_time = 0

    def pop_from_back_key(self) -> None:
        """
        Pops a screen in response to the game's back key.

        Escape can also be consumed by our own key listeners (e.g. cancelling a rebind) - if one of
        those just popped a screen, ignore the back key so we don't go back twice.
        """
        if time.monotonic() - self.last_pop_time < 0.25:  # noqa: PLR2004
            return
        self.pop()

    def push(self, screen: Screen) -> None:
        self.screens.append(screen)
        self.redraw()

    def pop(self) -> None:
        self.last_pop_time = time.monotonic()
        if self.screens:
            self.screens.pop().on_close()
        if self.screens:
            self.redraw()
        else:
            self.injection.restore_main_menu()

    def redraw(self) -> None:
        if not self.screens:
            self.injection.restore_main_menu()
            return
        try:
            self.injection.show_rows(self.screens[-1].build())
        except Exception:  # noqa: BLE001
            logging.error("[irr_mod_menu] Failed to draw mods menu")
            import traceback  # noqa: PLC0415

            traceback.print_exc()


# region Mod list


class ModListScreen(Screen):
    def get_header(self) -> list[Row]:
        return []

    def get_rows(self) -> list[Row]:
        rows: list[Row] = []
        for mod in get_ordered_mod_list():
            status = "" if mod.enabling_locked else (" [ON]" if mod.is_enabled else " [OFF]")
            rows.append(
                Row(
                    f"{mod.name.upper()}{status}",
                    lambda mod=mod: self.injection.stack.push(ModScreen(self.injection, mod)),
                    tooltip=shorten(plain(mod.description), 600),
                ),
            )
        return rows


# endregion
# region Mod / options


def option_rows(screen: Screen, mod: Mod, options: Sequence[BaseOption]) -> list[Row]:
    """
    Creates the rows for a list of options.

    Args:
        screen: The screen the rows are being shown on.
        mod: The mod the options belong to.
        options: The options.
    Returns:
        A list of rows.
    """
    injection = screen.injection
    rows: list[Row] = []

    def changed() -> None:
        mod.save_settings()
        screen.refresh()

    for option in options:
        if option.is_hidden or isinstance(option, HiddenOption):
            continue

        name = option.display_name
        tooltip = shorten(plain(option.description), 600) if option.description else ""

        match option:
            case BoolOption():

                def toggle(opt: BoolOption = option) -> None:
                    opt.value = not opt.value
                    changed()

                if option.value:
                    value_text = option.true_text or "ON"
                else:
                    value_text = option.false_text or "OFF"
                rows.append(Row(f"{name}: {value_text}", toggle, tooltip))

            case SpinnerOption() | DropdownOption():

                def cycle(opt: SpinnerOption | DropdownOption = option) -> None:
                    if not opt.choices:
                        return
                    try:
                        idx = opt.choices.index(opt.value)
                    except ValueError:
                        idx = -1
                    opt.value = opt.choices[(idx + 1) % len(opt.choices)]
                    changed()

                rows.append(Row(f"{name}: {option.value}", cycle, tooltip))

            case SliderOption():
                rows.append(
                    Row(
                        f"{name}: {format_slider(option)}",
                        lambda opt=option: injection.stack.push(
                            SliderScreen(injection, mod, opt),
                        ),
                        tooltip,
                    ),
                )

            case ButtonOption():

                def press(opt: ButtonOption = option) -> None:
                    if opt.on_press is not None:
                        opt.on_press(opt)
                    screen.refresh()

                rows.append(Row(name, press, tooltip))

            case KeybindOption():
                key_text = option.value or "UNBOUND"
                if option.is_rebindable:
                    rows.append(
                        Row(
                            f"{name}: {key_text}",
                            lambda opt=option: injection.stack.push(
                                RebindScreen(injection, mod, opt),
                            ),
                            tooltip,
                        ),
                    )
                else:
                    rows.append(Row(f"{name}: {key_text}"))

            case GroupedOption():
                rows.append(Row(name.upper()))
                rows.extend(option_rows(screen, mod, option.children))

            case NestedOption():
                rows.append(
                    Row(
                        f"{name} >",
                        lambda opt=option: injection.stack.push(
                            OptionsScreen(injection, mod, opt.display_name, opt.children),
                        ),
                        tooltip,
                    ),
                )

            case _:
                logging.dev_warning(
                    f"[irr_mod_menu] Unknown option type {type(option).__name__}, skipping",
                )

    return rows


def format_slider(option: SliderOption) -> str:
    if option.is_integer:
        return str(round(option.value))
    return f"{option.value:g}"


class ModScreen(Screen):
    mod: Mod

    def __init__(self, injection: MainMenuInjection, mod: Mod) -> None:
        super().__init__(injection)
        self.mod = mod

    def get_header(self) -> list[Row]:
        mod = self.mod
        header = [Row(f"{mod.name.upper()} - {mod.version} - BY {mod.author.upper()}")]
        description = plain(mod.description)
        if description:
            header.append(Row(shorten(description)))

        if not mod.enabling_locked:

            def toggle() -> None:
                if mod.is_enabled:
                    mod.disable()
                else:
                    mod.enable()
                self.refresh()

            header.append(Row("DISABLE" if mod.is_enabled else "ENABLE", toggle))
        return header

    def get_rows(self) -> list[Row]:
        rows = option_rows(self, self.mod, self.mod.options)
        for keybind in self.mod.keybinds:
            if keybind.is_hidden:
                continue
            key_text = keybind.key or "UNBOUND"
            if keybind.is_rebindable:
                rows.append(
                    Row(
                        f"{keybind.display_name}: {key_text}",
                        lambda kb=keybind: self.injection.stack.push(
                            RebindScreen(self.injection, self.mod, kb),
                        ),
                        shorten(plain(keybind.description), 600) if keybind.description else "",
                    ),
                )
            else:
                rows.append(Row(f"{keybind.display_name}: {key_text}"))
        return rows


class OptionsScreen(Screen):
    mod: Mod
    title: str
    options: Sequence[BaseOption]

    def __init__(
        self,
        injection: MainMenuInjection,
        mod: Mod,
        title: str,
        options: Sequence[BaseOption],
    ) -> None:
        super().__init__(injection)
        self.mod = mod
        self.title = title
        self.options = options

    def get_header(self) -> list[Row]:
        return [Row(self.title.upper())]

    def get_rows(self) -> list[Row]:
        return option_rows(self, self.mod, self.options)


class SliderScreen(Screen):
    mod: Mod
    option: SliderOption

    def __init__(self, injection: MainMenuInjection, mod: Mod, option: SliderOption) -> None:
        super().__init__(injection)
        self.mod = mod
        self.option = option

    def get_header(self) -> list[Row]:
        opt = self.option
        return [
            Row(f"{opt.display_name.upper()}: {format_slider(opt)}"),
            Row(f"RANGE: {opt.min_value:g} TO {opt.max_value:g}"),
        ]

    def get_rows(self) -> list[Row]:
        opt = self.option

        def adjust(steps: float) -> None:
            new_value = min(opt.max_value, max(opt.min_value, opt.value + steps * opt.step))
            if opt.is_integer:
                new_value = round(new_value)
            opt.value = new_value
            self.mod.save_settings()
            self.refresh()

        def reset() -> None:
            opt.value = opt.default_value
            self.mod.save_settings()
            self.refresh()

        return [
            Row(f"+{opt.step:g}", lambda: adjust(1)),
            Row(f"-{opt.step:g}", lambda: adjust(-1)),
            Row(f"+{opt.step * 10:g}", lambda: adjust(10)),
            Row(f"-{opt.step * 10:g}", lambda: adjust(-10)),
            Row("RESET TO DEFAULT", reset),
        ]


class RebindScreen(Screen):
    """Waits for the next key press, and binds it."""

    mod: Mod
    target: KeybindOption | KeybindType
    handle: object | None

    def __init__(
        self,
        injection: MainMenuInjection,
        mod: Mod,
        target: KeybindOption | KeybindType,
    ) -> None:
        super().__init__(injection)
        self.mod = mod
        self.target = target
        self.handle = None
        self.start_listening()

    def start_listening(self) -> None:
        from keybinds.keybinds import register_keybind  # noqa: PLC0415
        from mods_base.keybinds import EInputEvent  # noqa: PLC0415

        def on_key(key: str) -> None:
            # Ignore mouse clicks, otherwise clicking the back button would rebind to it
            if key in {"LeftMouseButton", "RightMouseButton"}:
                return
            self.stop_listening()
            if key == "Escape":
                pass
            elif key == "BackSpace":
                self.set_key(None)
            else:
                self.set_key(key)
            self.injection.stack.pop()

        self.handle = register_keybind(None, EInputEvent.IE_Pressed, False, on_key)

    def stop_listening(self) -> None:
        if self.handle is None:
            return
        from keybinds.keybinds import deregister_keybind  # noqa: PLC0415

        deregister_keybind(self.handle)
        self.handle = None

    def set_key(self, key: str | None) -> None:
        if isinstance(self.target, KeybindOption):
            self.target.value = key
        else:
            self.target.key = key
        self.mod.save_settings()

    def on_close(self) -> None:
        self.stop_listening()

    def get_header(self) -> list[Row]:
        name = self.target.display_name
        return [
            Row(f"REBINDING {name.upper()}"),
            Row("PRESS A KEY TO BIND IT. ESCAPE CANCELS, BACKSPACE UNBINDS."),
        ]

    def get_rows(self) -> list[Row]:
        return []


# endregion
