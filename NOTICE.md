# Notices

IRRSDK is built on the bl-sdk projects (https://github.com/bl-sdk), modified to support Incursion
Red River. The source for everything in this build is in this repository (https://github.com/nameonascreen/IRRSDK).

| Component | Upstream | License | Modified? |
|---|---|---|---|
| unrealsdk | bl-sdk/unrealsdk | LGPL-3.0 | Yes: added `game/irr/` (IRR game hook), registered it in `game/selector.cpp`, added `IRRHook` as a friend in `structs/fname.h` and `structs/ftext.h`; `cast.h` also accepts `MulticastInlineDelegateProperty`; array property assignment destroys dropped entries and zeroes new ones; empty TMap/TSet properties are skipped instead of failing when structs are copied or destroyed |
| pyunrealsdk | bl-sdk/pyunrealsdk | LGPL-3.0 | Yes: fixed array delete/insert/extend/repeat releasing or overwriting entries twice |
| pluginloader (dsound.dll) | bl-sdk/pluginloader | GPL-3.0 | No |
| mods_base | bl-sdk/mods_base | LGPL-3.0 | Yes: Incursion Red River game/tree, engine and player controller lookup, configurable mod DB / update URLs |
| console_mod_menu | bl-sdk/console_mod_menu | LGPL-3.0 | No |
| keybinds | bl-sdk/oak-mod-manager | LGPL-3.0 | Yes: Python wrapper unchanged; native module rewritten to poll input from UGameViewportClient::Tick, plus `run_on_game_thread` |
| `__main__.py` | bl-sdk/oak-mod-manager | LGPL-3.0 | Yes: header, removed hotfix-file warning, added a log line |
| irr_mod_menu | new | LGPL-3.0 | n/a (the MODS screen and mod repo client) |
| pybind11 | pybind/pybind11 | BSD-3-Clause | No |
| MinHook | TsudaKageyu/minhook | BSD-2-Clause | No |
| toml++ | marzer/tomlplusplus | MIT | No |
| Python 3.14 | python.org | PSF License | No |

Full license texts are in `LICENSES/`.
