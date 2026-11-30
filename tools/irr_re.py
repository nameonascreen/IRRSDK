import pefile,sys,struct,re
from capstone import *
from capstone.x86 import *
EXE=sys.argv[1]
pe=pefile.PE(EXE,fast_load=True)
img=pe.get_memory_mapped_image()
IB=pe.OPTIONAL_HEADER.ImageBase
secs={s.Name.rstrip(b'\0').decode():(s.VirtualAddress,s.Misc_VirtualSize) for s in pe.sections}
md=Cs(CS_ARCH_X86,CS_MODE_64); md.detail=True
def dis(rva,n=80,maxb=0x600):
    out=[]
    for i in md.disasm(img[rva:rva+maxb],rva):
        out.append(i)
        if len(out)>=n: break
    return out
def riptarget(i):
    for op in i.operands:
        if op.type==X86_OP_MEM and op.mem.base==X86_REG_RIP: return i.address+i.size+op.mem.disp
    return None
def in_sec(rva,name):
    a,s=secs[name]; return a<=rva<a+s
print({k:(hex(a),hex(s)) for k,(a,s) in secs.items()})
