#ifndef UNREALSDK_UNREAL_STRUCTS_FGBXDEFPTR_H
#define UNREALSDK_UNREAL_STRUCTS_FGBXDEFPTR_H

#include "unrealsdk/pch.h"
#include "unrealsdk/unreal/structs/fname.h"

namespace unrealsdk::unreal {

struct FGbxDef;
class UScriptStruct;

UNREALSDK_UNREAL_STRUCT_PADDING_PUSH()

struct FGbxDefPtr {
    FName name;
    UScriptStruct* type = nullptr;
    FGbxDef* instance = nullptr;
};

UNREALSDK_UNREAL_STRUCT_PADDING_POP()

}  // namespace unrealsdk::unreal

#endif /* UNREALSDK_UNREAL_STRUCTS_FGBXDEFPTR_H */
