import re,sys,glob,mmap
src=sys.argv[1]; exe=sys.argv[2]
import pefile
pe=pefile.PE(exe,fast_load=True)
text=[s for s in pe.sections if s.Name.startswith(b'.text')][0]
data=open(exe,'rb').read()
code=data[text.PointerToRawData:text.PointerToRawData+text.SizeOfRawData]
base=pe.OPTIONAL_HEADER.ImageBase+text.VirtualAddress
def compile_pat(s):
    toks=s.replace('{',' ').replace('}',' ').split(); rx=b''
    toks=[t[i:i+2] for t in toks for i in range(0,len(t),2)]
    for t in toks:
        rx+= b'.' if '?' in t else re.escape(bytes([int(t,16)]))
    return re.compile(rx,re.S)
for f in sorted(glob.glob(src)):
    t=open(f).read()
    for m in re.finditer(r'Pattern<\d+>\s+(\w+)\s*\{((?:\s*"[^"]*"(?:\s*//[^\n]*)?)+)',t):
        name=m.group(1); pat=' '.join(re.findall(r'"([^"]*)"',m.group(2)))
        hits=[x.start() for x in compile_pat(pat).finditer(code)]
        print(f"{f.split('/')[-1]:14s} {name:40s} hits={len(hits)} {[hex(base+h) for h in hits[:3]]}")
