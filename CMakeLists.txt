cmake_minimum_required(VERSION 3.25)

project(irr_mod_manager)

# Incursion Red River is stock UE 5.6, which matches the OAK2 flavour layouts
set(UNREALSDK_FLAVOUR OAK2)

set(EXPLICIT_PYTHON_ARCH amd64)
set(EXPLICIT_PYTHON_VERSION 3.14.3)

add_subdirectory(libs/pyunrealsdk)
add_subdirectory(libs/pluginloader EXCLUDE_FROM_ALL)
set_target_properties(pluginloader_dsound PROPERTIES EXCLUDE_FROM_ALL 0)

pyunrealsdk_add_module(keybinds src/keybinds/keybinds.cpp)

install(
    TARGETS
        pluginloader_dsound
    RUNTIME DESTINATION
        .exe_folder
)

install(
    TARGETS
        keybinds
    DESTINATION ${CMAKE_INSTALL_PREFIX}/sdk_mods/keybinds/
)
