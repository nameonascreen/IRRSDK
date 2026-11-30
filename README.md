# IRRSDK - Python modding SDK for Incursion Red River

A port of the Borderlands Python SDK (unrealsdk + pyunrealsdk + the oak-mod-manager's `mods_base`)
to Incursion Red River (Unreal Engine 5.6). Mods are Python packages in `sdk_mods/`. Installed mods
are managed from a **MODS** button on the game's main menu, right below SETTINGS.

## Install

1. Delete UE4SS's `dwmapi.dll` from `Test_C\Binaries\Win64\` if you have UE4SS installed. It patches
   the same engine functions and stops the SDK from loading.
2. Copy the contents of the build into the game folder
   (`steamapps\common\PROJECT QUARANTINE\`), so you end up with:
   ```
   PROJECT QUARANTINE\
     Test_C\Binaries\Win64\dsound.dll          <- plugin loader
     Test_C\Binaries\Win64\Plugins\            <- unrealsdk, pyunrealsdk, Python 3.14
     sdk_mods\                                 <- mod manager + your mods
   ```
3. Launch the game. There's a **MODS** button on the main menu. Press `~` to open the console.

Logs: `Test_C\Binaries\Win64\Plugins\unrealsdk.log`.

## Getting mods

The **Browse** tab in the mods menu lists mods from git-based mod repos and installs them with one
click. The [default repo](https://github.com/nameonascreen/Default-IRRSDK-Repo) is always
included, and you can add your own (see that repo's README for the format).

## Writing mods

Drop a folder (or `.sdkmod` zip) into `sdk_mods/`. See `sdk_mods/example_mod/` - mods are written
exactly like BL3/BL4 SDK mods (`mods_base.build_mod`, options, `@keybind`, `@hook`), so the
[oak-mod-manager docs](https://bl-sdk.github.io/developing/) apply. Things that differ:

- Use full object paths for game classes, e.g.
  `"/Game/Blueprints/UICore/Widgets/Menu/WB_MainMenu.WB_MainMenu_C:Construct"` - Blueprint classes
  load after startup, so short names may not resolve.
- `Game.get_current()` is `Game.IRR` (tree `Game.Incursion`).
- Keybinds see keyboard and mouse input while the game window is focused, but they can't stop the
  game from also receiving the key. Gamepad isn't supported yet.
- In-game console commands: `py <code>`, `pyexec <file>` (relative to `sdk_mods`), `mods` (console
  mod menu).

## Layout

```
libs/pyunrealsdk/                       pyunrealsdk, with unrealsdk in libs/unrealsdk
  libs/unrealsdk/src/unrealsdk/game/irr/  the Incursion Red River game hook (signatures live here)
libs/pluginloader/                      dsound.dll proxy loader
src/                                    -> becomes sdk_mods/
  __main__.py                           init script (mod loading)
  mods_base/                            mod API (from bl-sdk, with IRR support added)
  keybinds/                             native keybinds (UGameViewportClient::Tick based)
  irr_mod_menu/                         the MODS screen on the main menu
  console_mod_menu/                     `mods` console command
  example_mod/
config/unrealsdk.toml                   goes in Plugins/
tools/                                  scripts used to find/regenerate signatures
```

## Building

Cross-compiled from Linux with clang + [xwin](https://github.com/Jake-Shadle/xwin) (MSVC also
works):

```sh
xwin --accept-license splat --output ~/xwin
cmake -S . -B build -G Ninja -DCMAKE_TOOLCHAIN_FILE=tools/xwin-x64.cmake \
      -DCMAKE_BUILD_TYPE=Release -DGIT_FAIL_IF_NONZERO_EXIT=FALSE
ninja -C build
cmake --install build --prefix install
```

Then lay out `install/` as above: `.exe_folder/dsound.dll` goes next to the exe, the rest goes
into `Plugins/`, and copy `build/keybinds.pyd` into `sdk_mods/keybinds/`.

## When the game updates

All addresses come from byte signatures (no hardcoded offsets), so most patches won't break
anything. If the SDK stops loading, check `unrealsdk.log` for the signature that failed. Find the
new address (UE4SS's log lists most of them), then regenerate with `tools/siggen.py`.

| What | Found via |
|---|---|
| GUObjectArray, GMalloc, FName::FName, StaticConstructObject_Internal, GNatives, ProcessEvent | UE4SS / patternsleuth log |
| FNamePool | `lea` in `FName::ToString` |
| UObject::CallFunction | tail call in `execFinalFunction` (GNatives[0x1C]) |
| LoadPackage | "Empty name passed to LoadPackage." log record |
| UConsole::ConsoleCommand / OutputText (vf 88 / 90) | ">>> %s <<<" string |
| UGameViewportClient::Tick | UE4SS log |

`UClass::ClassDefaultObject` and `UClass::Interfaces` offsets are verified (and corrected if
needed) at startup - see the log.

## Licenses

unrealsdk, pyunrealsdk, mods_base, console_mod_menu and the keybinds module are LGPL-3.0, and the
plugin loader (`dsound.dll`) is GPL-3.0 - all from bl-sdk. The IRR additions are LGPL-3.0. See
`NOTICE.md` for what was changed, and `LICENSES/` for the full texts.
