#include "unrealsdk/pch.h"
#include "unrealsdk/game/irr/irr.h"
#include "unrealsdk/game/irr/offsets.h"
#include "unrealsdk/memory.h"
#include "unrealsdk/unreal/alignment.h"
#include "unrealsdk/unreal/classes/uclass.h"
#include "unrealsdk/unreal/classes/uobject.h"
#include "unrealsdk/unreal/offset_list.h"
#include "unrealsdk/unreal/structs/fframe.h"
#include "unrealsdk/unreal/structs/fimplementedinterface.h"
#include "unrealsdk/unreal/structs/fname.h"
#include "unrealsdk/unreal/structs/gnames.h"
#include "unrealsdk/unreal/structs/tarray.h"
#include "unrealsdk/unreal/wrappers/gobjects.h"
#include "unrealsdk/unrealsdk.h"

#if UNREALSDK_FLAVOUR == UNREALSDK_FLAVOUR_OAK2 && !defined(UNREALSDK_IMPORTING)

using namespace unrealsdk::unreal;
using namespace unrealsdk::memory;

namespace unrealsdk::game {

void IRRHook::hook(void) {
    // Globals first - the game is still starting up when we get loaded, these all wait until the
    // relevant global has been initialized.
    find_gmalloc();
    find_gobjects();
    find_fname_funcs();
    find_gnatives();

    hook_process_event();
    hook_call_function();

    find_construct_object();
    find_load_package();
    find_console_command();
}

void IRRHook::post_init(void) {
    detect_offsets();
    inject_console();
}

#pragma region Offsets

namespace irr {
namespace {

// NOLINTNEXTLINE(cppcoreguidelines-avoid-non-const-global-variables)
unreal::offsets::OffsetList offsets_list = OFFSET_LIST_FROM_NAMESPACE();

}  // namespace

unreal::offsets::OffsetList& mutable_offsets(void) {
    return offsets_list;
}

}  // namespace irr

const unreal::offsets::OffsetList& IRRHook::get_offsets(void) const {
    return irr::offsets_list;
}

#pragma endregion

#pragma region GMalloc

namespace {

// `mov rcx, [GMalloc]` followed by `imul rbx, rbp`
const constexpr Pattern<11> GMALLOC_SIG{
    "48 8B 0D {????????}"  // mov rcx, [Test_C-Win64-Shipping.exe+C044CB8]
    "48 0F AF DD"          // imul rbx, rbp
};

struct FMalloc;
struct FMallocVFtable {
    uintptr_t unknown00;
    uintptr_t unknown08;
    uintptr_t unknown10;
    uintptr_t unknown18;
    uintptr_t unknown20;
    void* (*u_malloc)(FMalloc* self, uint64_t len, uint32_t align);
    uintptr_t unknown30;
    void* (*u_realloc)(FMalloc* self, void* original, uint64_t len, uint32_t align);
    uintptr_t unknown40;
    void* (*u_free)(FMalloc* self, void* data);
};
struct FMalloc {
    FMallocVFtable* vftable;
};

FMalloc* gmalloc;

}  // namespace

void IRRHook::find_gmalloc(void) {
    auto sig = GMALLOC_SIG.sigscan("GMalloc");
    volatile auto gmalloc_ptr = read_offset<FMalloc**>(sig);
    LOG(MISC, "GMalloc ptr: {:p}", reinterpret_cast<void*>(gmalloc_ptr));
    while (*gmalloc_ptr == nullptr) {
        std::this_thread::sleep_for(std::chrono::milliseconds{50});
    }
    gmalloc = *gmalloc_ptr;
    LOG(MISC, "GMalloc: {:p}", reinterpret_cast<void*>(gmalloc));
}

void* IRRHook::u_malloc(size_t len) const {
    auto ret = gmalloc->vftable->u_malloc(gmalloc, len, get_malloc_alignment(len));
    memset(ret, 0, len);
    return ret;
}
void* IRRHook::u_realloc(void* original, size_t len) const {
    return gmalloc->vftable->u_realloc(gmalloc, original, len, get_malloc_alignment(len));
}
void IRRHook::u_free(void* data) const {
    gmalloc->vftable->u_free(gmalloc, data);
}

#pragma endregion

#pragma region GObjects

namespace {

const constexpr Pattern<10> GOBJECTS_SIG{
    "44 8B 0D {????????}"  // mov r9d, [Test_C-Win64-Shipping.exe+C134F50] (GUObjectArray)
    "49 8B CF"             // mov rcx, r15
};

GObjects gobjects_wrapper{};

}  // namespace

void IRRHook::find_gobjects(void) {
    auto sig = GOBJECTS_SIG.sigscan("GObjects");
    auto gobjects_ptr = read_offset<GObjects::internal_type>(sig);
    LOG(MISC, "GObjects: {:p}", reinterpret_cast<void*>(gobjects_ptr));

    gobjects_wrapper = GObjects(gobjects_ptr);

    while (gobjects_ptr->ObjObjects.Count == 0) {
        std::this_thread::sleep_for(std::chrono::milliseconds{50});
    }
    LOG(MISC, "GObjObjects at {}", gobjects_ptr->ObjObjects.Count);
}

const unreal::GObjects& IRRHook::gobjects(void) const {
    return gobjects_wrapper;
}

#pragma endregion

#pragma region FName

namespace {

const constexpr Pattern<11> FNAMEPOOL_SIG{
    "48 8D 0D {????????}"  // lea rcx, [Test_C-Win64-Shipping.exe+C050E00] (FNamePool)
    "8B FA"                // mov edi, edx
    "75 ??"                // jne ...
};

const constexpr Pattern<16> FNAME_CTOR_SIG{
    "48 89 5C 24 08"  // mov [rsp+08], rbx
    "57"              // push rdi
    "48 83 EC 30"     // sub rsp, 30
    "48 8B D9"        // mov rbx, rcx
    "41 8B F8"        // mov edi, r8d
};

FNamePool* name_pool_ptr = nullptr;

// FName::FName(const TCHAR* Name, EFindName FindType)
using fname_ctor_func = FName* (*)(FName* self, const wchar_t* str, uint32_t find_type);
fname_ctor_func fname_ctor_ptr;

constexpr uint32_t FNAME_ADD = 1;

}  // namespace

void IRRHook::find_fname_funcs(void) {
    fname_ctor_ptr = FNAME_CTOR_SIG.sigscan<fname_ctor_func>("FName::FName");
    LOG(MISC, "FName::FName: {:p}", reinterpret_cast<void*>(fname_ctor_ptr));

    name_pool_ptr = read_offset<FNamePool*>(FNAMEPOOL_SIG.sigscan("FNamePool"));
    LOG(MISC, "FNamePool: {:p}", reinterpret_cast<void*>(name_pool_ptr));

    // The pool is lazily constructed - wait until it has its first block
    volatile auto* first_block = &name_pool_ptr->chunks[0];
    while (*first_block == nullptr) {
        std::this_thread::sleep_for(std::chrono::milliseconds{50});
    }
}

std::variant<const std::string_view, const std::wstring_view> IRRHook::fname_get_str(
    const unreal::FName& name) const {
    auto entry = reinterpret_cast<irr::FNameEntry*>(name_pool_ptr->at(name.index));
    const size_t size = entry->Metadata >> irr::FNameEntry::META_SIZE_BIT_OFFSET;

    if ((entry->Metadata & FNameEntry::NAME_WIDE_MASK) != 0) {
        return std::wstring_view{&entry->Name.Wide[0], size};
    }
    return std::string_view{&entry->Name.Ansi[0], size};
}

void IRRHook::fname_init(FName* name, const wchar_t* str, uint32_t number) const {
    fname_ctor_ptr(name, str, FNAME_ADD);
    if (number != 0) {
        name->number = number;
    }
}

#pragma endregion

#pragma region FFrame::Step

namespace {

using gnatives_func = void (*)(UObject* obj, FFrame* stack, void* param);
gnatives_func* gnatives_table_ptr;

// One of the static native registrations, writing GNatives[0]
const constexpr Pattern<19> GNATIVES_SIG{
    "48 89 05 {????????}"     // mov [Test_C-Win64-Shipping.exe+C133940], rax (GNatives)
    "74 ??"                   // je ...
    "C7 05 ???????? 00000000"  // mov dword ptr [...], 0
};

}  // namespace

void IRRHook::find_gnatives(void) {
    gnatives_table_ptr = read_offset<decltype(gnatives_table_ptr)>(GNATIVES_SIG.sigscan("GNatives"));
    LOG(MISC, "GNatives: {:p}", reinterpret_cast<void*>(gnatives_table_ptr));
}

void IRRHook::fframe_step(FFrame* frame, UObject* obj, void* param) const {
    auto curr_native = *frame->Code();
    frame->Code()++;
    gnatives_table_ptr[curr_native](obj, frame, param);
}

#pragma endregion

#pragma region Runtime offset detection

namespace {

bool is_readable(const void* ptr, size_t size) {
    MEMORY_BASIC_INFORMATION info{};
    if (VirtualQuery(ptr, &info, sizeof(info)) == 0) {
        return false;
    }
    if (info.State != MEM_COMMIT || (info.Protect & (PAGE_NOACCESS | PAGE_GUARD)) != 0) {
        return false;
    }
    auto end = reinterpret_cast<uintptr_t>(info.BaseAddress) + info.RegionSize;
    return reinterpret_cast<uintptr_t>(ptr) + size <= end;
}

// Finds a class object by its (unqualified) name and outer package name, without relying on any
// of the offsets we're trying to detect.
UObject* find_class_raw(const FName& package, const FName& name) {
    for (auto obj : gobjects()) {
        if (obj == nullptr || obj->Name() != name) {
            continue;
        }
        auto outer = obj->Outer();
        if (outer == nullptr || outer->Name() != package) {
            continue;
        }
        if (obj->Class() != nullptr && obj->Class()->Name() == L"Class"_fn) {
            return obj;
        }
    }
    return nullptr;
}

void detect_cdo_offset(void) {
    auto& offsets = irr::mutable_offsets();
    const auto default_offset = offsets.UClass.ClassDefaultObject;

    UObject* obj_cls = nullptr;
    for (auto i = 0; i < 600 && obj_cls == nullptr; i++) {  // up to a minute
        obj_cls = find_class_raw(L"/Script/CoreUObject"_fn, L"Object"_fn);
        if (obj_cls == nullptr) {
            std::this_thread::sleep_for(std::chrono::milliseconds{100});
        }
    }
    if (obj_cls == nullptr) {
        LOG(WARNING, "Couldn't find UObject class to validate the CDO offset, using {:#x}",
            default_offset);
        return;
    }

    const FName default_name{L"Default__Object"};
    constexpr size_t search_start = 0xB0;
    constexpr size_t search_end = 0x200;

    for (auto attempt = 0; attempt < 600; attempt++) {
        auto base = reinterpret_cast<uintptr_t>(obj_cls);
        // Check the default first
        std::vector<size_t> candidates{default_offset};
        for (size_t off = search_start; off < search_end; off += sizeof(void*)) {
            candidates.push_back(off);
        }
        for (auto off : candidates) {
            auto ptr = *reinterpret_cast<UObject**>(base + off);
            if (ptr == nullptr || !is_readable(ptr, sizeof(irr::UObject))) {
                continue;
            }
            if (reinterpret_cast<irr::UObject*>(ptr)->Class
                    == reinterpret_cast<irr::UClass*>(obj_cls)
                && ptr->Name() == default_name) {
                if (off != default_offset) {
                    LOG(WARNING, "UClass::ClassDefaultObject detected at {:#x} (default {:#x})",
                        off, default_offset);
                    offsets.UClass.ClassDefaultObject =
                        static_cast<unreal::offsets::offset_type>(off);
                } else {
                    LOG(MISC, "UClass::ClassDefaultObject validated at {:#x}", off);
                }
                return;
            }
        }
        std::this_thread::sleep_for(std::chrono::milliseconds{100});
    }
    LOG(WARNING, "Couldn't detect the CDO offset, using {:#x}", default_offset);
}

void detect_interfaces_offset(void) {
    auto& offsets = irr::mutable_offsets();
    const auto default_offset = offsets.UClass.Interfaces;

    // ActorComponent implements Interface_AssetUserData - a nice early engine class to check
    UObject* cls = nullptr;
    for (auto i = 0; i < 1200 && cls == nullptr; i++) {  // up to two minutes
        cls = find_class_raw(L"/Script/Engine"_fn, L"ActorComponent"_fn);
        if (cls == nullptr) {
            std::this_thread::sleep_for(std::chrono::milliseconds{100});
        }
    }
    if (cls == nullptr) {
        LOG(WARNING, "Couldn't find ActorComponent to validate UClass::Interfaces, using {:#x}",
            default_offset);
        return;
    }

    const FName iface_name{L"Interface_AssetUserData"};
    auto base = reinterpret_cast<uintptr_t>(cls);

    std::vector<size_t> candidates{default_offset};
    for (size_t off = 0x118; off < 0x280; off += sizeof(void*)) {
        candidates.push_back(off);
    }
    for (auto off : candidates) {
        auto arr = reinterpret_cast<TArray<FImplementedInterface>*>(base + off);
        if (arr->data == nullptr || arr->count <= 0 || arr->count > 16 || arr->max < arr->count
            || arr->max > 256) {
            continue;
        }
        if (!is_readable(arr->data, sizeof(FImplementedInterface) * arr->count)) {
            continue;
        }
        for (int32_t i = 0; i < arr->count; i++) {
            auto iface_cls = reinterpret_cast<UObject*>(arr->data[i].Class);
            if (iface_cls == nullptr || !is_readable(iface_cls, sizeof(irr::UObject))) {
                continue;
            }
            if (iface_cls->Name() == iface_name) {
                if (off != default_offset) {
                    LOG(WARNING, "UClass::Interfaces detected at {:#x} (default {:#x})", off,
                        default_offset);
                    offsets.UClass.Interfaces = static_cast<unreal::offsets::offset_type>(off);
                } else {
                    LOG(MISC, "UClass::Interfaces validated at {:#x}", off);
                }
                return;
            }
        }
    }
    LOG(WARNING, "Couldn't detect UClass::Interfaces, using {:#x}", default_offset);
}

}  // namespace

void IRRHook::detect_offsets(void) {
    // CDOs are needed straight away (e.g. finding classes' defaults from the init script), so do
    // this one synchronously. Interfaces are rarely needed, and the class we check against
    // appears later in startup, so don't block on it.
    detect_cdo_offset();
    std::thread(detect_interfaces_offset).detach();
}

#pragma endregion

}  // namespace unrealsdk::game

#endif
