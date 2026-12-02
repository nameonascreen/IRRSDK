"""
The mods screen, built as a copy of the game's own Settings screen.

We create a second WB_Settings widget (kept out of the menu's widget pool, so the real settings screen
is untouched), swap its tabs for "Installed" and "Browse", and fill each tab's page with the game's
own section headers and setting rows. Rows are configured through the same API the game's
data-driven settings pages use (ApplySettingDefinition / DisplaySettingValue), and value changes are
routed back to us through the page's HandleBarValueCommitted.
"""

from __future__ import annotations

import ctypes
import threading
import time
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import unrealsdk
from mods_base import (
    BaseOption,
    BoolOption,
    ButtonOption,
    DropdownOption,
    GroupedOption,
    HiddenOption,
    KeybindOption,
    Mod,
    ModType,
    NestedOption,
    SliderOption,
    SpinnerOption,
    get_ordered_mod_list,
    html_to_plain_text,
)
from mods_base.mod_list import base_mod
from unrealsdk import logging
from unrealsdk.hooks import Block, Type, add_hook
from unrealsdk.unreal import UObject, WeakPointer, WrappedStruct

from . import repos

if TYPE_CHECKING:
    from unrealsdk.unreal import BoundFunction

WB_SETTINGS = "/Game/Blueprints/UICore/Widgets/Settings/WB_Settings.WB_Settings_C"
MENU_MASTER = (
    "/Game/ThirdParty/UltimateShooterKit/UltimateMenu/UserInterface/WB_MenuMaster.WB_MenuMaster_C"
)
WIDGET_BLUEPRINT_LIBRARY = "/Script/UMG.WidgetBlueprintLibrary"
SLATE_VISIBILITY = "/Script/UMG.ESlateVisibility"
IRR_UI = "/Script/IRRCoreUI."
SETTING_PAGE = IRR_UI + "IRRBaseSettingPageWidget"
KEY_STRUCT = "/Script/InputCore.Key"

HOOK_ID = "irr_mod_menu_settings"

TAB_INSTALLED = "IRRSDK_Installed"
TAB_BROWSE = "IRRSDK_Browse"
# The Browse tab's "every repository" view
ALL_REPOS = "*all*"

# Buttons on the settings screen which make no sense for mods
HIDDEN_WIDGETS = ("Save", "Reset", "Load", "Import", "Export", "ApplyBox", "AISettingsBox")

# How much the button in the info panel's corner is scaled down from main menu button size
HEADER_BUTTON_SCALE = 0.62
# A menu button's text is inset this far from its left edge (unscaled); fitted buttons mirror it
BUTTON_TEXT_INSET = 32.0
FALLBACK_BUTTON_WIDTH = 220.0
# Fractions of the 584 wide border texture kept unstretched at each end: the border line on the
# left, the border line + corner notch on the right
BUTTON_EDGE_LEFT = 0.04
BUTTON_EDGE_RIGHT = 0.07

GREEN = (0.30, 0.80, 0.30)
RED = (0.90, 0.25, 0.20)
AMBER = (0.95, 0.70, 0.20)

RowKind = Literal["switcher", "selector", "slider", "keybind"]


# region Helpers


def set_value_text(widget: UObject, text: str, color: tuple[float, float, float] | None) -> None:
    widget.SetText(text)
    if color is not None:
        widget.SetColorAndOpacity(
            make_struct(
                "/Script/SlateCore.SlateColor",
                SpecifiedColor=make_struct(
                    "/Script/CoreUObject.LinearColor",
                    R=color[0],
                    G=color[1],
                    B=color[2],
                    A=1.0,
                ),
            ),
        )


def fit_button_to_text(button: UObject) -> None:
    """
    Narrows a main menu button (584 wide by default) to fit its text.

    The width comes from a size box's minimum width. The border is one 584x62 box brush whose
    margins are 0.5 on every side - the whole left/right halves are the fixed "edges", so at any
    narrower width they get crushed and the border/notch break. Re-slice the brushes so only a thin
    strip at each end (the actual border line and corner notch) is fixed, and the plain middle
    stretches.
    """
    text = button.ButtonTextBlock
    width = FALLBACK_BUTTON_WIDTH
    if text is not None:
        try:
            text.ForceLayoutPrepass()
            measured = float(text.GetDesiredSize().X)
            if measured > 0:
                # The text sits after a left inset - mirror it on the right
                width = measured + 2 * BUTTON_TEXT_INSET
        except Exception:  # noqa: BLE001
            logging.dev_warning(traceback.format_exc())

    def visit(widget: UObject | None, depth: int) -> None:
        if widget is None or depth > 12:
            return
        if widget.Class.Name == "SizeBox":
            with_suppress(lambda: widget.SetMinDesiredWidth(width))
            return  # The outer one is the button's - don't touch anything inside the frame
        get_count = getattr(widget, "GetChildrenCount", None)
        if get_count is None:
            return
        try:
            count = get_count()
        except Exception:  # noqa: BLE001
            return
        for i in range(count):
            visit(widget.GetChildAt(i), depth + 1)

    visit(button.WidgetTree.RootWidget, 0)

    margin = make_struct(
        "/Script/SlateCore.Margin",
        Left=BUTTON_EDGE_LEFT,
        Top=0.5,
        Right=BUTTON_EDGE_RIGHT,
        Bottom=0.5,
    )
    for name in ("ButtonBorderBrush_Standard", "ButtonBorderBrush_Hovered", "ButtonBorderBrush_Selected"):
        try:
            brush = getattr(button, name)
            brush.Margin = margin
            setattr(button, name, brush)
        except Exception:  # noqa: BLE001
            logging.dev_warning(traceback.format_exc())
    border = button.ButtonBorder
    if border is not None:
        try:
            border.SetBrush(button.ButtonBorderBrush_Standard)
        except Exception:  # noqa: BLE001
            logging.dev_warning(traceback.format_exc())


def describe_brush(brush: Any) -> str:
    try:
        m = brush.Margin
        return (
            f"draw={brush.DrawAs} tile={brush.Tiling} img={brush.ImageSize.X:.0f}x{brush.ImageSize.Y:.0f}"
            f" margin=({m.Left:.3f},{m.Top:.3f},{m.Right:.3f},{m.Bottom:.3f})"
            f" res={brush.ResourceObject.Name if brush.ResourceObject else None}"
        )
    except Exception as ex:  # noqa: BLE001
        return f"<brush err {ex}>"


def dump_widget(widget: UObject | None, lines: list[str], depth: int = 0) -> None:
    if widget is None or depth > 14:
        return
    pad = "  " * depth
    try:
        size = widget.GetCachedGeometry().GetLocalSize() if hasattr(widget, "GetCachedGeometry") else None
        size_text = f"{size.X:.0f}x{size.Y:.0f}" if size is not None else "?"
    except Exception:  # noqa: BLE001
        size_text = "?"
    extra = ""
    slot = widget.Slot
    if slot is not None:
        with_suppress(lambda: None)
        try:
            p = slot.Padding
            extra += f" slotpad=({p.Left:.0f},{p.Top:.0f},{p.Right:.0f},{p.Bottom:.0f})"
        except Exception:  # noqa: BLE001
            pass
        for attr in ("HorizontalAlignment", "VerticalAlignment"):
            try:
                extra += f" {attr[0]}={getattr(slot, attr)}"
            except Exception:  # noqa: BLE001
                pass
    cls = widget.Class.Name
    try:
        if cls == "Border":
            extra += f" brush[{describe_brush(widget.Background)}] pad={widget.Padding.Left:.0f},{widget.Padding.Right:.0f}"
        elif cls == "Image":
            extra += f" brush[{describe_brush(widget.Brush)}]"
        elif cls == "SizeBox":
            extra += (
                f" w={widget.bOverride_WidthOverride}/{widget.WidthOverride:.0f}"
                f" h={widget.bOverride_HeightOverride}/{widget.HeightOverride:.0f}"
                f" minw={widget.bOverride_MinDesiredWidth}/{widget.MinDesiredWidth:.0f}"
            )
        clip = widget.Clipping
        extra += f" clip={clip}"
    except Exception:  # noqa: BLE001
        pass
    lines.append(f"{pad}{cls} {widget.Name} [{size_text}] vis={widget.Visibility}{extra}")
    tree = getattr(widget, "WidgetTree", None)
    if tree is not None and depth > 0:
        dump_widget(tree.RootWidget, lines, depth + 1)
        return
    get_count = getattr(widget, "GetChildrenCount", None)
    if get_count is None:
        return
    try:
        count = get_count()
    except Exception:  # noqa: BLE001
        return
    for i in range(count):
        dump_widget(widget.GetChildAt(i), lines, depth + 1)


def dump_button_layouts(button: UObject) -> None:
    lines: list[str] = ["===== our button"]
    try:
        lines.append(f"standard brush: {describe_brush(button.ButtonBorderBrush_Standard)}")
        dump_widget(button.WidgetTree.RootWidget, lines)
        if screen is not None and screen.button_template is not None:
            template = screen.button_template()
            if template is not None:
                lines.append("===== main menu button")
                dump_widget(template.WidgetTree.RootWidget, lines)
    except Exception:  # noqa: BLE001
        lines.append(traceback.format_exc())
    out = Path(__file__).resolve().parent.parent / "button_dump.txt"
    out.write_text("\n".join(lines), encoding="utf-8")
    logging.dev_warning(f"[Mods] Wrote {out}")


def mod_id_of(mod: Mod) -> str | None:
    """Gets the folder / .sdkmod name a mod was loaded from."""
    if mod.settings_file is not None:
        return Path(mod.settings_file).stem
    return None


def with_suppress(func: Callable[[], Any]) -> None:
    try:
        func()
    except Exception:  # noqa: BLE001
        pass


def plain(text: str) -> str:
    try:
        return html_to_plain_text(text).strip()
    except Exception:  # noqa: BLE001
        return text.strip()


def make_struct(name: str, **fields: Any) -> WrappedStruct:
    """Creates one of the game's structs, by full path or by IRRCoreUI short name."""
    path = name if name.startswith("/") else IRR_UI + name
    struct = WrappedStruct(unrealsdk.find_object("ScriptStruct", path))
    for key, value in fields.items():
        setattr(struct, key, value)
    return struct


_enum_cache: dict[str, Any] = {}


def enum(path: str) -> Any:
    if path not in _enum_cache:
        _enum_cache[path] = unrealsdk.find_enum(path if path.startswith("/") else IRR_UI + path)
    return _enum_cache[path]


def widget_lib() -> UObject:
    return unrealsdk.find_class(WIDGET_BLUEPRINT_LIBRARY).ClassDefaultObject


def same(a: UObject | None, b: UObject | None) -> bool:
    return a is not None and b is not None and a._get_address() == b._get_address()


def read_clipboard() -> str:
    """Reads text from the Windows clipboard."""
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    user32.GetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = (ctypes.c_void_p,)
    kernel32.GlobalUnlock.argtypes = (ctypes.c_void_p,)
    cf_unicodetext = 13
    if not user32.OpenClipboard(None):
        return ""
    try:
        handle = user32.GetClipboardData(cf_unicodetext)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def run_on_game_thread(callback: Callable[[], None]) -> None:
    from keybinds.keybinds import run_on_game_thread as native  # noqa: PLC0415

    native(callback)


# endregion
# region Row specs


@dataclass
class RowSpec:
    """Everything needed to create and drive one setting row."""

    id: str
    label: str
    kind: RowKind = "switcher"
    description: str = ""
    options: Sequence[str] = ()
    # Option index for switchers/selectors (-1 = nothing selected), number for sliders, key name
    # (or None) for keybinds
    value: Any = 0
    min_value: float = 0
    max_value: float = 1
    digits: int = 0
    # Buttons are switchers which deselect themselves after being clicked
    is_button: bool = False
    disabled: bool = False
    disabled_reason: str = ""
    on_commit: Callable[[Any], None] | None = None
    # Run when the row itself (not its arrows) is clicked. Defaults to showing the description.
    on_click: Callable[[], None] | None = None
    page: WeakPointer | None = None
    # If false, the row's left/right arrows are hidden (buttons never show them)
    arrows: bool = True
    # For buttons showing a value: option index -> (r, g, b) colour of the value text
    value_colors: dict[int, tuple[float, float, float]] = field(default_factory=dict)
    # The text block showing the value on a button, so it can be updated in place
    value_widget: WeakPointer | None = None
    # A number to show in a yellow badge filling the button's cut corner (0 = no badge)
    badge: int = 0


@dataclass
class Section:
    title: str
    rows: list[RowSpec] = field(default_factory=list[RowSpec])


def option_rows(mod: Mod, options: Sequence[BaseOption], prefix: str) -> list[Section | RowSpec]:
    """Converts a mod's options into rows (and sub-sections for grouped/nested options)."""
    out: list[Section | RowSpec] = []

    def saved() -> None:
        mod.save_settings()

    for option in options:
        if option.is_hidden or isinstance(option, HiddenOption):
            continue
        row_id = f"{prefix}.{option.identifier}"
        desc = plain(option.description) if option.description else ""

        match option:
            case BoolOption():
                labels = [option.false_text or "Off", option.true_text or "On"]

                def set_bool(v: Any, opt: BoolOption = option) -> None:
                    opt.value = bool(v)
                    saved()

                out.append(
                    RowSpec(
                        row_id,
                        option.display_name,
                        "switcher",
                        desc,
                        labels,
                        int(bool(option.value)),
                        on_commit=set_bool,
                    ),
                )

            case SpinnerOption() | DropdownOption():
                choices = list(option.choices)
                try:
                    idx = choices.index(option.value)
                except ValueError:
                    idx = 0

                def set_choice(v: Any, opt: Any = option, ch: list[str] = choices) -> None:
                    if 0 <= v < len(ch):
                        opt.value = ch[v]
                        saved()

                out.append(
                    RowSpec(
                        row_id,
                        option.display_name,
                        "selector",
                        desc,
                        choices,
                        idx,
                        on_commit=set_choice,
                    ),
                )

            case SliderOption():
                if option.is_integer:
                    digits = 0
                else:
                    step = f"{option.step:g}"
                    digits = len(step.split(".")[1]) if "." in step else 1

                def set_slider(v: Any, opt: SliderOption = option) -> None:
                    value = float(v)
                    if opt.step > 0:
                        value = opt.min_value + round((value - opt.min_value) / opt.step) * opt.step
                    value = min(max(value, opt.min_value), opt.max_value)
                    opt.value = round(value) if opt.is_integer else value
                    saved()

                out.append(
                    RowSpec(
                        row_id,
                        option.display_name,
                        "slider",
                        desc,
                        value=float(option.value),
                        min_value=option.min_value,
                        max_value=option.max_value,
                        digits=digits,
                        on_commit=set_slider,
                    ),
                )

            case ButtonOption():

                def press(_v: Any, opt: ButtonOption = option) -> None:
                    if opt.on_press is not None:
                        opt.on_press(opt)

                out.append(
                    RowSpec(
                        row_id,
                        option.display_name,
                        "switcher",
                        desc,
                        ["Run"],
                        -1,
                        is_button=True,
                        on_commit=press,
                    ),
                )

            case KeybindOption():

                def set_key(v: Any, opt: KeybindOption = option) -> None:
                    opt.value = v
                    saved()

                out.append(
                    RowSpec(
                        row_id,
                        option.display_name,
                        "keybind",
                        desc,
                        value=option.value,
                        disabled=not option.is_rebindable,
                        disabled_reason="This keybind can't be changed.",
                        on_commit=set_key,
                    ),
                )

            case GroupedOption() | NestedOption():
                section = Section(option.display_name)
                nested: list[Section | RowSpec] = []
                for child in option_rows(mod, option.children, row_id):
                    if isinstance(child, Section):
                        child.title = f"{option.display_name}: {child.title}"
                        nested.append(child)
                    else:
                        section.rows.append(child)
                out.append(section)
                out.extend(nested)

            case _:
                logging.dev_warning(f"[Mods] Unknown option type {type(option).__name__}")
    return out


def mod_sections(mod: Mod, index: int) -> list[Section]:
    prefix = f"mod{index}"
    info = plain(mod.description)
    byline = f"Version {mod.version} by {mod.author}"
    description = f"{info}\n\n{byline}" if info else byline

    main = Section(mod.name)
    extra: list[Section] = []

    if mod.enabling_locked:
        main.rows.append(
            RowSpec(
                f"{prefix}.status",
                "Mod Status",
                "switcher",
                description,
                ["Always On" if mod.is_enabled else "Off"],
                0,
                disabled=True,
                disabled_reason="This mod is always enabled.",
            ),
        )
    else:

        def toggle(v: Any) -> None:
            if v == 1 and not mod.is_enabled:
                mod.enable()
            elif v == 0 and mod.is_enabled:
                mod.disable()

        main.rows.append(
            RowSpec(
                f"{prefix}.status",
                "Mod Status",
                "switcher",
                description,
                ["Disabled", "Enabled"],
                int(mod.is_enabled),
                on_commit=toggle,
            ),
        )

    for entry in option_rows(mod, mod.options, prefix):
        if isinstance(entry, Section):
            entry.title = f"{mod.name}: {entry.title}"
            extra.append(entry)
        else:
            main.rows.append(entry)

    for keybind in mod.keybinds:
        if keybind.is_hidden:
            continue

        def set_kb(v: Any, kb: Any = keybind) -> None:
            kb.key = v
            mod.save_settings()

        main.rows.append(
            RowSpec(
                f"{prefix}.kb.{keybind.identifier}",
                keybind.display_name,
                "keybind",
                plain(keybind.description) if keybind.description else "",
                value=keybind.key,
                disabled=not keybind.is_rebindable,
                disabled_reason="This keybind can't be changed.",
                on_commit=set_kb,
            ),
        )
    return [main, *extra]


# endregion
# region Screen


class ModsScreen:
    """Our copy of the settings screen."""

    widget: WeakPointer
    menu_master: WeakPointer
    pages: dict[str, WeakPointer]
    # bar address -> (bar, spec)
    bars: dict[int, tuple[WeakPointer, RowSpec]]
    # Main menu style buttons: address -> (button, spec)
    buttons: dict[int, tuple[WeakPointer, RowSpec]]
    button_template: WeakPointer | None
    # Info panels we're showing details in (the game shouldn't hide/replace these)
    detail_infos: set[int]
    # Mods uninstalled this session (kept as a safety net in case one couldn't fully unload)
    uninstalled: set[str]
    # What the Browse tab shows: None (the repositories), ALL_REPOS, or a repository's spec
    browse_view: str | None
    header_button: WeakPointer | None
    row_class: UObject | None
    header_class: UObject | None
    busy: set[str]

    def __init__(self, menu_master: UObject, owner: UObject) -> None:
        self.menu_master = WeakPointer(menu_master)
        self.pages = {}
        self.bars = {}
        self.buttons = {}
        self.button_template = None
        self.detail_infos = set()
        self.uninstalled = set()
        self.header_button = None
        self.row_class = None
        self.header_class = None
        self.busy = set()
        self.browse_view = None

        settings_cls = unrealsdk.find_class(WB_SETTINGS)
        widget = widget_lib().Create(owner, settings_cls, owner.GetOwningPlayer())
        self.widget = WeakPointer(widget)

        # Replace the tabs before the widget gets constructed, so the game's pages are never built
        tab_menu = widget.TabMenu
        template = tab_menu.PreregisteredTabInfoArray[0]
        self.descriptors = [
            self.make_tab(template, TAB_INSTALLED, "Installed"),
            self.make_tab(template, TAB_BROWSE, "Browse"),
        ]
        tab_menu.PreregisteredTabInfoArray = self.descriptors

        menu_master.ContentSwitcher.AddChild(widget)

    @staticmethod
    def make_tab(template: WrappedStruct, tab_id: str, text: str) -> WrappedStruct:
        desc = WrappedStruct(template._type)
        desc.TabType = template.TabType
        desc.TabId = tab_id
        desc.TabText = text
        desc.IconBrush = template.IconBrush
        desc.bEnabled = True
        desc.TabButtonClass = template.TabButtonClass
        # The gameplay settings page: a scroll box, a settings container and an info panel
        desc.TabContentClass = template.TabContentClass
        return desc

    def is_valid(self) -> bool:
        widget = self.widget()
        master = self.menu_master()
        if widget is None or master is None:
            return False
        return same(widget.GetParent(), master.ContentSwitcher)

    def is_ours(self, obj: UObject) -> bool:
        return same(obj, self.widget())

    # region Showing

    def ensure_tabs(self) -> None:
        """Makes sure our tabs are the ones registered, in case the game set them up early."""
        widget = self.widget()
        if widget is None:
            return
        tab_menu = widget.TabMenu
        ids = [str(d.TabId) for d in tab_menu.PreregisteredTabInfoArray]
        created = all(d.CreatedTabContentWidget is not None for d in tab_menu.PreregisteredTabInfoArray)
        if ids == [TAB_INSTALLED, TAB_BROWSE] and created:
            return
        tab_menu.RemoveAllTabs()
        tab_menu.PreregisteredTabInfoArray = self.descriptors
        for i, desc in enumerate(self.descriptors):
            tab_menu.RegisterTab(desc, i)
        tab_menu.SelectTabByIndex(0, True)

    def collect_pages(self) -> None:
        widget = self.widget()
        if widget is None:
            return
        for desc in widget.TabMenu.PreregisteredTabInfoArray:
            page = desc.CreatedTabContentWidget
            if page is not None:
                self.pages[str(desc.TabId)] = WeakPointer(page)
                if self.row_class is None:
                    self.grab_classes(page)

    def grab_classes(self, page: UObject) -> None:
        """Takes the row/header widget classes from the template page, before we clear it."""
        for name in ("ViewmodelFOV", "MouseSensitivity_Slider", "ToggleAim"):
            bar = getattr(page, name, None)
            if bar is not None:
                self.row_class = bar.Class
                break
        if self.row_class is None:
            self.row_class = unrealsdk.find_class(
                "/Game/Blueprints/UICore/Widgets/Settings/WB_SingleSettingBar.WB_SingleSettingBar_C",
            )
        register_bar_hooks(self.row_class)
        header = getattr(page, "W_InventorySection", None)
        self.header_class = header.Class if header is not None else page.SectionHeaderClass

    def restyle(self) -> None:
        """Retitles the screen and hides the buttons we don't use."""
        widget = self.widget()
        if widget is None:
            return
        try:
            headline = widget.W_IRR_Headline
            headline.Text = "Mods"
            headline.Headline.SetText("Mods")
        except (AttributeError, ValueError, TypeError) as ex:
            logging.dev_warning(f"[Mods] Couldn't retitle: {ex}")
        collapsed = enum(SLATE_VISIBILITY).Collapsed
        for name in HIDDEN_WIDGETS:
            child = getattr(widget, name, None)
            if child is not None:
                child.SetVisibility(collapsed)

    def show(self, main_menu: UObject) -> None:
        widget = self.widget()
        master = self.menu_master()
        if widget is None or master is None:
            return

        self.button_template = WeakPointer(main_menu.Settings)

        # Make back go to the main menu, same as the real settings screen
        try:
            master.Save_LastStep(main_menu.Class, widget.Class)
        except Exception:  # noqa: BLE001
            logging.dev_warning(traceback.format_exc())

        master.CurrentContent = widget
        master.ContentSwitcher.SetActiveWidget(widget)
        try:
            master.PlayAnimation(master.ContentIN, 0, 1, 0, 1, False)
        except Exception:  # noqa: BLE001
            logging.dev_warning(traceback.format_exc())
        try:
            widget.On_Panel_Loaded()
        except Exception:  # noqa: BLE001
            logging.dev_warning(traceback.format_exc())

        # The screen is visible from here on, so don't let errors fall through to the old menu
        for step in (self.ensure_tabs, self.collect_pages, self.restyle, self.rebuild_all):
            try:
                step()
            except Exception:  # noqa: BLE001
                logging.error(f"[Mods] Mods screen setup step '{step.__name__}' failed")
                traceback.print_exc()
        repos.cache.refresh()

    # endregion
    # region Building pages

    def rebuild_all(self) -> None:
        for name, build in (("Installed", self.rebuild_installed), ("Browse", self.rebuild_browse)):
            try:
                build()
            except Exception:  # noqa: BLE001
                logging.error(f"[Mods] Failed to build the {name} tab")
                traceback.print_exc()

    def get_page(self, tab_id: str) -> UObject | None:
        weak = self.pages.get(tab_id)
        page = weak() if weak is not None else None
        if page is None:
            logging.warning(f"[Mods] No page for tab {tab_id}")
        return page

    def populate(self, tab_id: str, sections: list[Section]) -> None:
        page = self.get_page(tab_id)
        if page is None:
            return
        container = page.SettingsContainer
        if container is None:
            logging.warning(f"[Mods] Page for tab {tab_id} has no settings container")
            return
        self.build_rows(page, container, sections)

    def build_rows(self, page: UObject, container: UObject, sections: list[Section]) -> None:
        # Forget the old rows in this container
        for table in (self.bars, self.buttons):
            for addr, (weak, _) in list(table.items()):
                widget = weak()
                if widget is None or same(widget.GetParent(), container):
                    del table[addr]
        container.ClearChildren()

        lib = widget_lib()
        pc = page.GetOwningPlayer()
        setting_type = enum("EIRRSettingType")
        if not getattr(self, "_logged_enum", False):
            self._logged_enum = True
            logging.dev_warning(f"[Mods] EIRRSettingType members: {dict(setting_type.__members__)}")
        # Look up by value - the member names differ between game builds
        kind_map = {
            "switcher": setting_type(0),
            "selector": setting_type(1),
            "slider": setting_type(2),
            "keybind": setting_type(3),
        }

        for section in sections:
            if not section.rows:
                continue
            if section.title and self.header_class is not None:
                header = lib.Create(page, self.header_class, pc)
                container.AddChild(header)
                try:
                    header.SetText(section.title)
                except (AttributeError, TypeError, ValueError):
                    header.SectionNameText.SetText(section.title)
                self.pad(header, page.HeaderPadding)

            count = len(section.rows)
            for idx, spec in enumerate(section.rows):
                try:
                    if spec.is_button or not spec.arrows:
                        self.add_button(page, container, spec)
                    else:
                        self.add_row(page, container, spec, idx, count, kind_map[spec.kind])
                except Exception:  # noqa: BLE001
                    logging.error(f"[Mods] Failed to create row '{spec.label}'")
                    traceback.print_exc()

    @staticmethod
    def pad(widget: UObject, margin: Any) -> None:
        slot = widget.Slot
        if slot is None:
            return
        try:
            slot.SetPadding(margin)
        except (AttributeError, TypeError, ValueError):
            pass

    def add_button(
        self,
        page: UObject,
        container: UObject,
        spec: RowSpec,
        template: UObject | None = None,
    ) -> UObject:
        """Adds a row as a main menu style button (which has the main menu's hover highlight)."""
        if template is None:
            template = self.button_template() if self.button_template is not None else None
        if template is None:
            raise RuntimeError("no main menu button to copy")

        text = spec.label
        value_text = ""
        if not spec.is_button and spec.options and 0 <= int(spec.value) < len(spec.options):
            value_text = spec.options[int(spec.value)]

        button = widget_lib().Create(page, template.Class, page.GetOwningPlayer())
        for prop in (
            "FontPreset",
            "ButtonType",
            "GlowColor",
            "ContentPadding",
            "ButtonBorderBrush_Standard",
            "ButtonBorderBrush_Hovered",
            "ButtonBorderBrush_Selected",
            "Vertical Alignment",
            "Horizontal Alignment",
        ):
            try:
                setattr(button, prop, getattr(template, prop))
            except (AttributeError, TypeError, ValueError):
                pass
        button.Text = text
        container.AddChild(button)
        try:
            button.PreConstruct(False)
        except (AttributeError, TypeError):
            pass
        button.SetText(text)

        slot = button.Slot
        template_slot = template.Slot
        if slot is not None and template_slot is not None:
            for prop, setter in (("Padding", "SetPadding"), ("HorizontalAlignment", "SetHorizontalAlignment")):
                try:
                    getattr(slot, setter)(getattr(template_slot, prop))
                except (AttributeError, TypeError, ValueError):
                    pass

        try:
            value_widget = self.layout_button_text(
                button,
                value_text,
                spec.value_colors.get(int(spec.value)),
            )
            if value_widget is not None:
                spec.value_widget = WeakPointer(value_widget)
        except Exception:  # noqa: BLE001
            logging.dev_warning(traceback.format_exc())

        if spec.badge > 0:
            try:
                add_corner_badge(page, button, spec.badge)
            except Exception:  # noqa: BLE001
                logging.dev_warning(traceback.format_exc())

        if spec.disabled or (spec.on_click is None and spec.on_commit is None):
            button.SetIsEnabled(False)

        spec.page = WeakPointer(page)
        self.buttons[button._get_address()] = (WeakPointer(button), spec)
        return button

    @staticmethod
    def layout_button_text(
        button: UObject,
        value_text: str,
        color: tuple[float, float, float] | None,
    ) -> UObject | None:
        """
        Puts the button's label on the left (wrapping if it's too long), with an optional value on
        the right, by moving the label into a horizontal box alongside a second text block.
        """
        name = button.ButtonTextBlock
        if name is None:
            return None
        name.SetAutoWrapText(True)
        try:
            name.SetJustification(enum("/Script/Slate.ETextJustify")(0))
        except Exception:  # noqa: BLE001
            pass
        if not value_text:
            return None

        parent = name.GetParent()
        if parent is None:
            return None
        old_slot = name.Slot
        old_padding = getattr(old_slot, "Padding", None)

        tree = button.WidgetTree
        row = unrealsdk.construct_object("/Script/UMG.HorizontalBox", tree)
        value = unrealsdk.construct_object(name.Class, tree, template_obj=name)

        parent.RemoveChild(name)
        row_slot = parent.AddChild(row)
        h_fill = enum("/Script/SlateCore.EHorizontalAlignment")(0)
        h_right = enum("/Script/SlateCore.EHorizontalAlignment")(3)
        v_center = enum("/Script/SlateCore.EVerticalAlignment")(2)
        with_suppress(lambda: row_slot.SetHorizontalAlignment(h_fill))
        with_suppress(lambda: row_slot.SetVerticalAlignment(v_center))
        if old_padding is not None:
            with_suppress(lambda: row_slot.SetPadding(old_padding))

        # Make the row (and anything between it and the button) take the full width, so the value
        # can sit on the right
        fill_size = make_struct(
            "/Script/UMG.SlateChildSize",
            SizeRule=enum("/Script/UMG.ESlateSizeRule")(1),
            Value=1.0,
        )
        widget: UObject | None = row
        for _ in range(6):
            if widget is None:
                break
            slot = widget.Slot
            if slot is not None:
                with_suppress(lambda slot=slot: slot.SetHorizontalAlignment(h_fill))
                with_suppress(lambda slot=slot: slot.SetSize(fill_size))
            parent_widget = widget.GetParent()
            if parent_widget is None:
                break
            widget = parent_widget

        name_slot = row.AddChildToHorizontalBox(name)
        name_slot.SetSize(make_struct("/Script/UMG.SlateChildSize", SizeRule=enum("/Script/UMG.ESlateSizeRule")(1), Value=1.0))
        name_slot.SetVerticalAlignment(v_center)

        value_slot = row.AddChildToHorizontalBox(value)
        value_slot.SetHorizontalAlignment(h_right)
        value_slot.SetVerticalAlignment(v_center)
        value_slot.SetPadding(make_struct("/Script/SlateCore.Margin", Left=24.0, Top=0.0, Right=12.0, Bottom=0.0))

        value.SetAutoWrapText(False)
        set_value_text(value, value_text, color)
        return value

    def on_button_clicked(self, button: UObject) -> bool:
        entry = self.buttons.get(button._get_address())
        if entry is None:
            return False
        _, spec = entry
        if spec.disabled:
            return True
        try:
            if spec.on_click is not None:
                spec.on_click()
            elif spec.on_commit is not None:
                spec.on_commit(0)
        except Exception:  # noqa: BLE001
            logging.error(f"[Mods] Error clicking '{spec.label}'")
            traceback.print_exc()
        return True

    def make_value(self, spec: RowSpec, value: Any = None) -> WrappedStruct:
        value = spec.value if value is None else value
        out = make_struct("IRRSettingValue")
        if spec.kind == "slider":
            out.Number = float(value)
        elif spec.kind == "keybind":
            out.Keys = [make_struct(KEY_STRUCT, KeyName=value)] if value else []
        else:
            idx = int(value)
            out.OptionIndex = idx
            out.OptionId = f"opt{idx}" if idx >= 0 else "None"
        return out

    def add_row(
        self,
        page: UObject,
        container: UObject,
        spec: RowSpec,
        idx: int,
        count: int,
        setting_type: Any,
    ) -> None:
        lib = widget_lib()
        bar = lib.Create(page, self.row_class, page.GetOwningPlayer())
        container.AddChild(bar)
        self.pad(bar, page.RowPadding)

        descriptor = make_struct(
            "IRRSettingDescriptor",
            OverrideTitle=spec.label,
            DescriptionRichText=spec.description,
            bVisible=True,
        )
        definition = make_struct(
            "IRRSettingDefinition",
            SettingId=spec.id,
            Type=setting_type,
            Label=spec.label,
            Descriptor=descriptor,
            MinValue=spec.min_value,
            MaxValue=spec.max_value,
            DefaultNumber=float(spec.value) if spec.kind == "slider" else 0.0,
            FractionalDigits=spec.digits,
            bSaved=False,
            bIncludeInReset=False,
        )
        if spec.kind in ("switcher", "selector"):
            definition.Options = [
                make_struct("IRRSettingOption", ID=f"opt{i}", Label=text, bEnabled=True)
                for i, text in enumerate(spec.options)
            ]
            if spec.options and not spec.is_button:
                definition.DefaultOptionId = f"opt{max(int(spec.value), 0)}"
        elif spec.kind == "keybind":
            definition.KeyBindings = [
                make_struct(
                    "IRRSettingKeyBinding",
                    Device=enum("EIRRKeyDevice")(0),
                    MappingName=spec.id,
                    InputMapIndex=0,
                    DefaultKey=make_struct(KEY_STRUCT, KeyName=spec.value or "None"),
                ),
            ]

        try:
            bar.Title = spec.label
            bar.DescriptionText = spec.description
        except (AttributeError, TypeError, ValueError):
            pass
        if spec.is_button:
            # Buttons show their text as the value, and are pressed by clicking the row
            spec.value = 0
        bar.ApplySettingDefinition(definition, idx, count)
        bar.DisplaySettingValue(self.make_value(spec))
        if spec.is_button or not spec.arrows:
            hidden = enum(SLATE_VISIBILITY).Hidden
            for name in ("SwitcherLeftButton", "SwitcherRightButton"):
                arrow = getattr(bar, name, None)
                if arrow is not None:
                    arrow.SetVisibility(hidden)
        try:
            bar.SettingDescriptor = descriptor
            bar.LabelText.SetText(spec.label)
        except (AttributeError, TypeError, ValueError):
            logging.dev_warning(traceback.format_exc())
        if spec.disabled:
            bar.ApplyEditState(
                make_struct("IRRSettingEditState", bDisabled=True, DisabledReason=spec.disabled_reason),
            )

        # No hover binding: the info panel on the right only changes when a row is clicked
        bar.OnSettingValueCommitted.add(page.HandleBarValueCommitted)
        spec.page = WeakPointer(page)
        self.bars[bar._get_address()] = (WeakPointer(bar), spec)

    def on_commit(self, bar: UObject, value: WrappedStruct) -> bool:
        """Handles a row being changed. Returns True if it was one of ours."""
        entry = self.bars.get(bar._get_address())
        if entry is None:
            return False
        _, spec = entry

        if spec.kind == "slider":
            new_value: Any = float(value.Number)
        elif spec.kind == "keybind":
            keys = list(value.Keys)
            name = str(keys[0].KeyName) if keys else "None"
            new_value = None if name in ("None", "") else name
        else:
            new_value = int(value.OptionIndex)
            if new_value < 0:
                opt = str(value.OptionId)
                if opt.startswith("opt") and opt[3:].isdigit():
                    new_value = int(opt[3:])
            if not 0 <= new_value < len(spec.options):
                # The row didn't say which option - nothing to change, just keep showing ours
                with_suppress(lambda: bar.DisplaySettingValue(self.make_value(spec)))
                return True

        logging.dev_warning(
            f"[Mods] Row '{spec.label}' changed: index={value.OptionIndex} id={value.OptionId} "
            f"number={value.Number} -> {new_value!r}",
        )
        if spec.on_commit is not None:
            try:
                spec.on_commit(new_value)
            except Exception:  # noqa: BLE001
                logging.error(f"[Mods] Error changing '{spec.label}'")
                traceback.print_exc()

        if spec.is_button:
            display = spec.value  # Deselect again
        else:
            spec.value = new_value
            display = new_value
        try:
            bar.DisplaySettingValue(self.make_value(spec, display))
        except Exception:  # noqa: BLE001
            logging.dev_warning(traceback.format_exc())
        return True

    def step_option(self, bar: UObject, delta: int) -> bool:
        """Moves a switcher/selector row to its previous/next option (from its arrows)."""
        entry = self.bars.get(bar._get_address())
        if entry is None:
            return False
        _, spec = entry
        if spec.disabled or spec.kind not in ("switcher", "selector") or not spec.options:
            return True
        new_index = (max(int(spec.value), 0) + delta) % len(spec.options)
        return self.on_commit(bar, make_struct("IRRSettingValue", OptionIndex=new_index))

    def on_click(self, bar: UObject) -> bool:
        entry = self.bars.get(bar._get_address())
        if entry is None:
            return False
        weak, spec = entry
        try:
            if spec.on_click is not None:
                spec.on_click()
            elif spec.is_button and spec.on_commit is not None:
                if not spec.disabled:
                    spec.on_commit(0)
            # Otherwise clicking a row does nothing - its arrows change it
        except Exception:  # noqa: BLE001
            logging.error(f"[Mods] Error clicking '{spec.label}'")
            traceback.print_exc()
        return True

    def show_details(
        self,
        page: UObject,
        title: str,
        description: str,
        sections: list[Section],
        header_button: RowSpec | None = None,
        animate: bool = True,
    ) -> UObject | None:
        """
        Shows a title, description and (optionally) rows in the panel on the right of a page, with
        an optional button in its top right corner. Returns the box holding the rows, if any.

        animate=False skips the panel's fade-in, for redrawing what's already shown.
        """
        info = page.WB_SettingInfo
        if info is None:
            logging.warning("[Mods] Page has no info panel")
            return
        register_info_hooks(info.Class)
        self.detail_infos.add(info._get_address())
        visible = enum(SLATE_VISIBILITY).SelfHitTestInvisible

        info.HeadlineText.SetText(title)
        info.DescriptionRichText.SetText(description)
        # The panel has a warning box (holding a placeholder graphics warning) - we never use it
        warning = getattr(info, "W_IRR_ErrorMessage", None)
        if warning is not None:
            warning.SetVisibility(enum(SLATE_VISIBILITY).Collapsed)
        for widget in (info, info.Content, info.ExtensionContainer):
            if widget is not None:
                widget.SetVisibility(visible)
                widget.SetRenderOpacity(1.0)
        if animate:
            try:
                info.PlayAnimation(info.ContentAnim, 0, 1, 0, 1, False)
            except Exception:  # noqa: BLE001
                logging.dev_warning(traceback.format_exc())

        try:
            self.set_header_button(page, info, header_button)
        except Exception:  # noqa: BLE001
            logging.dev_warning(traceback.format_exc())

        ext = info.ExtensionContainer
        if ext is None:
            return
        old = getattr(self, "detail_box", None)
        old_box = old() if old is not None else None
        if old_box is not None:
            self.build_rows(page, old_box, [])  # Forget its rows
        ext.ClearChildren()
        self.detail_box = None
        if not any(s.rows for s in sections):
            return None

        scroll = unrealsdk.construct_object("/Script/UMG.ScrollBox", page.WidgetTree)
        box = unrealsdk.construct_object("/Script/UMG.VerticalBox", page.WidgetTree)
        scroll.AddChild(box)
        slot = ext.AddChild(scroll)
        try:
            slot.SetHorizontalAlignment(enum("/Script/SlateCore.EHorizontalAlignment")(0))
            slot.SetVerticalAlignment(enum("/Script/SlateCore.EVerticalAlignment")(0))
        except Exception:  # noqa: BLE001
            logging.dev_warning(traceback.format_exc())
        self.detail_box = WeakPointer(box)
        self.build_rows(page, box, sections)
        return box

    # endregion
    # region Installed tab

    def installed_mods(self) -> list[Mod]:
        # The SDK itself and the libraries mods are built on aren't things to manage here
        return [
            m
            for m in get_ordered_mod_list()
            if m is not base_mod
            and m.mod_type is not ModType.Library
            and mod_id_of(m) not in self.uninstalled
        ]

    def rebuild_installed(self) -> None:
        rows: list[RowSpec] = []
        for i, mod in enumerate(self.installed_mods()):
            try:
                status = mod_sections(mod, i)[0].rows[0]
                status.label = mod.name
                status.arrows = False
                if not mod.enabling_locked:
                    status.value_colors = {0: RED, 1: GREEN}
                status.on_click = lambda mod=mod, i=i: self.show_mod(mod, i)
                if self.available_update(mod) is not None:
                    status.badge = 1
                inner = status.on_commit

                def toggled(v: Any, inner: Any = inner, mod: Mod = mod, i: int = i) -> None:
                    if inner is not None:
                        inner(v)
                    if getattr(self, "shown_mod", None) is mod:
                        self.show_mod(mod, i, toggled_now=True)

                status.on_commit = toggled
                rows.append(status)
            except Exception:  # noqa: BLE001
                logging.error(f"[Mods] Couldn't list {mod.name}")
                traceback.print_exc()
        self.populate(TAB_INSTALLED, [Section("", rows)])
        shown = getattr(self, "shown_mod", None)
        mods = self.installed_mods()
        if shown in mods:
            self.show_mod(shown, mods.index(shown))
        else:
            # The mod that was shown is gone (uninstalled / replaced) - clear the panel
            self.shown_mod = None
            page = self.get_page(TAB_INSTALLED)
            info = page.WB_SettingInfo if page is not None else None
            if info is not None and info._get_address() in self.detail_infos:
                self.show_details(page, "", "", [])
                info.SetVisibility(enum(SLATE_VISIBILITY).Collapsed)

    @staticmethod
    def available_update(mod: Mod) -> repos.RepoMod | None:
        """The repository copy of an installed mod, if it's newer than the installed one."""
        mod_id = mod_id_of(mod)
        if mod_id is None:
            return None
        for repo_mod in repos.cache.all_mods():
            if repo_mod.id == mod_id and repo_mod.has_update:
                return repo_mod
        return None

    def show_mod(self, mod: Mod, index: int, toggled_now: bool = False) -> None:
        """
        Shows a mod's details. toggled_now: redrawing it because its status was just changed - no
        panel fade (which flickers the whole panel), and newly shown options slide in instead.
        """
        page = self.get_page(TAB_INSTALLED)
        if page is None:
            return
        self.shown_mod = mod
        info = plain(mod.description)
        byline = f"Version {mod.version}\nBy {mod.author}"
        update = self.available_update(mod)
        if update is not None:
            byline += f"\n\nVersion {update.version} is available - update it from the Browse tab."
        description = f"{info}\n\n{byline}" if info else byline
        sections = mod_sections(mod, index)
        # The status row in the details mirrors the list, so changes there update the list too
        status = sections[0].rows.pop(0)
        inner = status.on_commit
        if inner is not None:

            def toggled(v: Any, inner: Any = inner) -> None:
                inner(v)
                self.update_mod_button(mod, index)
                # Show/hide the options - after this commit has finished with the row it came from
                run_on_game_thread(lambda: self.reshow_mod(mod, index))

            status.on_commit = toggled
        # A disabled mod's options are hidden; an enabled mod's sit below the status, under their
        # own header as a divider
        if mod.is_enabled:
            sections[0].title = "Options"
            shown = [Section("", [status]), *sections]
        else:
            shown = [Section("", [status])]
        box = self.show_details(
            page,
            mod.name,
            description,
            shown,
            self.uninstall_button(mod),
            animate=not toggled_now,
        )
        if toggled_now and mod.is_enabled and box is not None:
            # Everything below the status row slides in, one row after another
            reveal_rows([box.GetChildAt(i) for i in range(1, box.GetChildrenCount())])

    def reshow_mod(self, mod: Mod, index: int) -> None:
        if self.is_valid() and getattr(self, "shown_mod", None) is mod:
            self.show_mod(mod, index, toggled_now=True)

    def set_header_button(self, page: UObject, info: UObject, spec: RowSpec | None) -> None:
        """Puts a button in the top right corner of the info panel (or removes it)."""
        old = getattr(self, "header_button", None)
        old_box = old() if old is not None else None
        if old_box is not None:
            for addr, (weak, _) in list(self.buttons.items()):
                widget = weak()
                if widget is None or same(widget.GetParent(), old_box.GetChildAt(0)):
                    del self.buttons[addr]
            old_box.RemoveFromParent()
        self.header_button = None
        if spec is None:
            return

        overlay = info.Content
        if overlay is None:
            return
        # A main menu button, scaled down to a small corner button (a fixed height size box holding a
        # scale box), with its fixed widths cleared so it's only as wide as its text
        size_box = unrealsdk.construct_object("/Script/UMG.SizeBox", page.WidgetTree)
        scale_box = unrealsdk.construct_object("/Script/UMG.ScaleBox", page.WidgetTree)
        # A fixed scale (rather than scale-to-fit) makes the box exactly the scaled button's size,
        # so nothing gets clipped
        with_suppress(lambda: scale_box.SetStretch(enum("/Script/Slate.EStretch")(7)))  # UserSpecified
        with_suppress(lambda: scale_box.SetUserSpecifiedScale(HEADER_BUTTON_SCALE))
        size_box.AddChild(scale_box)
        overlay.AddChild(size_box)
        button = self.add_button(page, scale_box, spec)
        if button.ButtonTextBlock is not None:
            # Wrapping would make the auto-sized button collapse around its text
            button.ButtonTextBlock.SetAutoWrapText(False)
        fit_button_to_text(button)
        slot = size_box.Slot
        with_suppress(lambda: slot.SetHorizontalAlignment(enum("/Script/SlateCore.EHorizontalAlignment")(3)))
        with_suppress(lambda: slot.SetVerticalAlignment(enum("/Script/SlateCore.EVerticalAlignment")(1)))
        with_suppress(
            lambda: slot.SetPadding(
                make_struct("/Script/SlateCore.Margin", Left=0.0, Top=8.0, Right=8.0, Bottom=0.0),
            ),
        )
        self.header_button = WeakPointer(size_box)

    def uninstall_button(self, mod: Mod) -> RowSpec | None:
        """Creates the uninstall button for a mod's details, if it was installed as a mod file."""
        mod_id = mod_id_of(mod)
        if mod_id is None or not repos.is_installed(mod_id):
            return None
        return RowSpec(
            f"uninstall.{mod_id}",
            "Uninstall",
            is_button=True,
            on_click=lambda: self.uninstall_local(mod, mod_id),
        )

    def uninstall_local(self, mod: Mod, mod_id: str) -> None:
        try:
            repos.uninstall(mod_id)
        except Exception as ex:  # noqa: BLE001
            self.notify(f"Couldn't uninstall {mod.name}: {ex}", warning=True)
            return
        self.notify(f"Uninstalled {mod.name}.")
        self.shown_mod = None
        self.rebuild_installed()
        self.rebuild_browse()

    def update_mod_button(self, mod: Mod, index: int) -> None:
        """Updates a mod's enabled/disabled text in the list, without rebuilding anything."""
        row_id = f"mod{index}.status"
        for _, spec in self.buttons.values():
            if spec.id != row_id:
                continue
            spec.value = int(mod.is_enabled)
            widget = spec.value_widget() if spec.value_widget is not None else None
            if widget is not None and 0 <= spec.value < len(spec.options):
                set_value_text(widget, spec.options[spec.value], spec.value_colors.get(spec.value))

    def safe_rebuild_installed(self) -> None:
        if self.is_valid():
            self.rebuild_installed()

    # endregion
    # region Browse tab

    def notify(self, text: str, *, warning: bool = False) -> None:
        logging.info(f"[Mods] {text}")
        master = self.menu_master()
        if master is None:
            return
        try:
            kind = enum("EIRRNotificationType")
            getattr(master, "Create Notification")(
                text,
                kind(1 if warning else 0),
                5.0,
            )
        except Exception:  # noqa: BLE001
            logging.dev_warning(traceback.format_exc())

    # The Browse tab has two levels: the repositories, and one repository's (or all of their) mods.
    # browse_view is None for the repository list, ALL_REPOS, or a repository's spec.

    def open_browse_view(self, view: str | None) -> None:
        """Switches the Browse tab to a repository's mods (or back to the list)."""

        def switch() -> None:
            if not self.is_valid():
                return
            self.browse_view = view
            self.clear_browse_details()
            self.rebuild_browse(animate=True)

        # Not while the click that asked for it is still being handled by the row
        run_on_game_thread(switch)

    def clear_browse_details(self) -> None:
        page = self.get_page(TAB_BROWSE)
        info = page.WB_SettingInfo if page is not None else None
        if info is not None and info._get_address() in self.detail_infos:
            self.show_details(page, "", "", [])
            info.SetVisibility(enum(SLATE_VISIBILITY).Collapsed)

    def rebuild_browse(self, animate: bool = False) -> None:
        view = getattr(self, "browse_view", None)
        cache = repos.cache
        repo_list = cache.repos or [
            repos.Repo(spec=s, index_url="", is_default=d) for s, d in repos.all_repo_specs()
        ]
        if view is not None and view != ALL_REPOS and not any(r.spec == view for r in repo_list):
            # The repository was removed
            view = self.browse_view = None
        sections = self.browse_list(repo_list) if view is None else self.browse_mods(view, repo_list)
        self.populate(TAB_BROWSE, sections)
        if animate:
            page = self.get_page(TAB_BROWSE)
            container = page.SettingsContainer if page is not None else None
            if container is not None:
                reveal_rows([container.GetChildAt(i) for i in range(container.GetChildrenCount())])

    @staticmethod
    def mod_summary(mods: Sequence[repos.RepoMod]) -> tuple[str, int, str]:
        """The value text for a list of mods, how many have updates, and a longer description."""
        installed = sum(1 for m in mods if m.is_installed)
        updates = sum(1 for m in mods if m.is_installed and m.has_update)
        count = f"{len(mods)} Mod{'s' if len(mods) != 1 else ''}"
        detail = [f"{count}, {installed} installed."]
        if updates:
            detail.append(f"{updates} update{'s' if updates != 1 else ''} available.")
        return count, updates, " ".join(detail)

    def browse_list(self, repo_list: list[repos.Repo]) -> list[Section]:
        """The top level: every repository (and all of them together) as a button into its mods."""
        cache = repos.cache
        loading = cache.is_refreshing or cache.last_refresh == 0

        browse = Section("Browse")
        all_mods = cache.all_mods()
        value, updates, detail = self.mod_summary(all_mods)
        if loading and not all_mods:
            value, updates, detail = "Loading...", 0, "Checking repositories for mods..."
        browse.rows.append(
            RowSpec(
                "browse.all",
                "All Mods",
                description=f"Every mod from all of your repositories.\n\n{detail}",
                options=[value],
                value=0,
                arrows=False,
                badge=updates,
                on_click=lambda: self.open_browse_view(ALL_REPOS),
            ),
        )

        for i, repo in enumerate(repo_list):
            lines = [repo.spec]
            if repo.description:
                lines.append(plain(repo.description))
            color, updates = None, 0
            if repo.error:
                value, color = "Unavailable", RED
                lines.append(f"Couldn't load this repository: {repo.error}")
            elif not repo.loaded:
                value = "Loading..."
            else:
                value, updates, detail = self.mod_summary(repo.mods)
                lines.append(detail)
            if repo.is_default:
                lines.append("This is the default repository.")
            browse.rows.append(
                RowSpec(
                    f"browse.repo{i}",
                    repo.display_name,
                    description="\n\n".join(lines),
                    options=[value],
                    value=0,
                    arrows=False,
                    value_colors={0: color} if color else {},
                    badge=updates,
                    on_click=lambda spec=repo.spec: self.open_browse_view(spec),
                ),
            )

        manage = Section("Manage")
        status = "Checking repositories for mods..." if cache.is_refreshing else (
            f"Last checked {time.strftime('%H:%M', time.localtime(cache.last_wall_refresh))}."
            if getattr(cache, "last_wall_refresh", 0) else "Mods haven't been loaded yet."
        )
        manage.rows.append(self.refresh_button(status))
        manage.rows.append(self.update_all_button(repos.cache.all_mods()))
        manage.rows.append(
            RowSpec(
                "browse.add",
                "Add Repository From Clipboard",
                description=(
                    "Adds another mod repository, so its mods show up here.\n\n"
                    "Copy the repository's address first (for example "
                    "https://github.com/owner/repo, or just owner/repo), then press this.\n\n"
                    "You can also use the console: irrsdk_repo add owner/repo"
                ),
                options=["Paste"],
                value=-1,
                is_button=True,
                on_commit=lambda _v: self.add_repo_from_clipboard(),
            ),
        )
        return [browse, manage]

    def update_all_button(self, mods: Sequence[repos.RepoMod]) -> RowSpec:
        outdated = [m for m in mods if m.is_installed and m.has_update and m.id not in self.busy]
        if outdated:
            names = "\n".join(f"{m.name}: {m.installed_version} -> {m.version}" for m in outdated)
            description = f"Updates every mod with a newer version available.\n\n{names}"
        else:
            description = "Updates every mod with a newer version available.\n\nEverything is up to date."
        return RowSpec(
            "browse.update_all",
            "Update All",
            description=description,
            options=["Update All"],
            value=-1,
            is_button=True,
            disabled=not outdated,
            disabled_reason="Everything is up to date.",
            on_commit=lambda _v: self.update_all(mods),
        )

    def update_all(self, mods: Sequence[repos.RepoMod]) -> None:
        outdated = [m for m in mods if m.is_installed and m.has_update and m.id not in self.busy]
        if not outdated:
            self.notify("Everything is up to date.")
            return
        for mod in outdated:
            self.start_install(mod)

    def refresh_button(self, status: str) -> RowSpec:
        return RowSpec(
            "browse.refresh",
            "Refresh",
            description=f"Downloads the latest mod lists from every repository.\n\n{status}",
            options=["Refresh"],
            value=-1,
            is_button=True,
            disabled=repos.cache.is_refreshing,
            disabled_reason="Already refreshing.",
            on_commit=lambda _v: self.refresh_repos(),
        )

    def browse_mods(self, view: str, repo_list: list[repos.Repo]) -> list[Section]:
        """One repository's mods, or (ALL_REPOS) every repository's."""
        back = Section(
            "",
            [
                RowSpec(
                    "browse.back",
                    "Back To Repositories",
                    description="Back to the list of repositories.",
                    options=["Back"],
                    value=-1,
                    is_button=True,
                    on_commit=lambda _v: self.open_browse_view(None),
                ),
            ],
        )

        if view == ALL_REPOS:
            repo = None
            title = "All Mods"
            mods = sorted(repos.cache.all_mods(), key=lambda m: m.name.lower())
            show_source = len(repo_list) > 1
        else:
            repo = next(r for r in repo_list if r.spec == view)
            title = repo.display_name
            mods = sorted(repo.mods, key=lambda m: m.name.lower())
            show_source = False

        listing = Section(title)
        listing.rows.extend(self.repo_mod_row(mod, show_source=show_source) for mod in mods)
        if not listing.rows:
            if repo is not None and repo.error:
                label, why = "Couldn't Load This Repository", repo.error
            elif repos.cache.is_refreshing or (repo is not None and not repo.loaded):
                label, why = "Loading...", "Checking for mods..."
            else:
                label, why = "No Mods", "There aren't any mods here yet."
            listing.rows.append(
                RowSpec("browse.empty", label, description=why, options=[""], arrows=False, disabled=True),
            )

        manage = Section("Repository" if repo is not None else "Manage")
        manage.rows.append(self.refresh_button("Checking for mods..." if repos.cache.is_refreshing else ""))
        manage.rows.append(self.update_all_button(mods))
        if repo is not None and not repo.is_default:
            manage.rows.append(
                RowSpec(
                    f"browse.repo.remove.{repo.spec}",
                    "Remove Repository",
                    description=f"Removes {repo.spec} from your repositories. Mods you've installed from it stay installed.",
                    options=["Remove"],
                    value=-1,
                    is_button=True,
                    on_commit=lambda _v, spec=repo.spec: self.remove_repo(spec),
                ),
            )
        return [back, listing, manage]

    def repo_mod_row(self, mod: repos.RepoMod, show_source: bool = False) -> RowSpec:
        installed = mod.installed_version
        lines = [plain(mod.description)] if mod.description else []
        lines.append(f"Version {mod.version} by {mod.author}")
        if show_source:
            lines.append(f"From {mod.repo.display_name}")
        if installed is not None:
            lines.append(f"Installed: {installed}")

        if mod.id in self.busy:
            state = "Working..."
        elif installed is None:
            state = "Not Installed"
        elif mod.has_update:
            state = "Update Available"
        else:
            state = "Installed"
        state_color = {"Installed": GREEN, "Update Available": AMBER}.get(state)

        def click() -> None:
            page = self.get_page(TAB_BROWSE)
            if page is None:
                return
            self.show_details(
                page,
                mod.name,
                "\n\n".join(lines),
                [Section("", self.repo_mod_actions(mod))],
            )

        return RowSpec(
            f"browse.mod.{mod.repo.spec}.{mod.id}",
            mod.name,
            description="\n\n".join(lines),
            options=[state],
            value=0,
            arrows=False,
            value_colors={0: state_color} if state_color else {},
            on_click=click,
        )

    def repo_mod_actions(self, mod: repos.RepoMod) -> list[RowSpec]:
        """The buttons shown in a repo mod's details panel."""
        base = f"browse.action.{mod.repo.spec}.{mod.id}"
        installed = mod.installed_version
        if mod.id in self.busy:
            return [RowSpec(f"{base}.busy", "Working...", options=["Please wait"], arrows=False)]
        rows: list[RowSpec] = []
        if installed is None:
            rows.append(
                RowSpec(
                    f"{base}.install",
                    "Install",
                    options=["Install"],
                    is_button=True,
                    on_commit=lambda _v: self.start_install(mod),
                ),
            )
        else:
            if mod.has_update:
                rows.append(
                    RowSpec(
                        f"{base}.update",
                        "Update",
                        options=[f"Update to {mod.version}"],
                        is_button=True,
                        on_commit=lambda _v: self.start_install(mod),
                    ),
                )
            rows.append(
                RowSpec(
                    f"{base}.uninstall",
                    "Uninstall",
                    options=["Uninstall"],
                    is_button=True,
                    on_commit=lambda _v: self.uninstall(mod),
                ),
            )
        return rows

    def refresh_repos(self) -> None:
        repos.cache.refresh()
        self.rebuild_browse()

    def on_repos_refreshed(self) -> None:
        """Called on the refresh thread."""
        # Both tabs show which mods have updates
        run_on_game_thread(self.safe_rebuild_browse)
        run_on_game_thread(self.safe_rebuild_installed)

    def safe_rebuild_browse(self) -> None:
        if self.is_valid():
            self.rebuild_browse()

    def add_repo_from_clipboard(self) -> None:
        try:
            text = read_clipboard().strip()
        except Exception:  # noqa: BLE001
            text = ""
        if not text:
            self.notify("Copy a repository address first, then press Paste.", warning=True)
            return
        try:
            spec = repos.add_user_repo(text)
        except ValueError as ex:
            self.notify(str(ex), warning=True)
            return
        self.notify(f"Added repository {spec}.")
        self.refresh_repos()

    def remove_repo(self, spec: str) -> None:
        try:
            repos.remove_user_repo(spec)
        except ValueError as ex:
            self.notify(str(ex), warning=True)
            return
        self.notify(f"Removed repository {spec}.")
        self.refresh_repos()

    def start_install(self, mod: repos.RepoMod) -> None:
        if mod.id in self.busy:
            return
        self.busy.add(mod.id)
        self.notify(f"Downloading {mod.name}...")
        self.rebuild_browse()

        def worker() -> None:
            # Only the download happens here - swapping the mod in has to be on the game thread
            try:
                downloaded = repos.download(mod)
                error = None
            except Exception as ex:  # noqa: BLE001
                downloaded = None
                error = str(getattr(ex, "reason", ex))
                logging.dev_warning(traceback.format_exc())
            run_on_game_thread(lambda: self.finish_install(mod, downloaded, error))

        threading.Thread(target=worker, name="irrsdk_install", daemon=True).start()

    def finish_install(
        self,
        mod: repos.RepoMod,
        downloaded: Path | None,
        error: str | None,
    ) -> None:
        self.busy.discard(mod.id)
        if downloaded is None:
            self.notify(f"Couldn't install {mod.name}: {error}", warning=True)
        else:
            try:
                result = repos.apply_install(mod, downloaded)
                self.notify(result.message, warning=not result.loaded)
            except Exception as ex:  # noqa: BLE001
                traceback.print_exc()
                self.notify(f"Couldn't install {mod.name}: {ex}", warning=True)
        # Anything shown for the old copy is stale now
        self.shown_mod = None
        if self.is_valid():
            self.rebuild_all()

    def uninstall(self, mod: repos.RepoMod) -> None:
        try:
            repos.uninstall(mod.id)
        except Exception as ex:  # noqa: BLE001
            self.notify(f"Couldn't uninstall {mod.name}: {ex}", warning=True)
            return
        self.notify(f"Uninstalled {mod.name}.")
        self.shown_mod = None
        self.rebuild_all()

    # endregion


# endregion
# region Entry point / hooks

screen: ModsScreen | None = None


# region Corner badge

# The badge is a yellow triangle filling the button's cut top-right corner (and a little more, so
# a number fits), with the number on it
BADGE_SIZE = 34.0
BADGE_FONT_SIZE = 13
BADGE_TEXT = (0.06, 0.05, 0.03)
_badge_texture: list[WeakPointer] = []


def badge_png(size: int = 64, samples: int = 4) -> bytes:
    """A white right triangle in the top-right corner of a transparent square, antialiased."""
    import struct  # noqa: PLC0415
    import zlib  # noqa: PLC0415

    rows = []
    for y in range(size):
        row = bytearray([0])  # filter: none
        for x in range(size):
            inside = sum(
                1
                for sy in range(samples)
                for sx in range(samples)
                if (x + (sx + 0.5) / samples) >= (y + (sy + 0.5) / samples)
            )
            row += bytes([255, 255, 255, round(255 * inside / samples**2)])
        rows.append(bytes(row))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"".join(rows)))
        + chunk(b"IEND", b"")
    )


def badge_texture(world_context: UObject) -> UObject | None:
    texture = _badge_texture[0]() if _badge_texture else None
    if texture is not None:
        return texture
    import tempfile  # noqa: PLC0415

    path = Path(tempfile.gettempdir()) / "IRRSDK" / "mod_menu_badge.png"
    data = badge_png()
    if not path.exists() or path.read_bytes() != data:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    lib = unrealsdk.find_class("KismetRenderingLibrary").ClassDefaultObject
    texture = lib.ImportFileAsTexture2D(world_context, str(path))
    if texture is None:
        return None
    _badge_texture[:] = [WeakPointer(texture)]
    return texture


def button_overlay(button: UObject) -> UObject | None:
    """The overlay filling a main menu button's border (the button's widgets aren't all exposed as
    properties, so it's found by walking up from the label)."""
    widget = getattr(button, "ButtonTextBlock", None)
    for _ in range(8):
        if widget is None:
            return None
        parent = widget.GetParent()
        if parent is not None and parent.Class.Name == "Border" and widget.Class.Name == "Overlay":
            return widget
        widget = parent
    return None


def add_corner_badge(page: UObject, button: UObject, count: int) -> None:
    """Fills a main menu button's cut corner with a yellow badge showing a number."""
    overlay = button_overlay(button)
    texture = badge_texture(page)
    if overlay is None or texture is None:
        logging.dev_warning(f"[Mods] Couldn't add a badge (overlay {overlay is not None}, texture {texture is not None})")
        return
    tree = button.WidgetTree
    h_right = enum("/Script/SlateCore.EHorizontalAlignment")(3)
    v_top = enum("/Script/SlateCore.EVerticalAlignment")(1)

    badge = unrealsdk.construct_object("/Script/UMG.Overlay", tree)
    size = unrealsdk.construct_object("/Script/UMG.SizeBox", tree)
    size.SetWidthOverride(BADGE_SIZE)
    size.SetHeightOverride(BADGE_SIZE)
    image = unrealsdk.construct_object("/Script/UMG.Image", tree)
    image.SetBrushFromTexture(texture, False)
    image.SetColorAndOpacity(make_struct("/Script/CoreUObject.LinearColor", R=AMBER[0], G=AMBER[1], B=AMBER[2], A=1.0))
    size.AddChild(image)
    badge.AddChild(size)

    template = getattr(button, "ButtonTextBlock", None)
    if template is not None:
        number = unrealsdk.construct_object(template.Class, tree, template_obj=template)
        # The copy keeps the template's slot - drop it before adding it anywhere
        number.Slot = None
    else:
        number = unrealsdk.construct_object("/Script/UMG.TextBlock", tree)
    with_suppress(lambda: number.SetAutoWrapText(False))
    try:
        font = number.Font
        font.Size = BADGE_FONT_SIZE
        number.SetFont(font)
    except Exception:  # noqa: BLE001
        pass
    set_value_text(number, str(count) if count < 100 else "99+", BADGE_TEXT)
    number_slot = badge.AddChildToOverlay(number)
    number_slot.SetHorizontalAlignment(h_right)
    number_slot.SetVerticalAlignment(v_top)
    number_slot.SetPadding(make_struct("/Script/SlateCore.Margin", Left=0.0, Top=0.0, Right=4.0, Bottom=0.0))

    slot = overlay.AddChildToOverlay(badge)
    slot.SetHorizontalAlignment(h_right)
    slot.SetVerticalAlignment(v_top)
    badge.SetVisibility(enum(SLATE_VISIBILITY).HitTestInvisible)


# endregion

REVEAL_TIME = 0.16
REVEAL_STAGGER = 0.04
REVEAL_OFFSET = -12.0


def reveal_rows(widgets: list[UObject]) -> None:
    """Fades and slides rows down into place, each starting a moment after the one above."""
    rows = [WeakPointer(w) for w in widgets if w is not None]
    if not rows:
        return
    start = time.monotonic()

    def apply(weak: WeakPointer, t: float) -> None:
        widget = weak()
        if widget is None:
            return
        t = max(0.0, min(1.0, t))
        eased = 1 - (1 - t) ** 3
        widget.SetRenderOpacity(eased)
        widget.SetRenderTranslation(make_struct("/Script/CoreUObject.Vector2D", X=0.0, Y=REVEAL_OFFSET * (1 - eased)))

    def step() -> None:
        elapsed = time.monotonic() - start
        done = True
        for i, weak in enumerate(rows):
            t = (elapsed - i * REVEAL_STAGGER) / REVEAL_TIME
            done = done and t >= 1
            try:
                apply(weak, t)
            except Exception:  # noqa: BLE001
                pass
        if not done:
            run_on_game_thread(step)

    for weak in rows:
        try:
            apply(weak, 0.0)
        except Exception:  # noqa: BLE001
            pass
    run_on_game_thread(step)


def find_menu_master(main_menu: UObject) -> UObject | None:
    cls = unrealsdk.find_class(MENU_MASTER)
    addr = main_menu._get_address()
    for master in unrealsdk.find_all(cls, exact=False):
        if master.Name.startswith("Default__"):
            continue
        if any(w is not None and w._get_address() == addr for w in master.WidgetPool):
            return master
    return None


def open_mods_screen(main_menu: UObject) -> None:
    """Opens the mods screen from the main menu. Raises on failure."""
    global screen
    master = find_menu_master(main_menu)
    if master is None:
        raise RuntimeError("couldn't find the menu the main menu lives in")
    if screen is None or not screen.is_valid() or not same(screen.menu_master(), master):
        screen = ModsScreen(master, main_menu)
        repos.cache.add_listener(lambda: screen.on_repos_refreshed() if screen else None)
    screen.show(main_menu)


def _commit_hook(build: Callable[[WrappedStruct], WrappedStruct]) -> Callable[..., Any]:
    """Creates a hook for one of the row's native commit functions."""

    def hook(obj: UObject, args: WrappedStruct, _ret: Any, _func: BoundFunction) -> type[Block] | None:
        if screen is None or obj._get_address() not in screen.bars:
            return None
        try:
            screen.on_commit(obj, build(args))
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        return Block

    return hook


def _value(**fields: Any) -> WrappedStruct:
    value = make_struct("IRRSettingValue")
    value.OptionIndex = -1
    for key, val in fields.items():
        setattr(value, key, val)
    return value


COMMIT_HOOKS: dict[str, Callable[[WrappedStruct], WrappedStruct]] = {
    "CommitOptionId": lambda args: _value(OptionId=args.OptionId),
    "CommitOptionIndex": lambda args: _value(OptionIndex=args.OptionIndex),
    "CommitNumber": lambda args: _value(Number=args.Number),
    "CommitKey": lambda args: _value(Keys=[args.Key]),
    "CommitSettingValue": lambda args: args.Value,
}


def on_value_committed(
    _obj: UObject,
    args: WrappedStruct,
    _ret: Any,
    _func: BoundFunction,
) -> type[Block] | None:
    logging.dev_warning("[Mods] HandleBarValueCommitted called")
    if screen is None or args.BarWidget is None:
        return None
    try:
        if screen.on_commit(args.BarWidget, args.Value):
            return Block
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return Block if args.BarWidget._get_address() in screen.bars else None
    return None


def on_tab_changed(obj: UObject, _args: WrappedStruct, _ret: Any, _func: BoundFunction) -> None:
    if screen is not None and screen.is_ours(obj):
        screen.restyle()


def on_apply_visibility(
    obj: UObject,
    _args: WrappedStruct,
    _ret: Any,
    _func: BoundFunction,
) -> tuple[type[Block], Any] | None:
    if screen is not None and screen.is_ours(obj):
        return Block, enum(SLATE_VISIBILITY).Collapsed
    return None


def on_bar_clicked(obj: UObject, _args: WrappedStruct, _ret: Any, _func: BoundFunction) -> None:
    if screen is not None:
        screen.on_click(obj)


def on_menu_button_clicked(
    obj: UObject,
    _args: WrappedStruct,
    _ret: Any,
    _func: BoundFunction,
) -> type[Block] | None:
    if screen is not None and screen.on_button_clicked(obj):
        return Block
    return None


def _arrow_hook(delta: int) -> Callable[..., Any]:
    def hook(obj: UObject, _args: WrappedStruct, _ret: Any, _func: BoundFunction) -> type[Block] | None:
        if screen is None or obj._get_address() not in screen.bars:
            return None
        try:
            screen.step_option(obj, delta)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        return Block

    return hook


ARROW_FUNCS: dict[str, int] = {
    "BndEvt__WB_SingleSettingBar_SwitcherLeftButton_K2Node_ComponentBoundEvent_3_OnButtonClicked__DelegateSignature": -1,
    "BndEvt__WB_SingleSettingBar_SwitcherRightButton_K2Node_ComponentBoundEvent_8_OnButtonClicked__DelegateSignature": 1,
    "Selector_To_Left": -1,
    "Selector_To_Right": 1,
}


def on_info_hide(obj: UObject, _args: WrappedStruct, _ret: Any, _func: BoundFunction) -> type[Block] | None:
    # The game hides/refills the info panel when clicking around or hovering its own rows - while
    # it's showing a mod's details, it's ours
    if screen is not None and obj._get_address() in screen.detail_infos:
        return Block
    return None


_info_hooks_registered = False


def register_info_hooks(info_class: UObject) -> None:
    global _info_hooks_registered
    if _info_hooks_registered:
        return
    _info_hooks_registered = True
    path = info_class._path_name()
    for func in ("Hide_Info_Box", "Update_Content"):
        add_hook(f"{path}:{func}", Type.PRE, HOOK_ID, on_info_hide)


def register_bar_hooks(row_class: UObject) -> None:
    """Hooks the setting row class (whose path we only learn at runtime)."""
    path = row_class._path_name()
    # Our rows' arrows are handled entirely by us
    for func, delta in ARROW_FUNCS.items():
        add_hook(f"{path}:{func}", Type.PRE, HOOK_ID, _arrow_hook(delta))
    add_hook(f"{path}:OnMouseButtonDown", Type.POST, HOOK_ID, on_bar_clicked)
    add_hook(f"{path}:SimulateClick", Type.POST, HOOK_ID, on_bar_clicked)


BASE_BUTTON = "/Game/Blueprints/UICore/Widgets/Base/W_IRR_BaseButton.W_IRR_BaseButton_C"
add_hook(f"{SETTING_PAGE}:HandleBarValueCommitted", Type.PRE, HOOK_ID, on_value_committed)
# The rows call these natively when their arrows/slider/keybind are used
for _name, _build in COMMIT_HOOKS.items():
    add_hook(f"{IRR_UI}IRRBaseSettingBarWidget:{_name}", Type.PRE, HOOK_ID, _commit_hook(_build))
add_hook(f"{BASE_BUTTON}:K2_OnClicked", Type.PRE, HOOK_ID, on_menu_button_clicked)
add_hook(f"{WB_SETTINGS}:Call_On_TabChanged", Type.POST, HOOK_ID, on_tab_changed)
add_hook(
    f"{WB_SETTINGS}:BndEvt__WB_Settings_TabMenu_K2Node_ComponentBoundEvent_5_OnTabSelected__DelegateSignature",
    Type.POST,
    HOOK_ID,
    on_tab_changed,
)
add_hook(f"{WB_SETTINGS}:Get_Apply_Visibility", Type.PRE, HOOK_ID, on_apply_visibility)

repos.register_commands()

# endregion
