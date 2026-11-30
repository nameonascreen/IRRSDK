"""
A small example mod for the Incursion Red River SDK.

Shows the basics: options, a keybind, and a hook on a game function.
"""

from typing import Any

from mods_base import BoolOption, SliderOption, SpinnerOption, build_mod, get_pc, hook, keybind
from unrealsdk import logging
from unrealsdk.hooks import Type
from unrealsdk.unreal import BoundFunction, UObject, WrappedStruct

__version__: str = "1.0"
__version_info__: tuple[int, ...] = (1, 0)
__author__: str = "IRRSDK"

greet_on_menu = BoolOption(
    "Greet On Main Menu",
    True,
    description="Prints a message to the console whenever the main menu opens.",
)
greeting = SpinnerOption(
    "Greeting",
    "Hello",
    ["Hello", "Howdy", "Welcome back"],
    wrap_enabled=True,
    description="What to say.",
)
example_slider = SliderOption(
    "Example Slider",
    50,
    0,
    100,
    description="Doesn't do anything - just shows what a slider looks like.",
)


@keybind("Say Hello", "F6", description="Prints a greeting and some info to the console.")
def say_hello() -> None:
    pc = get_pc(possibly_loading=True)
    logging.info(f"{greeting.value} from the Example Mod! Player controller: {pc}")
    logging.info(f"The slider is set to {example_slider.value}")


@hook("/Game/Blueprints/UICore/Widgets/Menu/WB_MainMenu.WB_MainMenu_C:Construct", Type.POST)
def on_main_menu(
    obj: UObject,
    _args: WrappedStruct,
    _ret: Any,
    _func: BoundFunction,
) -> None:
    if greet_on_menu.value:
        logging.info(f"{greeting.value}! The main menu just opened: {obj}")


build_mod(name="Example Mod", description=__doc__)
