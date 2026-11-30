#ifndef UNREALSDK_GAME_IRR_IRR_H
#define UNREALSDK_GAME_IRR_IRR_H

#include "unrealsdk/pch.h"
#include "unrealsdk/exports.h"
#include "unrealsdk/utils.h"

#if UNREALSDK_FLAVOUR == UNREALSDK_FLAVOUR_OAK2

#include "unrealsdk/game/abstract_hook.h"
#include "unrealsdk/game/selector.h"

/*
Incursion Red River (Games of Tomorrow) - stock Unreal Engine 5.6, MSVC shipping build.

The core layouts match the OAK2 flavour (validated against the game's own code: GUObjectArray item
stride/serial number offset, FNamePool, FProperty/UFunction offsets). A few UClass offsets are
detected at runtime, see `IRRHook::detect_offsets`.
*/

namespace unrealsdk::game {

#ifndef UNREALSDK_IMPORTING
class IRRHook : public AbstractHook {
   protected:
    static void hook_process_event(void);
    static void hook_call_function(void);

    static void find_gobjects(void);
    static void find_gmalloc(void);
    static void find_fname_funcs(void);
    static void find_gnatives(void);
    static void find_construct_object(void);
    static void find_load_package(void);
    static void find_console_command(void);

    static void detect_offsets(void);

    [[nodiscard]] unreal::UObject* find_object_uncached(unreal::UClass* cls,
                                                        const std::wstring& name) const;
    static void inject_console(void);

   public:
    void hook(void) override;
    void post_init(void) override;

    [[nodiscard]] bool is_console_ready(void) const override;

    [[nodiscard]] const unreal::GObjects& gobjects(void) const override;
    [[nodiscard]] void* u_malloc(size_t len) const override;
    [[nodiscard]] void* u_realloc(void* original, size_t len) const override;
    void u_free(void* data) const override;
    [[nodiscard]] unreal::UObject* construct_object(unreal::UClass* cls,
                                                    unreal::UObject* outer,
                                                    const unreal::FName& name,
                                                    uint64_t flags,
                                                    unreal::UObject* template_obj) const override;
    [[nodiscard]] unreal::UObject* find_object(unreal::UClass* cls,
                                               const std::wstring& name) const override;
    [[nodiscard]] unreal::UObject* load_package(const std::wstring& name,
                                                uint32_t flags) const override;
    void fname_init(unreal::FName* name, const wchar_t* str, uint32_t number) const override;
    [[nodiscard]] std::variant<const std::string_view, const std::wstring_view> fname_get_str(
        const unreal::FName& name) const override;
    void fframe_step(unreal::FFrame* frame, unreal::UObject* obj, void* param) const override;
    void process_event(unreal::UObject* object,
                       unreal::UFunction* func,
                       void* params) const override;
    void uconsole_output_text(const std::wstring& str) const override;
    [[nodiscard]] std::wstring uobject_path_name(const unreal::UObject* obj) const override;
    [[nodiscard]] std::wstring ffield_path_name(const unreal::FField* field) const override;
    void ftext_as_culture_invariant(unreal::FText* text, std::wstring_view str) const override;
    void fsoftobjectptr_assign(unreal::FSoftObjectPtr* ptr,
                               const unreal::UObject* obj) const override;
    void flazyobjectptr_assign(unreal::FLazyObjectPtr* ptr,
                               const unreal::UObject* obj) const override;
    [[nodiscard]] const unreal::offsets::OffsetList& get_offsets(void) const override;
};

template <>
struct GameTraits<IRRHook> {
    static constexpr auto NAME = "Incursion Red River";

    static bool matches_executable(std::string_view executable) {
        return executable == "Test_C-Win64-Shipping.exe";
    }
};

namespace irr {

/**
 * @brief Gets the mutable offset list, used to patch in offsets detected at runtime.
 *
 * @return A reference to the offset list.
 */
unreal::offsets::OffsetList& mutable_offsets(void);

}  // namespace irr

#endif

}  // namespace unrealsdk::game

#endif

#endif /* UNREALSDK_GAME_IRR_IRR_H */
