#include "unrealsdk/pch.h"
#include "unrealsdk/game/irr/irr.h"
#include "unrealsdk/hook_manager.h"
#include "unrealsdk/locks.h"
#include "unrealsdk/memory.h"
#include "unrealsdk/unreal/structs/fframe.h"

#if UNREALSDK_FLAVOUR == UNREALSDK_FLAVOUR_OAK2 && !defined(UNREALSDK_IMPORTING)

using namespace unrealsdk::memory;
using namespace unrealsdk::unreal;

namespace unrealsdk::game {

#pragma region CallFunction

namespace {

using call_function_func = void(UObject* obj, FFrame* stack, void* result, UFunction* func);
call_function_func* call_function_ptr;

// binfold seems good at picking up UObject::execVirtualFunction, it calls two functions, first is
// UObject::FindFunctionChecked, second is this
const constexpr Pattern<55> CALL_FUNCTION_SIG{
    "40 55"                 // push rbp
    "41 54"                 // push r12
    "41 55"                 // push r13
    "41 56"                 // push r14
    "41 57"                 // push r15
    "48 83 EC 70"           // sub rsp, 70
    "48 8D 6C 24 30"        // lea rbp, [rsp+30]
    "48 89 5D 70"           // mov [rbp+70], rbx
    "48 89 75 78"           // mov [rbp+78], rsi
    "48 89 BD 80000000"     // mov [rbp+00000080], rdi
    "48 8B 05 ????????"     // mov rax, [__security_cookie]
    "48 33 C5"              // xor rax, rbp
    "48 89 45 30"           // mov [rbp+30], rax
    "41 8B 81 B0000000"     // mov eax, [r9+000000B0] (UFunction::FunctionFlags)
};

}  // namespace

namespace {

void call_function_hook(UObject* obj, FFrame* stack, void* result, UFunction* func) {
    try {
        auto data = hook_manager::impl::preprocess_hook(L"CallFunction", func, obj);
        if (data != nullptr) {
            WrappedStruct args{func};
            auto original_code = stack->extract_current_args(args);

            hook_manager::Details hook{.obj = obj,
                                       .args = &args,
                                       .ret = {func->find_return_param()},
                                       .func = {.func = func, .object = obj}};

            const bool block_execution =
                hook_manager::impl::run_hooks_of_type(data, hook_manager::Type::PRE, hook);

            if (block_execution) {
                stack->Code()++;
            } else {
                stack->Code() = original_code;
                call_function_ptr(obj, stack, result, func);
            }

            if (hook.ret.has_value()) {
                // Result is a pointer directly to where the property should go, remove the offset
                hook.ret.copy_to(reinterpret_cast<uintptr_t>(result)
                                 - hook.ret.prop->Offset_Internal());
            }

            if (!hook_manager::impl::has_post_hooks(data)) {
                return;
            }

            if (hook.ret.prop != nullptr && !hook.ret.has_value() && !block_execution) {
                hook.ret.copy_from(reinterpret_cast<uintptr_t>(result)
                                   - hook.ret.prop->Offset_Internal());
            }

            if (!block_execution) {
                hook_manager::impl::run_hooks_of_type(data, hook_manager::Type::POST, hook);
            }

            hook_manager::impl::run_hooks_of_type(data, hook_manager::Type::POST_UNCONDITIONAL,
                                                  hook);

            return;
        }
    } catch (const std::exception& ex) {
        LOG(ERROR, "An exception occurred during the CallFunction hook: {}", ex.what());
    }

    call_function_ptr(obj, stack, result, func);
}

void locking_call_function_hook(UObject* obj, FFrame* stack, void* result, UFunction* func) {
    const locks::FunctionCall lock{};
    call_function_hook(obj, stack, result, func);
}

static_assert(std::is_same_v<decltype(call_function_hook), call_function_func>,
              "call_function signature is incorrect");
static_assert(std::is_same_v<decltype(locking_call_function_hook), call_function_func>,
              "call_function signature is incorrect");

}  // namespace

void IRRHook::hook_call_function(void) {
    detour(CALL_FUNCTION_SIG,
           locks::FunctionCall::enabled() ? locking_call_function_hook : call_function_hook,
           &call_function_ptr, "CallFunction");
}

#pragma endregion

#pragma region ProcessEvent

namespace {

using process_event_func = void(UObject* obj, UFunction* func, void* params);
process_event_func* process_event_ptr;

const constexpr Pattern<24> PROCESS_EVENT_SIG{
    "40 55"             // push rbp
    "56"                // push rsi
    "57"                // push rdi
    "41 54"             // push r12
    "41 55"             // push r13
    "41 56"             // push r14
    "41 57"             // push r15
    "48 81 EC 00010000" // sub rsp, 00000100
    "48 8D 6C 24 30"    // lea rbp, [rsp+30]
};

}  // namespace

namespace {

void process_event_hook(UObject* obj, UFunction* func, void* params) {
    try {
        auto data = hook_manager::impl::preprocess_hook(L"ProcessEvent", func, obj);
        if (data != nullptr) {
            // Copy args so that hooks can't modify them, for parity with call function
            const WrappedStruct args_base{func, params};
            WrappedStruct args = args_base.copy_params_only();
            hook_manager::Details hook{.obj = obj,
                                       .args = &args,
                                       .ret = {func->find_return_param()},
                                       .func = {.func = func, .object = obj}};

            const bool block_execution =
                hook_manager::impl::run_hooks_of_type(data, hook_manager::Type::PRE, hook);

            if (!block_execution) {
                process_event_ptr(obj, func, params);
            }

            if (hook.ret.has_value()) {
                hook.ret.copy_to(reinterpret_cast<uintptr_t>(params));
            }

            if (!hook_manager::impl::has_post_hooks(data)) {
                return;
            }

            if (hook.ret.prop != nullptr && !hook.ret.has_value() && !block_execution) {
                hook.ret.copy_from(reinterpret_cast<uintptr_t>(params));
            }

            if (!block_execution) {
                hook_manager::impl::run_hooks_of_type(data, hook_manager::Type::POST, hook);
            }

            hook_manager::impl::run_hooks_of_type(data, hook_manager::Type::POST_UNCONDITIONAL,
                                                  hook);

            return;
        }
    } catch (const std::exception& ex) {
        LOG(ERROR, "An exception occurred during the ProcessEvent hook: {}", ex.what());
    }

    process_event_ptr(obj, func, params);
}

void locking_process_event_hook(UObject* obj, UFunction* func, void* params) {
    const locks::FunctionCall lock{};
    process_event_hook(obj, func, params);
}

static_assert(std::is_same_v<decltype(process_event_hook), process_event_func>,
              "process_event signature is incorrect");
static_assert(std::is_same_v<decltype(process_event_hook), decltype(locking_process_event_hook)>,
              "process_event signature is incorrect");

}  // namespace

void IRRHook::hook_process_event(void) {
    detour(PROCESS_EVENT_SIG,
           locks::FunctionCall::enabled() ? locking_process_event_hook : process_event_hook,
           &process_event_ptr, "ProcessEvent");
}

void IRRHook::process_event(UObject* object, UFunction* func, void* params) const {
    // When we call it manually, always call the locking version, it will pass right through if
    // locks are disabled
    locking_process_event_hook(object, func, params);
}

#pragma endregion

}  // namespace unrealsdk::game

#endif
