<div align="center">

# IRRSDK

**A Python modding SDK for Incursion Red River**

Write mods in Python, manage them from an in-game mods menu, and install new ones with a single
click.

[![Latest release](https://img.shields.io/github/v/release/nameonascreen/IRRSDK?label=release&color=c0392b)](https://github.com/nameonascreen/IRRSDK/releases/latest)
![Unreal Engine 5.6](https://img.shields.io/badge/Unreal%20Engine-5.6-313131)
![Python 3.14](https://img.shields.io/badge/Python-3.14-3776ab)
![License: LGPL-3.0](https://img.shields.io/badge/license-LGPL--3.0-2e7d32)

[Install](#-install) · [Using the mods menu](#-the-mods-menu) · [Writing mods](#-writing-mods) ·
[Building](#-building-from-source) · [Mod repo](https://github.com/nameonascreen/Default-IRRSDK-Repo)

</div>

---

IRRSDK ports the Borderlands Python SDK ([unrealsdk](https://github.com/bl-sdk/unrealsdk),
[pyunrealsdk](https://github.com/bl-sdk/pyunrealsdk) and the
[oak-mod-manager](https://github.com/bl-sdk/oak-mod-manager)'s `mods_base`) to Incursion Red River.
If you've written BL3 or BL4 SDK mods, you already know how to write IRRSDK mods.

## ✨ Features

- **In-game mods menu.** A **MODS** button sits on the main menu, below **SETTINGS**. It opens a
  screen styled like the game's own Settings screen, with two tabs:
  - **Installed** lists every mod with its status. Click a mod to see its description, author and
    options in the side panel.
  - **Browse** lists mods from online mod repos. Install, update or uninstall any of them with one
    click.
- **No restarts.** Installing, updating and uninstalling all happen while the game runs.
- **Mod repos.** Any public git repo can host mods. The
  [default repo](https://github.com/nameonascreen/Default-IRRSDK-Repo) is always included, and you
  can add as many others as you like.
- **The full bl-sdk mod API.** This includes options (sliders, spinners, booleans, keybinds),
  `@hook` for any game function, `@keybind`, console commands, and settings that are saved
  automatically.
- **Updates itself.** On startup IRRSDK checks for a newer release, and installs it in the
  background. Restart the game to finish.
- **Python console.** Run Python straight from the in-game console (`~`).
- **Survives game patches.** Every engine address is found by byte signature at startup, with no
  hardcoded offsets, so most game updates don't break it.

## 📦 Install

1. Download `IRRSDK-<version>.zip` from the
   [latest release](https://github.com/nameonascreen/IRRSDK/releases/latest).
2. Open the game folder. In Steam, right-click the game, then choose **Manage → Browse local
   files**, which opens `steamapps\common\PROJECT QUARANTINE\`.
3. Extract the zip there and let it merge folders. You should end up with:
   ```
   PROJECT QUARANTINE\
   ├── Test_C\Binaries\Win64\
   │   ├── dsound.dll        ← loads the SDK when the game starts
   │   └── Plugins\          ← unrealsdk, pyunrealsdk and Python 3.14
   └── sdk_mods\             ← the mod manager, and where your mods live
   ```
4. Launch the game. You'll see a **MODS** button on the main menu.

> [!IMPORTANT]
> If you use **UE4SS**, remove its `dwmapi.dll` from `Test_C\Binaries\Win64\`. UE4SS hooks the
> same engine functions, and the SDK won't load while it's there.

**To uninstall,** delete `dsound.dll`, the `Plugins` folder and `sdk_mods`.

### Updating

From 1.0.2 on, IRRSDK updates itself. Each time the game starts, it checks the
[latest release](https://github.com/nameonascreen/IRRSDK/releases/latest). If there's a newer one,
it downloads it, checks it against the release's SHA-256 file, and installs it. The main menu shows
the progress under the version in the top right. Once it says **installed - restart the game**,
restart and you're on the new version.

- The SDK's DLLs are in use while the game runs, so they're renamed to `*.irrsdk.old` and the new
  ones written next to them. The old copies are deleted on the next start.
- Your mods and their settings (`sdk_mods\settings\`) are never touched.
- To check again without restarting, run `irrsdk_update` in the console.
- To turn it off, set `auto_update = false` under `[mod_manager]` in
  `Test_C\Binaries\Win64\Plugins\unrealsdk.toml`. An update will reset this file to the
  release's copy.

Versions before 1.0.2 can't update themselves, so install 1.0.2 by hand once.

## 🎮 The mods menu

| | |
|---|---|
| **Enable or disable a mod** | **Installed** tab → click the mod → change **Mod Status**. The change takes effect immediately. |
| **Change a mod's options** | Click the mod. Its options appear in the panel on the right and are saved as you change them. |
| **Install a mod** | **Browse** tab → click the mod → **Install**. New mods start out disabled. Enable them on the Installed tab. |
| **Update a mod** | Mods with a newer version show **Update Available** in amber. Click the mod → **Update**. |
| **Uninstall a mod** | Click the mod → **Uninstall**. It's in the top right of the panel on the Installed tab, and in the list on the Browse tab. This also deletes the mod's saved settings. |
| **Refresh the mod list** | **Browse** tab → **Refresh**. |
| **Add a mod repo** | Copy the repo's address, then **Browse** tab → **Add Repository From Clipboard**. |
| **Remove a mod repo** | **Browse** tab → click the repo → **Remove Repository**. |

Downloads are verified against the SHA-256 hash in the repo before anything is installed. Files
replaced by an update or uninstall are moved to `sdk_mods\.backup\` rather than deleted.

### Repo addresses

Any of these work, both in the menu and in the console:

```
owner/repo                                   GitHub, main branch
owner/repo@branch                            GitHub, a specific branch
https://github.com/owner/repo                (optionally /tree/<branch>)
https://example.com/path/irrsdk_repo.json    any direct link to a repo index
```

### Console commands

Press `~` to open the console.

| Command | What it does |
|---|---|
| `py <code>` | Runs a line of Python. |
| `pyexec <file>` | Runs a Python file (the path is relative to `sdk_mods`). |
| `mods` | Opens the text-based console mod menu. |
| `irrsdk_repo add <repo>` | Adds a mod repo. |
| `irrsdk_repo remove <repo>` | Removes a mod repo. |
| `irrsdk_repo list` | Lists the repos you've added. |
| `irrsdk_update` | Checks for a newer IRRSDK and installs it. |

## 🛠 Writing mods

A mod is a Python package (a folder, or a `.sdkmod` zip) in `sdk_mods\`. Here's a complete one:

```python
# sdk_mods/hello_world/__init__.py
from typing import Any

from mods_base import BoolOption, build_mod, hook, keybind
from unrealsdk import logging
from unrealsdk.hooks import Type
from unrealsdk.unreal import BoundFunction, UObject, WrappedStruct

MAIN_MENU = "/Game/Blueprints/UICore/Widgets/Menu/WB_MainMenu.WB_MainMenu_C"

greet = BoolOption("Greet on Main Menu", True, description="Say hello when the main menu opens.")


@hook(f"{MAIN_MENU}:Construct", Type.POST)
def on_main_menu(_obj: UObject, _args: WrappedStruct, _ret: Any, _func: BoundFunction) -> None:
    if greet.value:
        logging.info("Hello from Incursion Red River!")


@keybind("Say Hello", "F7")
def say_hello() -> None:
    logging.info("Hello!")


build_mod()
```

```toml
# sdk_mods/hello_world/pyproject.toml
[project]
name = "hello_world"
version = "1.0"
description = "Says hello."
authors = [{ name = "You" }]

[tool.sdkmod]
name = "Hello World"
supported_games = ["IRR"]
```

Restart the game, open **MODS**, and enable **Hello World**.

Everything in the [bl-sdk developer docs](https://bl-sdk.github.io/developing/) applies. The
mods in the [default repo](https://github.com/nameonascreen/Default-IRRSDK-Repo/tree/main/mods)
are real working examples. A few things are specific to IRR:

- **Use full object paths for game classes**, such as
  `/Game/Blueprints/UICore/Widgets/Menu/WB_MainMenu.WB_MainMenu_C`. Blueprint classes load after
  startup, so short names often don't resolve.
- **The game ID** is `Game.IRR`, and its tree is `Game.Incursion`. Use `"IRR"` in
  `supported_games`.
- **Keybinds** see keyboard and mouse input while the game window has focus. They can't stop the
  game from also receiving the key. Gamepads aren't supported yet.
- **Running code on the game thread:** `from keybinds.keybinds import run_on_game_thread`, then
  `run_on_game_thread(callback)` queues a callback for the next game tick. This is useful from
  background threads, and for per-frame loops that re-queue themselves.

### Sharing your mod

Put it in a mod repo and anyone can install it from the **Browse** tab. The
[Default IRRSDK Repo](https://github.com/nameonascreen/Default-IRRSDK-Repo#making-your-own-repo)
explains the format and includes a build script. Fork it and you have a working repo.

## 🩺 Troubleshooting

| Problem | What to check |
|---|---|
| There's no **MODS** button | Make sure `dsound.dll` is next to `Test_C-Win64-Shipping.exe`, and remove UE4SS's `dwmapi.dll`. |
| The SDK doesn't load after a game update | Open `Test_C\Binaries\Win64\Plugins\unrealsdk.log` and look for the signature that failed. See [When the game updates](#when-the-game-updates). |
| A mod isn't working | Check `unrealsdk.log`. Python errors and tracebacks from mods are logged there. |
| The Browse tab is empty | Click **Refresh**. Repos are fetched from GitHub, so you need an internet connection. |

## 🏗 Building from source

The release is cross-compiled from Linux using clang and
[xwin](https://github.com/Jake-Shadle/xwin). MSVC on Windows works too.

```sh
xwin --accept-license splat --output ~/xwin
cmake -S . -B build -G Ninja -DCMAKE_TOOLCHAIN_FILE=tools/xwin-x64.cmake \
      -DCMAKE_BUILD_TYPE=Release -DGIT_FAIL_IF_NONZERO_EXIT=FALSE
ninja -C build
cmake --install build --prefix install
```

To lay out a game folder from the build:

| From | To |
|---|---|
| `install/.exe_folder/dsound.dll` | `Test_C\Binaries\Win64\` |
| `install/` (everything else), `config/unrealsdk.toml`, Python 3.14 embeddable | `Test_C\Binaries\Win64\Plugins\` |
| `src/` (without `keybinds.cpp`) | `sdk_mods\` |
| `build/keybinds.pyd` | `sdk_mods\keybinds\` |

### Repository layout

```
libs/pyunrealsdk/                          pyunrealsdk (Python bindings)
  libs/unrealsdk/                          unrealsdk (the C++ core)
    src/unrealsdk/game/irr/                the Incursion Red River game hook, with all its signatures
libs/pluginloader/                         the dsound.dll proxy loader
src/                                       becomes sdk_mods/
  __main__.py                              startup script (loads mods)
  mods_base/                               the mod API
  keybinds/                                native keybinds and the game-thread queue
  irr_mod_menu/                            the MODS screen, the mod repo client and the updater
  console_mod_menu/                        the `mods` console command
config/unrealsdk.toml                      SDK config, which goes in Plugins/
tools/                                     scripts for finding and regenerating signatures
```

### When the game updates

Every address comes from a byte signature, so most patches change nothing. If the SDK stops
loading, `unrealsdk.log` names the signature that failed. Find the new address (UE4SS's log lists
most of them), then regenerate the signature with `tools/siggen.py`.

| What | Where to find it |
|---|---|
| GUObjectArray, GMalloc, FName::FName, StaticConstructObject_Internal, GNatives, ProcessEvent | UE4SS / patternsleuth log |
| FNamePool | the `lea` in `FName::ToString` |
| UObject::CallFunction | the tail call in `execFinalFunction` (`GNatives[0x1C]`) |
| LoadPackage | the `"Empty name passed to LoadPackage."` log string |
| UConsole::ConsoleCommand / OutputText (vf 88 / 90) | the `">>> %s <<<"` string |
| UGameViewportClient::Tick | UE4SS log |

The `UClass::ClassDefaultObject` and `UClass::Interfaces` offsets are checked at startup, and
corrected if needed. The log shows the result.

## 📜 Credits & licenses

IRRSDK stands on the work of the [bl-sdk](https://github.com/bl-sdk) team. unrealsdk, pyunrealsdk,
mods_base, console_mod_menu and the keybinds module are LGPL-3.0, and the plugin loader
(`dsound.dll`) is GPL-3.0. The IRR additions are LGPL-3.0 too.

[`NOTICE.md`](NOTICE.md) lists every component and what was changed. The full license texts are in
[`LICENSES/`](LICENSES).

<div align="center">
<sub>Not affiliated with or endorsed by the developers of Incursion Red River.</sub>
</div>
