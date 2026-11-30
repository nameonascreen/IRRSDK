#include "unrealsdk/pch.h"
#include "unrealsdk/game/irr/irr.h"
#include "unrealsdk/memory.h"
#include "unrealsdk/unreal/classes/uclass.h"
#include "unrealsdk/unreal/classes/ufunction.h"
#include "unrealsdk/unreal/classes/uobject.h"
#include "unrealsdk/unreal/find_class.h"
#include "unrealsdk/unreal/properties/zproperty.h"
#include "unrealsdk/unreal/properties/zstrproperty.h"
#include "unrealsdk/unreal/structs/ffield.h"
#include "unrealsdk/unreal/structs/fname.h"
#include "unrealsdk/unreal/structs/ftext.h"
#include "unrealsdk/unreal/structs/tpersistentobjectptr.h"
#include "unrealsdk/unreal/wrappers/gobjects.h"
#include "unrealsdk/unreal/wrappers/wrapped_struct.h"
#include "unrealsdk/unrealsdk.h"

#if UNREALSDK_FLAVOUR == UNREALSDK_FLAVOUR_OAK2 && !defined(UNREALSDK_IMPORTING)

using namespace unrealsdk::unreal;
using namespace unrealsdk::memory;

namespace unrealsdk::game {

#pragma region Path Names

/*
These are reimplementations of UObjectBaseUtility::GetPathName and FField::GetPathName - doing it
ourselves means one less thing which can break when the game updates.
*/

namespace {

bool is_package(const UObject* obj) {
    // Must be a function static - FNames can't be created during dll init, before the hook exists
    static const FName package_name{L"Package"};
    return obj != nullptr && obj->Class() != nullptr && obj->Class()->Name() == package_name;
}

void append_obj_path_name(const UObject* obj, std::wstring& out) {
    auto outer = obj->Outer();
    if (outer != nullptr) {
        append_obj_path_name(outer, out);
        // SUBOBJECT_DELIMITER_CHAR is used for objects whose outer isn't a package, but whose
        // outer's outer is
        if (!is_package(outer) && is_package(outer->Outer())) {
            out += L':';
        } else {
            out += L'.';
        }
    }
    out += static_cast<std::wstring>(obj->Name());
}

}  // namespace

std::wstring IRRHook::uobject_path_name(const UObject* obj) const {
    if (obj == nullptr) {
        return L"None";
    }
    std::wstring out;
    append_obj_path_name(obj, out);
    return out;
}

std::wstring IRRHook::ffield_path_name(const FField* field) const {
    if (field == nullptr) {
        return L"None";
    }

    std::vector<FName> parent_fields;
    std::wstring out;
    for (auto owner = field->Owner(); owner != nullptr;) {
        if (owner.is_ffield()) {
            auto owner_field = owner.as_ffield();
            parent_fields.push_back(owner_field->Name());
            owner = owner_field->Owner();
        } else {
            append_obj_path_name(owner.as_uobject(), out);
            out += L':';
            break;
        }
    }
    for (auto it = parent_fields.rbegin(); it != parent_fields.rend(); it++) {
        out += static_cast<std::wstring>(*it);
        out += L'.';
    }
    out += static_cast<std::wstring>(field->Name());
    return out;
}

#pragma endregion

#pragma region ConstructObject

namespace {

UNREALSDK_UNREAL_STRUCT_PADDING_PUSH()

struct FStaticConstructObjectParameters {
    UClass* Class{};
    UObject* Outer{};
    FName Name;
    uint32_t SetFlags{};
    int InternalSetFlags{};
    bool bCopyTransientsFromClassDefaults{};
    bool bAssumeTemplateIsArchetype{};
    UObject* Template{};
    void* InstanceGraph{};
    void* ExternalPackage{};
    // TFunction<void()> PropertyInitCallback, then SubobjectOverrides, then anything newer - all
    // of which are safe to leave zero-initialized
    char dummy[0x80]{};
};

UNREALSDK_UNREAL_STRUCT_PADDING_POP()

using construct_obj_func = UObject* (*)(FStaticConstructObjectParameters* params);
construct_obj_func construct_obj_ptr;

// StaticConstructObject_Internal(const FStaticConstructObjectParameters&)
const constexpr Pattern<28> CONSTRUCT_OBJECT_SIG{
    "4C 8B DC"              // mov r11, rsp
    "55"                    // push rbp
    "53"                    // push rbx
    "41 56"                 // push r14
    "49 8D AB 28FEFFFF"     // lea rbp, [r11-000001D8]
    "48 81 EC C0020000"     // sub rsp, 000002C0
    "48 8B 05 ????????"     // mov rax, [__security_cookie]
};

}  // namespace

void IRRHook::find_construct_object(void) {
    construct_obj_ptr = CONSTRUCT_OBJECT_SIG.sigscan<construct_obj_func>("StaticConstructObject");
    LOG(MISC, "StaticConstructObject: {:p}", reinterpret_cast<void*>(construct_obj_ptr));
}

UObject* IRRHook::construct_object(UClass* cls,
                                   UObject* outer,
                                   const FName& name,
                                   uint64_t flags,
                                   UObject* template_obj) const {
    if (flags > std::numeric_limits<uint32_t>::max()) {
        throw std::out_of_range("construct_object flags out of range, only 32-bits are supported");
    }

    FStaticConstructObjectParameters params{};
    params.Class = cls;
    params.Outer = outer;
    params.Name = name;
    params.SetFlags = static_cast<uint32_t>(flags);
    params.InternalSetFlags = 0;
    params.Template = template_obj;

    return construct_obj_ptr(&params);
}

#pragma endregion

#pragma region FindObject

namespace {

bool iequals(std::wstring_view a, std::wstring_view b) {
    return a.size() == b.size()
           && std::equal(a.begin(), a.end(), b.begin(), [](wchar_t x, wchar_t y) {
                  return std::towlower(x) == std::towlower(y);
              });
}

}  // namespace

namespace {

std::wstring to_lower(std::wstring_view str) {
    std::wstring out{str};
    std::ranges::transform(out, out.begin(), [](wchar_t chr) { return std::towlower(chr); });
    return out;
}

// Lowercased path name -> weak pointer to the object last found there
std::unordered_map<std::wstring, FWeakObjectPtr> find_object_cache{};
std::mutex find_object_cache_mutex{};

}  // namespace

UObject* IRRHook::find_object(UClass* cls, const std::wstring& name) const {
    auto key = to_lower(name);
    {
        const std::lock_guard lock{find_object_cache_mutex};
        auto it = find_object_cache.find(key);
        if (it != find_object_cache.end()) {
            // The weak pointer tells us if the object's been destroyed since
            auto cached = gobjects().get_weak_object(&it->second);
            if (cached != nullptr && (cls == nullptr || cached->is_instance(cls))) {
                return cached;
            }
            if (cached == nullptr) {
                find_object_cache.erase(it);
            }
        }
    }

    auto found = this->find_object_uncached(cls, name);
    if (found != nullptr) {
        const std::lock_guard lock{find_object_cache_mutex};
        FWeakObjectPtr weak{};
        gobjects().set_weak_object(&weak, found);
        find_object_cache[key] = weak;
    }
    return found;
}

UObject* IRRHook::find_object_uncached(UClass* cls, const std::wstring& name) const {
    /*
    Rather than relying on StaticFindObject (whose signature keeps changing between engine
    versions), walk GObjects. We pre-filter on the final name component, which is a cheap integer
    comparison, so this is fast enough for the occasional lookup.
    */
    auto last_sep = name.find_last_of(L".:");
    auto short_name = last_sep == std::wstring::npos ? name : name.substr(last_sep + 1);
    if (short_name.empty()) {
        return nullptr;
    }

    const FName short_fname{short_name};

    for (auto obj : gobjects()) {
        if (obj == nullptr || obj->Name() != short_fname) {
            continue;
        }
        if (cls != nullptr && !obj->is_instance(cls)) {
            continue;
        }
        if (last_sep == std::wstring::npos) {
            // A bare name can only match a top level object (i.e. a package)
            if (obj->Outer() == nullptr) {
                return obj;
            }
            continue;
        }
        if (iequals(this->uobject_path_name(obj), name)) {
            return obj;
        }
    }
    return nullptr;
}

#pragma endregion

#pragma region LoadPackage

namespace {

using load_package_func = UObject* (*)(const UObject* outer,
                                       const wchar_t* name,
                                       uint32_t flags,
                                       void* reader_override,
                                       void* instancing_context,
                                       void* diff_package_path);
load_package_func load_package_ptr;

// UPackage* LoadPackage(UPackage* InOuter, const TCHAR* InLongPackageNameOrFilename, ...)
const constexpr Pattern<39> LOAD_PACKAGE_SIG{
    "48 89 5C 24 08"  // mov [rsp+08], rbx
    "48 89 74 24 18"  // mov [rsp+18], rsi
    "48 89 7C 24 20"  // mov [rsp+20], rdi
    "55"              // push rbp
    "41 54"           // push r12
    "41 55"           // push r13
    "41 56"           // push r14
    "41 57"           // push r15
    "48 8D 6C 24 D1"  // lea rbp, [rsp-2F]
    "48 81 EC 90000000"  // sub rsp, 00000090
    "45 33 ED"           // xor r13d, r13d
};

}  // namespace

void IRRHook::find_load_package(void) {
    load_package_ptr = LOAD_PACKAGE_SIG.sigscan_nullable<load_package_func>();
    LOG(MISC, "LoadPackage: {:p}", reinterpret_cast<void*>(load_package_ptr));
}

UObject* IRRHook::load_package(const std::wstring& name, uint32_t flags) const {
    if (load_package_ptr == nullptr) {
        throw std::runtime_error("LoadPackage was not found - the game may have updated");
    }
    return load_package_ptr(nullptr, name.c_str(), flags, nullptr, nullptr, nullptr);
}

#pragma endregion

#pragma region FText

void IRRHook::ftext_as_culture_invariant(FText* text, std::wstring_view str) const {
    // `UKismetTextLibrary::Conv_StringToText` is just `return FText::AsCultureInvariant(InString);`
    static UFunction* func = nullptr;
    static UObject* cdo = nullptr;
    static ZProperty* ret_prop = nullptr;
    if (func == nullptr) {
        auto cls = find_class(L"/Script/Engine.KismetTextLibrary");
        if (cls == nullptr) {
            throw std::runtime_error("Couldn't find KismetTextLibrary");
        }
        func = cls->find_func_and_validate(L"Conv_StringToText"_fn);
        cdo = cls->ClassDefaultObject();
        ret_prop = func->find_return_param();
    }

    WrappedStruct params{func};
    params.set<ZStrProperty>(L"InString"_fn, std::wstring{str});
    this->process_event(cdo, func, params.base.get());

    // Steal the returned text, then zero it so it doesn't get destroyed with the params
    auto ret_addr = reinterpret_cast<uintptr_t>(params.base.get()) + ret_prop->Offset_Internal();
    memcpy(static_cast<void*>(text), reinterpret_cast<void*>(ret_addr), sizeof(FText));
    memset(reinterpret_cast<void*>(ret_addr), 0, sizeof(FText));
}

#pragma endregion

#pragma region Soft/Lazy Object Pointers

namespace {

UNREALSDK_UNREAL_STRUCT_PADDING_PUSH()

/*
UE5 layout - the generic sdk struct is the UE4 one. Both are 0x28 bytes, and both keep a heap string
at +0x18, so the generic destroy still frees the right thing.
*/
struct FUtf8String {
    char* data;
    int32_t count;
    int32_t max;
};
struct FTopLevelAssetPath {
    FName PackageName;
    FName AssetName;
};
struct FSoftObjectPath5 {
    FTopLevelAssetPath AssetPath;
    FUtf8String SubPathString;
};
struct FSoftObjectPtr5 {
    FWeakObjectPtr WeakPtr;
    FSoftObjectPath5 ObjectID;
};
static_assert(sizeof(FSoftObjectPtr5) == 0x28);
static_assert(offsetof(FSoftObjectPtr5, ObjectID.SubPathString) == 0x18);

UNREALSDK_UNREAL_STRUCT_PADDING_POP()

void set_utf8_string(FUtf8String& str, const std::string& value) {
    if (str.data != nullptr) {
        unrealsdk::u_free(str.data);
    }
    str = {};
    if (value.empty()) {
        return;
    }
    // Count includes the null terminator
    auto size = static_cast<int32_t>(value.size() + 1);
    str.data = unrealsdk::u_malloc<char>(static_cast<size_t>(size));
    memcpy(str.data, value.c_str(), static_cast<size_t>(size));
    str.count = size;
    str.max = size;
}

}  // namespace

void IRRHook::fsoftobjectptr_assign(FSoftObjectPtr* ptr, const UObject* obj) const {
    auto* soft = reinterpret_cast<FSoftObjectPtr5*>(ptr);

    gobjects().set_weak_object(&soft->WeakPtr, obj);

    if (obj == nullptr) {
        soft->ObjectID.AssetPath = {};
        set_utf8_string(soft->ObjectID.SubPathString, "");
        return;
    }

    // "/Game/Path/Package.Asset:Sub.Object" -> package, asset, subpath
    auto path = utils::narrow(this->uobject_path_name(obj));
    std::string package = path;
    std::string asset;
    std::string subpath;

    auto dot = path.find('.');
    if (dot != std::string::npos) {
        package = path.substr(0, dot);
        auto rest = path.substr(dot + 1);
        auto colon = rest.find(':');
        if (colon != std::string::npos) {
            asset = rest.substr(0, colon);
            subpath = rest.substr(colon + 1);
        } else {
            asset = rest;
        }
    }

    soft->ObjectID.AssetPath.PackageName = FName{package};
    soft->ObjectID.AssetPath.AssetName = asset.empty() ? FName{} : FName{asset};
    set_utf8_string(soft->ObjectID.SubPathString, subpath);
}

void IRRHook::flazyobjectptr_assign(FLazyObjectPtr* ptr, const UObject* obj) const {
    // We can't derive an object's persistent guid, so only the weak pointer half is set
    gobjects().set_weak_object(&ptr->weak_ptr, obj);
    // UE5 layout: FWeakObjectPtr then a 16 byte FUniqueObjectGuid (no tag, unlike the generic struct)
    constexpr size_t guid_offset = sizeof(FWeakObjectPtr);
    constexpr size_t guid_size = 0x10;
    memset(reinterpret_cast<uint8_t*>(ptr) + guid_offset, 0, guid_size);
}

#pragma endregion

}  // namespace unrealsdk::game

#endif
