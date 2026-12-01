#include "unrealsdk/pch.h"
#include "unrealsdk/unreal/wrappers/wrapped_struct.h"
#include "unrealsdk/unreal/cast.h"
#include "unrealsdk/unreal/classes/ustruct.h"
#include "unrealsdk/unreal/prop_traits.h"
#include "unrealsdk/unreal/properties/zproperty.h"
#include "unrealsdk/unreal/structs/tarray.h"
#include "unrealsdk/unreal/wrappers/unreal_pointer.h"
#include "unrealsdk/unreal/wrappers/unreal_pointer_funcs.h"
#include "unrealsdk/unrealsdk.h"

namespace unrealsdk::unreal {

namespace {

/**
 * @brief Checks if a property is a type the sdk can't otherwise handle, but which is safe to skip
 *        when it holds nothing (an empty TMap/TSet is all zeros - nothing to copy or free).
 *
 * @param prop The property.
 * @param addr The address of the property's value.
 * @param base The base address of the containing struct, or 0 to skip the empty check.
 * @return True if the property should be skipped.
 */
bool skip_unsupported_container(const ZProperty* prop, uintptr_t base, bool throw_if_not_empty) {
    static const FName map_name{L"MapProperty"};
    static const FName set_name{L"SetProperty"};
    auto cls_name = prop->Class()->Name();
    if (cls_name != map_name && cls_name != set_name) {
        return false;
    }
    for (size_t i = 0; i < static_cast<size_t>(prop->ArrayDim()); i++) {
        // TMap/TSet start with a TSparseArray, which starts with a TArray - its count is the size
        auto addr = base + prop->Offset_Internal() + (i * prop->ElementSize());
        auto count = reinterpret_cast<TArray<void>*>(addr)->count;
        if (count != 0) {
            if (throw_if_not_empty) {
                throw std::runtime_error("Copying a non-empty " + (std::string)cls_name
                                         + " is not supported");
            }
            LOG(DEV_WARNING, "Leaking non-empty {} '{}'", (std::string)cls_name, prop->Name());
        }
    }
    return true;
}

}  // namespace

void copy_struct(uintptr_t dest, const WrappedStruct& src) {
    if (dest == reinterpret_cast<uintptr_t>(src.base.get())) {
        LOG(DEV_WARNING, "Refusing to copy struct of type {} to itself, at address {:p}",
            src.type->Name(), src.base.get());
        return;
    }

    for (const auto& prop : src.type->properties()) {
        if (skip_unsupported_container(prop, reinterpret_cast<uintptr_t>(src.base.get()), true)) {
            continue;
        }
        cast(prop, [dest, &src]<typename T>(const T* prop) {
            for (size_t i = 0; i < static_cast<size_t>(prop->ArrayDim()); i++) {
                set_property<T>(prop, i, dest, src.get<T>(prop, i));
            }
        });
    }
}

void destroy_struct(const UStruct* type, uintptr_t addr) {
    for (const auto& prop : type->properties()) {
        try {
            if (skip_unsupported_container(prop, addr, false)) {
                continue;
            }
            cast(prop, [addr]<typename T>(const T* prop) {
                for (size_t i = 0; i < static_cast<size_t>(prop->ArrayDim()); i++) {
                    destroy_property<T>(prop, i, addr);
                }
            });
        } catch (const std::exception& ex) {
            // It's important not to throw, this is called during destructors, just continue, keep
            // on trying to destroy the rest
            // Log it to dev warning - don't want to use error to not freak out casusal users, this
            // should only really happen if a dev is messing with unsupported property types.
            LOG(DEV_WARNING, "Error while destroying '{}' struct: {}", type->Name(), ex.what());
        }
    }
}

WrappedStruct::WrappedStruct(const UStruct* type) : type(type), base(type) {}

WrappedStruct::WrappedStruct(const UStruct* type, void* base, const UnrealPointer<void>& parent)
    : type(type), base(parent, base) {}

WrappedStruct::WrappedStruct(const WrappedStruct& other) : type(other.type), base(other.type) {
    if (this->base != nullptr && other.base != nullptr) {
        copy_struct(reinterpret_cast<uintptr_t>(this->base.get()), other);
    }
}

WrappedStruct::WrappedStruct(WrappedStruct&& other) noexcept
    : type(std::exchange(other.type, nullptr)), base(std::exchange(other.base, {nullptr})) {}

WrappedStruct WrappedStruct::copy_reference(void) const {
    return {this->type, this->base.get(), this->base};
}

WrappedStruct& WrappedStruct::operator=(const WrappedStruct& other) {
    if (other.type != this->type) {
        throw std::runtime_error("Struct is not an instance of " + this->type->Name());
    }
    if (this->base != nullptr && other.base != nullptr) {
        copy_struct(reinterpret_cast<uintptr_t>(this->base.get()), other);
    }
    return *this;
}
WrappedStruct& WrappedStruct::operator=(WrappedStruct&& other) noexcept {
    std::swap(this->type, other.type);
    std::swap(this->base, other.base);
    return *this;
}

WrappedStruct WrappedStruct::copy_params_only(void) const {
    WrappedStruct new_struct{this->type};
    if (this->base == nullptr || new_struct.base == nullptr) {
        return new_struct;
    }

    auto dest = reinterpret_cast<uintptr_t>(new_struct.base.get());
    for (const auto& prop : this->type->properties()) {
        if ((prop->PropertyFlags() & ZProperty::PROP_FLAG_PARAM) == 0) {
            continue;
        }
        if (skip_unsupported_container(prop, reinterpret_cast<uintptr_t>(this->base.get()), true)) {
            continue;
        }

        cast(prop, [dest, this]<typename T>(const T* prop) {
            for (size_t i = 0; i < static_cast<size_t>(prop->ArrayDim()); i++) {
                set_property<T>(prop, i, dest, this->get<T>(prop, i));
            }
        });
    }

    return new_struct;
}

}  // namespace unrealsdk::unreal
