"""
Native mods menu for Incursion Red River.

Adds a "MODS" button to the game's main menu, directly below "SETTINGS", built out of the game's own
menu button widgets. Clicking it swaps the main menu's button list for a mod list, in the same
style - from there you can open a mod to enable/disable it, and change its options and keybinds.
"""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING

import unrealsdk
from mods_base.mod_list import base_mod
from unrealsdk import logging
from unrealsdk.hooks import Block, Type, add_hook
from unrealsdk.unreal import UObject, WeakPointer

from . import updater
from .screens import ScreenStack

if TYPE_CHECKING:
    from unrealsdk.unreal import BoundFunction, WrappedStruct

__all__: tuple[str, ...] = (
    "__author__",
    "__version__",
    "__version_info__",
)

__version_info__: tuple[int, int] = (2, 0)
__version__: str = f"{__version_info__[0]}.{__version_info__[1]}"
__author__: str = "IRRSDK"

MAIN_MENU = "/Game/Blueprints/UICore/Widgets/Menu/WB_MainMenu.WB_MainMenu_C"
BASE_BUTTON = "/Game/Blueprints/UICore/Widgets/Base/W_IRR_BaseButton.W_IRR_BaseButton_C"

WIDGET_BLUEPRINT_LIBRARY = "/Script/UMG.WidgetBlueprintLibrary"
TEXT_BLOCK = "/Script/UMG.TextBlock"
SLATE_VISIBILITY = "/Script/UMG.ESlateVisibility"

HOOK_ID = "irr_mod_menu"

# How many rows of buttons we show on a single page before paginating
ROWS_PER_PAGE: int = 8


class MainMenuInjection:
    """Holds all our state for a single main menu widget instance."""

    menu: WeakPointer
    mods_button: WeakPointer
    # Buttons we created -> callback
    callbacks: dict[int, tuple[WeakPointer, object]]
    # The original children of the button list, with their visibilities, while we're showing ours
    hidden_children: list[tuple[WeakPointer, object]] | None
    # All widgets we've added to the list for the current screen
    our_rows: list[WeakPointer]
    stack: ScreenStack

    def __init__(self, menu: UObject) -> None:
        self.menu = WeakPointer(menu)
        self.callbacks = {}
        self.hidden_children = None
        self.our_rows = []
        self.stack = ScreenStack(self)

        settings = menu.Settings
        box = menu.VerticalBox_75

        mods_button = self.create_button("MODS", lambda: self.open_mods_list(), template=settings)
        self.mods_button = WeakPointer(mods_button)

        # Insert directly after settings. UMG panels can only append at runtime, so pull out
        # everything after settings, then put it back after our button, copying the slot layout.
        children = [box.GetChildAt(i) for i in range(box.GetChildrenCount())]
        try:
            settings_addr = settings._get_address()
            settings_idx = next(
                i for i, c in enumerate(children) if c._get_address() == settings_addr
            )
        except StopIteration:
            settings_idx = len(children) - 1

        after = children[settings_idx + 1 :]
        saved_layouts = [self.get_slot_layout(child) for child in after]
        template_layout = self.get_slot_layout(settings)

        for child in after:
            box.RemoveChild(child)

        self.apply_slot_layout(box.AddChildToVerticalBox(mods_button), template_layout)
        for child, layout in zip(after, saved_layouts, strict=True):
            self.apply_slot_layout(box.AddChildToVerticalBox(child), layout)

        try:
            self.add_version_label(menu)
        except Exception:  # noqa: BLE001
            logging.dev_warning("[irr_mod_menu] Couldn't add the version label")
            import traceback  # noqa: PLC0415

            traceback.print_exc()

    @staticmethod
    def add_version_label(menu: UObject) -> None:
        """Shows the IRRSDK and game versions in the top right of the main menu."""
        content = menu.Content
        template = menu.Settings.ButtonTextBlock
        label = unrealsdk.construct_object(template.Class, menu.WidgetTree, "IRRSDK_VersionLabel", 0, template)
        label.SetText(version_label_text())
        version_labels.append(WeakPointer(label))
        label.SetAutoWrapText(False)
        try:
            label.SetJustification(unrealsdk.find_enum("/Script/Slate.ETextJustify")(2))
        except Exception:  # noqa: BLE001
            pass
        try:
            font = copy.copy(label.Font)
            font.Size = max(10, int(font.Size * 0.6))
            label.SetFont(font)
        except Exception:  # noqa: BLE001
            pass
        try:
            label.SetRenderOpacity(0.7)
        except Exception:  # noqa: BLE001
            pass

        slot = content.AddChildToOverlay(label)
        slot.SetHorizontalAlignment(unrealsdk.find_enum("/Script/SlateCore.EHorizontalAlignment")(3))
        slot.SetVerticalAlignment(unrealsdk.find_enum("/Script/SlateCore.EVerticalAlignment")(1))
        slot.SetPadding(unrealsdk.make_struct("/Script/SlateCore.Margin", Left=0.0, Top=24.0, Right=32.0, Bottom=0.0))

    # region Widget helpers

    @staticmethod
    def get_slot_layout(widget: UObject) -> dict[str, object]:
        slot = widget.Slot
        if slot is None:
            return {}
        layout: dict[str, object] = {}
        for prop in ("Padding", "Size", "HorizontalAlignment", "VerticalAlignment"):
            try:
                # Copy structs - the slot is destroyed when its widget is removed from the panel
                value = getattr(slot, prop)
                layout[prop] = copy.copy(value) if hasattr(value, "_type") else value
            except AttributeError:
                pass
        return layout

    @staticmethod
    def apply_slot_layout(slot: UObject | None, layout: dict[str, object]) -> None:
        if slot is None:
            return
        setters = {
            "Padding": "SetPadding",
            "Size": "SetSize",
            "HorizontalAlignment": "SetHorizontalAlignment",
            "VerticalAlignment": "SetVerticalAlignment",
        }
        for prop, value in layout.items():
            try:
                getattr(slot, setters[prop])(value)
            except (AttributeError, KeyError, TypeError, ValueError) as ex:
                logging.dev_warning(f"[irr_mod_menu] Couldn't copy slot {prop}: {ex}")

    def create_button(
        self,
        text: str,
        callback: object,
        *,
        template: UObject | None = None,
        tooltip: str = "",
    ) -> UObject:
        """
        Creates a new main menu style button.

        Args:
            text: The button's text.
            callback: A no-arg callable to run when the button is clicked.
            template: The existing button to copy the look of. Defaults to the menu's settings.
            tooltip: The tooltip to show on hover, if any.
        Returns:
            The new button widget.
        """
        menu = self.menu()
        if menu is None:
            raise RuntimeError("Main menu no longer exists")
        if template is None:
            template = menu.Settings

        lib = unrealsdk.find_class(WIDGET_BLUEPRINT_LIBRARY).ClassDefaultObject
        button = lib.Create(menu, template.Class, menu.GetOwningPlayer())

        # Copy everything that makes it look like the other menu buttons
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
            except (AttributeError, TypeError, ValueError) as ex:
                logging.dev_warning(f"[irr_mod_menu] Couldn't copy button {prop}: {ex}")

        button.Text = text
        if tooltip:
            button.ToolTipContent = tooltip
        try:
            button.PreConstruct(False)
        except (AttributeError, TypeError) as ex:
            logging.dev_warning(f"[irr_mod_menu] PreConstruct failed: {ex}")
        button.SetText(text)

        self.callbacks[button._get_address()] = (WeakPointer(button), callback)
        return button

    def create_label(self, text: str) -> UObject:
        """
        Creates a text label, styled after the menu buttons' text.

        Args:
            text: The text to show.
        Returns:
            The new text widget.
        """
        menu = self.menu()
        if menu is None:
            raise RuntimeError("Main menu no longer exists")

        label = unrealsdk.construct_object(TEXT_BLOCK, menu.WidgetTree)
        template_text = menu.Settings.ButtonTextBlock
        if template_text is not None:
            for prop in ("Font", "ColorAndOpacity", "ShadowOffset", "ShadowColorAndOpacity"):
                try:
                    setattr(label, prop, getattr(template_text, prop))
                except (AttributeError, TypeError, ValueError):
                    pass
        label.SetAutoWrapText(True)
        label.SetText(text)
        return label

    # endregion
    # region Screen management

    def clear_rows(self) -> None:
        """Removes all of our rows from the button list."""
        menu = self.menu()
        if menu is None:
            return
        box = menu.VerticalBox_75
        for weak in self.our_rows:
            widget = weak()
            if widget is None:
                continue
            box.RemoveChild(widget)
            self.callbacks.pop(widget._get_address(), None)
        self.our_rows = []

    def show_rows(self, rows: list[UObject]) -> None:
        """
        Replaces whatever we're currently showing in the button list with the given rows.

        Args:
            rows: The widgets to show, top to bottom.
        """
        menu = self.menu()
        if menu is None:
            return
        box = menu.VerticalBox_75

        if self.hidden_children is None:
            # First time showing our own screen - hide the game's buttons
            collapsed = unrealsdk.find_enum(SLATE_VISIBILITY).Collapsed
            self.hidden_children = []
            for i in range(box.GetChildrenCount()):
                child = box.GetChildAt(i)
                self.hidden_children.append((WeakPointer(child), child.GetVisibility()))
                child.SetVisibility(collapsed)

        self.clear_rows()

        layout = self.get_slot_layout(menu.Settings)
        for row in rows:
            self.apply_slot_layout(box.AddChildToVerticalBox(row), layout)
            self.our_rows.append(WeakPointer(row))

    def restore_main_menu(self) -> None:
        """Removes our rows, and restores the game's own buttons."""
        self.clear_rows()
        if self.hidden_children is not None:
            for weak, visibility in self.hidden_children:
                child = weak()
                if child is not None:
                    child.SetVisibility(visibility)
        self.hidden_children = None

    def open_mods_list(self) -> None:
        menu = self.menu()
        if menu is None:
            return
        try:
            from .settings_screen import open_mods_screen  # noqa: PLC0415

            open_mods_screen(menu)
            return
        except Exception:  # noqa: BLE001
            logging.error("[irr_mod_menu] Failed to open the mods screen, using the simple list")
            import traceback  # noqa: PLC0415

            traceback.print_exc()

        from .screens import ModListScreen  # noqa: PLC0415

        self.stack.push(ModListScreen(self))

    # endregion


version_labels: list[WeakPointer] = []


def version_label_text() -> str:
    text = f"IRRSDK {sdk_version()}\nGame {game_version()}"
    note = updater.status_text()
    if note:
        text += f"\n{note}"
    return text


def refresh_version_labels() -> None:
    """Called (from the update thread) when the update status changes."""

    def update() -> None:
        alive = []
        for weak in version_labels:
            label = weak()
            if label is None:
                continue
            try:
                label.SetText(version_label_text())
                alive.append(weak)
            except Exception:  # noqa: BLE001
                pass
        version_labels[:] = alive

    from .settings_screen import run_on_game_thread  # noqa: PLC0415

    run_on_game_thread(update)


updater.state.listeners.append(refresh_version_labels)


def sdk_version() -> str:
    version = str(base_mod.version)
    return version if version.startswith("v") or not version[:1].isdigit() else f"v{version}"


def game_version() -> str:
    """The game's version, as set in its project settings (falling back to the engine build)."""
    try:
        settings = unrealsdk.find_object(
            "GeneralProjectSettings",
            "/Script/EngineSettings.Default__GeneralProjectSettings",
        )
        version = str(settings.ProjectVersion)
        if version and version != "1.0.0.0":
            return f"v{version}"
    except Exception:  # noqa: BLE001
        pass
    try:
        lib = unrealsdk.find_class("KismetSystemLibrary").ClassDefaultObject
        return str(lib.GetBuildVersion())
    except Exception:  # noqa: BLE001
        return "Unknown"


# Main menu address -> injection
injections: dict[int, MainMenuInjection] = {}


def inject(menu: UObject) -> None:
    addr = menu._get_address()
    existing = injections.get(addr)
    if existing is not None and existing.menu() is not None and existing.mods_button() is not None:
        return

    # Drop anything stale
    for key in [k for k, v in injections.items() if v.menu() is None]:
        del injections[key]

    try:
        injections[addr] = MainMenuInjection(menu)
        logging.info("[irr_mod_menu] Added mods button to main menu")
    except Exception:  # noqa: BLE001
        logging.error("[irr_mod_menu] Failed to add mods button to the main menu")
        import traceback  # noqa: PLC0415

        traceback.print_exc()


def on_menu_construct(
    obj: UObject,
    _args: WrappedStruct,
    _ret: object,
    _func: BoundFunction,
) -> None:
    inject(obj)


def on_button_clicked(
    obj: UObject,
    _args: WrappedStruct,
    _ret: object,
    _func: BoundFunction,
) -> type[Block] | None:
    addr = obj._get_address()
    for injection in list(injections.values()):
        entry = injection.callbacks.get(addr)
        if entry is None:
            continue
        weak, callback = entry
        if weak() is None:
            continue
        try:
            callback()  # type: ignore
        except Exception:  # noqa: BLE001
            import traceback  # noqa: PLC0415

            traceback.print_exc()
        return Block
    return None


def on_back_key(
    obj: UObject,
    _args: WrappedStruct,
    _ret: object,
    _func: BoundFunction,
) -> type[Block] | None:
    injection = injections.get(obj._get_address())
    if injection is None or injection.hidden_children is None:
        return None
    injection.stack.pop_from_back_key()
    return Block


add_hook(f"{MAIN_MENU}:Construct", Type.POST, HOOK_ID, on_menu_construct)
add_hook(f"{MAIN_MENU}:On_Back_Key", Type.PRE, HOOK_ID, on_back_key)
add_hook(f"{BASE_BUTTON}:K2_OnClicked", Type.PRE, HOOK_ID, on_button_clicked)

# The main menu has usually already been constructed by the time we get loaded
try:
    _menu_cls = unrealsdk.find_class(MAIN_MENU)
except ValueError:
    _menu_cls = None
if _menu_cls is not None:
    for _menu in unrealsdk.find_all(_menu_cls, exact=False):
        if not _menu.Name.startswith("Default__"):
            inject(_menu)

from . import settings_screen  # noqa: E402, F401  (registers hooks + console command)

base_mod.components.append(base_mod.ComponentInfo("IRR Mod Menu", __version__))

