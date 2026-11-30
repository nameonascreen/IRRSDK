import pefile,sys
exe=sys.argv[1]
pe=pefile.PE(exe,fast_load=True)
img=pe.get_memory_mapped_image()
funcs={'FNameCtor':0x7ff60f140d80,'FNameToString':0x7ff60f151e80,'StaticConstructObject':0x7ff60f3a0c10,'ProcessEvent':0x7ff60f3743b0,'GameEngineTick':0x7ff611c2c5c0,'ProcessInternal':0x7ff60f3747a0,'LoadMap':0x7ff61242aca0,'ProcessConsoleExec':0x7ff60f1ca3e0,'HashTablesGet':0x7ff60f3ac0b0,'ConsoleManagerSingleton':0x7ff60efb28c0,'UStructLink':0x7ff60f24de20}
datas={'GUObjectArray':0x7ff619e24f50,'GMalloc':0x7ff619d34cb8,'GNatives':0x7ff619e23940}
# runtime function table gives exact function starts
pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_EXCEPTION']])
starts=set(e.struct.BeginAddress for e in pe.DIRECTORY_ENTRY_EXCEPTION)
size=pe.OPTIONAL_HEADER.SizeOfImage
lo=min(funcs.values())-size; best=[]
b=(lo//0x10000)*0x10000
while b<=min(funcs.values()):
    n=sum(1 for v in funcs.values() if (v-b) in starts)
    if n>=len(funcs)-1: best.append((n,b))
    b+=0x10000
print(best)
n,b=max(best)
print('BASE',hex(b))
for k,v in {**funcs,**datas}.items(): print(f'{k:24s} RVA 0x{v-b:X}', 'start' if (v-b) in starts else '')
