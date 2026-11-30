#ifndef UNREALSDK_UNREAL_STRUCTS_FTEXT_H
#define UNREALSDK_UNREAL_STRUCTS_FTEXT_H

#include "unrealsdk/pch.h"
#include "unrealsdk/unreal/structs/tsharedpointer.h"

namespace unrealsdk::game {

class BL4Hook;
class IRRHook;

}

namespace unrealsdk::unreal {

UNREALSDK_UNREAL_STRUCT_PADDING_PUSH()

struct FTextData {
    uintptr_t* vftable;
#if UNREALSDK_FTEXT_FORMAT == UNREALSDK_FTEXT_FORMAT_RAW_PTR
    std::atomic<uint32_t> ref_count;
#endif
};

struct FText {
   private:
    friend class game::BL4Hook;
    friend class game::IRRHook;

    static const constexpr auto FLAG_TRANSIENT = 1 << 0;
    static const constexpr auto FLAG_INVARIANT_CULTURE = 1 << 1;
    static const constexpr auto FLAG_FROM_NAME_OR_STRING = 1 << 4;

#if UNREALSDK_FTEXT_FORMAT == UNREALSDK_FTEXT_FORMAT_TSHAREDPTR
    TSharedPointer<FTextData> data;
#elif UNREALSDK_FTEXT_FORMAT == UNREALSDK_FTEXT_FORMAT_RAW_PTR \
    || UNREALSDK_FTEXT_FORMAT == UNREALSDK_FTEXT_FORMAT_NOT_IMPLEMENTED
    // Even if not implemented, we need to define something called data, might as well use this one
    FTextData* data;
#else
#error Unknown FText format
#endif

    uint32_t flags;

   public:
    /**
     * @brief Construct a new FText using a given string.
     * @note Automatically converts utf8 to utf16 (or vice versa) if needed.
     *
     * @param str The string to set it to. Always uses invariant culture.
     */
    FText() = default;
    FText(std::string_view str);
    FText(std::wstring_view str);

    /**
     * @brief Assigns a new value to the FText.
     * @note Automatically converts utf8 to utf16 (or vice versa) if needed.
     *
     * @param str The string to assign.
     * @return A reference to this FText.
     */
    FText& operator=(std::string_view str);
    FText& operator=(std::wstring_view str);

    /**
     * @brief Convert the FText to it's string representation.
     * @note Automatically converts utf8 to utf16 (or vice versa), as needed.
     *
     * @return The converted string.
     */
    operator std::string() const;
    operator std::wstring() const;
    operator std::wstring_view() const;

    /**
     * @brief Destroys the FText.
     */
    ~FText();

    // Encourage not storing FTexts (should use std strings) by deleting all of these.
    FText(const FText&) = delete;
    FText(FText&&) = delete;
    FText& operator=(const FText&) = delete;
    FText& operator=(FText&&) = delete;
};

UNREALSDK_UNREAL_STRUCT_PADDING_POP()

}  // namespace unrealsdk::unreal

// Custom FText formatter, which just casts to a string first
template <>
struct std::formatter<unrealsdk::unreal::FText> : std::formatter<std::string> {
    auto format(unrealsdk::unreal::FText text, std::format_context& ctx) const {
        return formatter<std::string>::format((std::string)text, ctx);
    }
};

#endif /* UNREALSDK_UNREAL_STRUCTS_FTEXT_H */
