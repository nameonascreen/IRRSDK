// IRRSDK keybinds - native keybind handling for Incursion Red River.
//
// Based on the oak-mod-manager keybinds module (LGPL-3.0), with the Gearbox-specific input hooks
// replaced. Every frame `UGameViewportClient::Tick` runs, we sample the keyboard/mouse state (only
// while the game window is focused), and turn state changes into pressed/released events, which
// are dispatched by Unreal key name.

#include "pyunrealsdk/pch.h"
#include "pyunrealsdk/hooks.h"
#include "pyunrealsdk/logging.h"
#include "pyunrealsdk/static_py_object.h"
#include "pyunrealsdk/type_casters.h"
#include "pyunrealsdk/unreal_bindings/uenum.h"
#include "unrealsdk/memory.h"
#include "unrealsdk/unreal/cast.h"
#include "unrealsdk/unreal/classes/uenum.h"
#include "unrealsdk/unreal/classes/uobject.h"
#include "unrealsdk/unreal/classes/uobject_funcs.h"
#include "unrealsdk/unreal/properties/copyable_property.h"
#include "unrealsdk/unreal/properties/zarrayproperty.h"
#include "unrealsdk/unreal/properties/zboolproperty.h"
#include "unrealsdk/unreal/properties/zobjectproperty.h"
#include "unrealsdk/unreal/structs/fname.h"
#include "unrealsdk/unreal/wrappers/wrapped_array.h"
#include "unrealsdk/unrealsdk.h"

#include <atomic>
#include <mutex>
#include <ranges>

using namespace unrealsdk::memory;
using namespace unrealsdk::unreal;

namespace {

using EInputEvent = uint32_t;
constexpr EInputEvent IE_PRESSED = 0;
constexpr EInputEvent IE_RELEASED = 1;

namespace processing {

pyunrealsdk::StaticPyObject input_event_enum = pyunrealsdk::unreal::enum_as_py_enum(
    validate_type<UEnum>(unrealsdk::find_object(L"Enum", L"/Script/Engine.EInputEvent")));

struct PY_OBJECT_VISIBILITY KeybindData {
    pyunrealsdk::StaticPyObject callback;
    std::optional<EInputEvent> event;
    bool gameplay_bind{};
};

const FName ANY_KEY{};

std::unordered_multimap<FName, std::shared_ptr<KeybindData>> all_keybinds{};

/**
 * @brief Handles a key event.
 *
 * @param key_name The key's name.
 * @param input_event What type of event it was.
 * @param menu_checker A function which checks if this input was done in a menu.
 */
void handle_key_event(FName key_name,
                      EInputEvent input_event,
                      const std::function<bool(void)>& menu_checker) {
    const auto any_key_match = all_keybinds.equal_range(ANY_KEY);
    const auto specific_key_match = all_keybinds.equal_range(key_name);

    std::vector<std::pair<FName, std::shared_ptr<KeybindData>>> matching{};
    for (const auto& range : {any_key_match, specific_key_match}) {
        for (auto it = range.first; it != range.second; it++) {
            if (it->second->event.has_value() && it->second->event != input_event) {
                continue;
            }
            matching.emplace_back(*it);
        }
    }
    if (matching.empty()) {
        return;
    }

    const bool has_gameplay_bind =
        std::ranges::any_of(matching, [](const auto& val) { return val.second->gameplay_bind; });
    const bool in_menu = has_gameplay_bind && menu_checker();

    const py::gil_scoped_acquire gil{};
    py::object event_as_enum{};

    for (const auto& [key, data] : matching) {
        if (data->gameplay_bind && in_menu) {
            continue;
        }
        try {
            py::list args;
            if (key == ANY_KEY) {
                args.append(key_name);
            }
            if (!data->event.has_value()) {
                if (!event_as_enum) {
                    event_as_enum = input_event_enum(input_event);
                }
                args.append(event_as_enum);
            }
            data->callback(*args);
        } catch (const std::exception& ex) {
            pyunrealsdk::logging::log_python_exception(ex);
        }
    }
}

}  // namespace processing

namespace input {

struct KeyMapping {
    int vk;
    const wchar_t* name;
};

// Windows virtual keys -> Unreal EKeys names
const std::array KEY_MAPPINGS = std::to_array<KeyMapping>({
    {VK_LBUTTON, L"LeftMouseButton"},
    {VK_RBUTTON, L"RightMouseButton"},
    {VK_MBUTTON, L"MiddleMouseButton"},
    {VK_XBUTTON1, L"ThumbMouseButton"},
    {VK_XBUTTON2, L"ThumbMouseButton2"},
    {VK_BACK, L"BackSpace"},
    {VK_TAB, L"Tab"},
    {VK_RETURN, L"Enter"},
    {VK_PAUSE, L"Pause"},
    {VK_CAPITAL, L"CapsLock"},
    {VK_ESCAPE, L"Escape"},
    {VK_SPACE, L"SpaceBar"},
    {VK_PRIOR, L"PageUp"},
    {VK_NEXT, L"PageDown"},
    {VK_END, L"End"},
    {VK_HOME, L"Home"},
    {VK_LEFT, L"Left"},
    {VK_UP, L"Up"},
    {VK_RIGHT, L"Right"},
    {VK_DOWN, L"Down"},
    {VK_INSERT, L"Insert"},
    {VK_DELETE, L"Delete"},
    {'0', L"Zero"},
    {'1', L"One"},
    {'2', L"Two"},
    {'3', L"Three"},
    {'4', L"Four"},
    {'5', L"Five"},
    {'6', L"Six"},
    {'7', L"Seven"},
    {'8', L"Eight"},
    {'9', L"Nine"},
    {'A', L"A"},
    {'B', L"B"},
    {'C', L"C"},
    {'D', L"D"},
    {'E', L"E"},
    {'F', L"F"},
    {'G', L"G"},
    {'H', L"H"},
    {'I', L"I"},
    {'J', L"J"},
    {'K', L"K"},
    {'L', L"L"},
    {'M', L"M"},
    {'N', L"N"},
    {'O', L"O"},
    {'P', L"P"},
    {'Q', L"Q"},
    {'R', L"R"},
    {'S', L"S"},
    {'T', L"T"},
    {'U', L"U"},
    {'V', L"V"},
    {'W', L"W"},
    {'X', L"X"},
    {'Y', L"Y"},
    {'Z', L"Z"},
    {VK_NUMPAD0, L"NumPadZero"},
    {VK_NUMPAD1, L"NumPadOne"},
    {VK_NUMPAD2, L"NumPadTwo"},
    {VK_NUMPAD3, L"NumPadThree"},
    {VK_NUMPAD4, L"NumPadFour"},
    {VK_NUMPAD5, L"NumPadFive"},
    {VK_NUMPAD6, L"NumPadSix"},
    {VK_NUMPAD7, L"NumPadSeven"},
    {VK_NUMPAD8, L"NumPadEight"},
    {VK_NUMPAD9, L"NumPadNine"},
    {VK_MULTIPLY, L"Multiply"},
    {VK_ADD, L"Add"},
    {VK_SUBTRACT, L"Subtract"},
    {VK_DECIMAL, L"Decimal"},
    {VK_DIVIDE, L"Divide"},
    {VK_F1, L"F1"},
    {VK_F2, L"F2"},
    {VK_F3, L"F3"},
    {VK_F4, L"F4"},
    {VK_F5, L"F5"},
    {VK_F6, L"F6"},
    {VK_F7, L"F7"},
    {VK_F8, L"F8"},
    {VK_F9, L"F9"},
    {VK_F10, L"F10"},
    {VK_F11, L"F11"},
    {VK_F12, L"F12"},
    {VK_NUMLOCK, L"NumLock"},
    {VK_SCROLL, L"ScrollLock"},
    {VK_LSHIFT, L"LeftShift"},
    {VK_RSHIFT, L"RightShift"},
    {VK_LCONTROL, L"LeftControl"},
    {VK_RCONTROL, L"RightControl"},
    {VK_LMENU, L"LeftAlt"},
    {VK_RMENU, L"RightAlt"},
    {VK_OEM_1, L"Semicolon"},
    {VK_OEM_PLUS, L"Equals"},
    {VK_OEM_COMMA, L"Comma"},
    {VK_OEM_MINUS, L"Hyphen"},
    {VK_OEM_PERIOD, L"Period"},
    {VK_OEM_2, L"Slash"},
    {VK_OEM_3, L"Tilde"},
    {VK_OEM_4, L"LeftBracket"},
    {VK_OEM_5, L"Backslash"},
    {VK_OEM_6, L"RightBracket"},
    {VK_OEM_7, L"Apostrophe"},
});

std::array<bool, KEY_MAPPINGS.size()> previous_state{};
std::vector<FName> key_fnames{};

bool game_has_focus(void) {
    auto window = GetForegroundWindow();
    if (window == nullptr) {
        return false;
    }
    DWORD pid = 0;
    GetWindowThreadProcessId(window, &pid);
    return pid == GetCurrentProcessId();
}

/**
 * @brief Checks if the player is currently in a menu, using the cursor visibility.
 *
 * @param viewport The game viewport client.
 * @return True if in a menu (or if we couldn't tell).
 */
bool is_in_menu(UObject* viewport) {
    try {
        static const FName game_instance_name{L"GameInstance"};
        static const FName local_players_name{L"LocalPlayers"};
        static const FName player_controller_name{L"PlayerController"};
        static const FName show_mouse_name{L"bShowMouseCursor"};

        auto game_instance = viewport->get<ZObjectProperty>(game_instance_name);
        if (game_instance == nullptr) {
            return true;
        }
        auto local_players = game_instance->get<ZArrayProperty>(local_players_name);
        if (local_players.size() == 0) {
            return true;
        }
        auto local_player = local_players.get_at<ZObjectProperty>(0);
        if (local_player == nullptr) {
            return true;
        }
        auto pc = local_player->get<ZObjectProperty>(player_controller_name);
        if (pc == nullptr) {
            return true;
        }
        return pc->get<ZBoolProperty>(show_mouse_name);
    } catch (const std::exception&) {
        return true;
    }
}

void poll(UObject* viewport) {
    if (key_fnames.empty()) {
        key_fnames.reserve(KEY_MAPPINGS.size());
        for (const auto& mapping : KEY_MAPPINGS) {
            key_fnames.emplace_back(mapping.name);
        }
    }

    const bool focused = game_has_focus();

    for (size_t i = 0; i < KEY_MAPPINGS.size(); i++) {
        // When unfocused, treat everything as released, so we send release events and don't get
        // stuck keys
        const bool down =
            focused && (GetAsyncKeyState(KEY_MAPPINGS[i].vk) & 0x8000) != 0;  // NOLINT
        if (down == previous_state[i]) {
            continue;
        }
        previous_state[i] = down;

        if (processing::all_keybinds.empty()) {
            continue;
        }
        processing::handle_key_event(key_fnames[i], down ? IE_PRESSED : IE_RELEASED,
                                     [viewport]() { return is_in_menu(viewport); });
    }
}

}  // namespace input

namespace game_thread {

// Callbacks queued from other threads, run at the start of the next frame
std::mutex queue_mutex{};
std::vector<pyunrealsdk::StaticPyObject> queue{};
std::atomic<bool> has_queued{false};

void run_queued(void) {
    if (!has_queued.load()) {
        return;
    }
    std::vector<pyunrealsdk::StaticPyObject> to_run{};
    {
        const std::lock_guard lock{queue_mutex};
        to_run.swap(queue);
        has_queued = false;
    }
    const py::gil_scoped_acquire gil{};
    for (auto& callback : to_run) {
        try {
            callback();
        } catch (const std::exception& ex) {
            pyunrealsdk::logging::log_python_exception(ex);
        }
    }
    // Release the python objects while we still hold the gil
    to_run.clear();
}

}  // namespace game_thread

namespace hook {

using viewport_tick_func = void (*)(UObject* self, float delta_time);
viewport_tick_func viewport_tick_ptr;

// UGameViewportClient::Tick(float DeltaTime)
const constinit Pattern<27> VIEWPORT_TICK_PATTERN{
    "48 89 5C 24 08"     // mov [rsp+08], rbx
    "48 89 6C 24 10"     // mov [rsp+10], rbp
    "48 89 74 24 18"     // mov [rsp+18], rsi
    "57"                 // push rdi
    "48 83 EC 40"        // sub rsp, 40
    "48 8D 99 18030000"  // lea rbx, [rcx+00000318]
};

void viewport_tick_hook(UObject* self, float delta_time) {
    try {
        game_thread::run_queued();
        input::poll(self);
    } catch (const std::exception& ex) {
        pyunrealsdk::logging::log_python_exception(ex);
    }
    viewport_tick_ptr(self, delta_time);
}

}  // namespace hook

}  // namespace

PYBIND11_MODULE(keybinds, m) {
    detour(hook::VIEWPORT_TICK_PATTERN, hook::viewport_tick_hook, &hook::viewport_tick_ptr,
           "UGameViewportClient::Tick");

    m.def(
        "register_keybind",
        [](const std::optional<FName>& key, const std::optional<EInputEvent>& event,
           bool gameplay_bind, const py::object& callback) -> void* {
            auto key_name = key.has_value() ? *key : processing::ANY_KEY;
            auto data = std::make_shared<processing::KeybindData>(callback, event, gameplay_bind);
            processing::all_keybinds.emplace(std::make_pair(key_name, data));
            return data.get();
        },
        "Registers a new keybind.\n"
        "\n"
        "If key or event are None, any key or event will be matched, and their values\n"
        "will be passed back to the callback. Therefore, based on these args, the\n"
        "callback is run with 0-2 arguments.\n"
        "\n"
        "Note that on Incursion Red River keybinds can't block the key from reaching the\n"
        "game.\n"
        "\n"
        "Args:\n"
        "    key: The key to match, or None to match any.\n"
        "    event: The key event to match, or None to match any.\n"
        "    gameplay_bind: True if this keybind should only trigger during gameplay.\n"
        "    callback: The callback to use.\n"
        "Returns:\n"
        "    An opaque handle to be used in calls to deregister_keybind.",
        "key"_a, "event"_a, "gameplay_bind"_a, "callback"_a);

    m.def(
        "deregister_keybind",
        [](void* handle) {
            std::erase_if(processing::all_keybinds, [handle](const auto& entry) {
                const auto& [key, data] = entry;
                return data.get() == handle;
            });
        },
        "Removes a previously registered keybind.\n"
        "\n"
        "Does nothing if the passed handle is invalid.\n"
        "\n"
        "Args:\n"
        "    handle: The handle returned from `register_keybind`.",
        "handle"_a);

    m.def(
        "_deregister_by_key",
        [](const std::optional<FName>& key) {
            auto key_to_erase = key.has_value() ? *key : processing::ANY_KEY;
            std::erase_if(processing::all_keybinds, [key_to_erase](const auto& entry) {
                const auto& [key_in_map, data] = entry;
                return key_to_erase == key_in_map;
            });
        },
        "Deregisters all keybinds matching the given key.");

    m.def(
        "run_on_game_thread",
        [](const py::object& callback) {
            const std::lock_guard lock{game_thread::queue_mutex};
            game_thread::queue.emplace_back(callback);
            game_thread::has_queued = true;
        },
        "Queues a callback to run on the game thread, at the start of the next frame.\n"
        "\n"
        "Safe to call from any thread. Use this to touch unreal objects from a\n"
        "background thread (e.g. after a download finishes).\n"
        "\n"
        "Args:\n"
        "    callback: A no-arg callable.",
        "callback"_a);

    m.def(
        "_deregister_all", []() { processing::all_keybinds.clear(); },
        "Deregisters all keybinds.");
}
