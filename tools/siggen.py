import re
ta,ts=secs['.text']; text=img[ta:ta+ts]
def ins_mask(i):
    """bytes of instruction with wildcards for rip-rel disp & rel branches"""
    b=list(i.bytes); mask=[False]*len(b)
    if i.group(CS_GRP_JUMP) or i.group(CS_GRP_CALL):
        for op in i.operands:
            if op.type==X86_OP_IMM:
                n=4 if i.size>=5 else 1
                for k in range(i.size-n,i.size): mask[k]=True
    for op in i.operands:
        if op.type==X86_OP_MEM and op.mem.base==X86_REG_RIP:
            off=i.disp_offset
            for k in range(off,off+4): mask[k]=True
    return b,mask
def count(pat):
    rx=b''.join(b'.' if m else re.escape(bytes([x])) for x,m in pat)
    return len(re.findall(rx,text,re.S)) if True else 0
def fmt(pat,cap=None):
    out=[];k=0
    for idx,(x,m) in enumerate(pat):
        if cap is not None and idx==cap: out.append('{')
        out.append('??' if m else f'{x:02X}')
        if cap is not None and idx==cap+3: out.append('}')
    s=' '.join(out).replace('{ ','{').replace(' }','}')
    return s
def func_sig(rva,maxins=40):
    pat=[]
    for i in dis(rva,maxins,0x200):
        b,m=ins_mask(i); pat+=list(zip(b,m))
        if len(pat)>=12 and count(pat)==1: return fmt(pat),len(pat)
    return None
def data_sig(target,maxpre=6):
    xs=[]
    for mm in re.finditer(rb'(?:[\x40-\x4f]?)[\x8b\x8d\x89\x3b\x39\x80\x83\xc6\xff]',text):
        pass
    # find rip-relative refs by scanning for disp matches (4-byte) quickly
    best=None
    for p in range(0,len(text)-4):
        pass
    return best
import numpy as np
_arr=None
def xrefs(target):
    global _arr
    if _arr is None:
        _arr=np.frombuffer(text[:len(text)//4*4+0],dtype=np.uint8)
    n=len(text)-8
    res=set()
    for align in range(4):
        a=np.frombuffer(text[align:align+((n-align)//4)*4],dtype='<i4')
        pos=np.arange(len(a),dtype=np.int64)*4+align
        for k in (0,1,4):
            hit=np.nonzero(ta+pos+4+a.astype(np.int64)+k==target)[0]
            for h in hit:
                p=int(pos[h])
                for back in (6,5,4,3,2):
                    s=p-back
                    try: i=next(md.disasm(text[s:s+16],ta+s))
                    except StopIteration: continue
                    if riptarget(i)==target and i.disp_offset==back:
                        res.add(ta+s); break
    return sorted(res)
def data_sig(target):
    best=None
    for x in xrefs(target):
        # build sig starting at xref instruction, extend forward; capture disp of first ins
        ins=list(dis(x,12,0x60))
        if not ins or ins[0].address!=x: continue
        first=ins[0]
        pat=[];cap=first.disp_offset
        for i in ins:
            b,m=ins_mask(i); pat+=list(zip(b,m))
            if len(pat)>=10 and count(pat)==1:
                if best is None or len(pat)<best[1]: best=(fmt(pat,cap),len(pat),hex(x),first.mnemonic+' '+first.op_str)
                break
    return best
def count(pat,limit=2):
    # longest literal run as anchor
    best=(0,0);s=None
    for idx,(x,m) in enumerate(pat+[(0,True)]):
        if not m and s is None: s=idx
        if m and s is not None:
            if idx-s>best[1]-best[0]: best=(s,idx)
            s=None
    a,b=best; anchor=bytes(x for x,_ in pat[a:b]); n=0; pos=text.find(anchor)
    while pos!=-1:
        st=pos-a
        if st>=0 and all(m or text[st+k]==x for k,(x,m) in enumerate(pat)):
            n+=1
            if n>=limit: return n
        pos=text.find(anchor,pos+1)
    return n
_orig_data_sig=data_sig
def data_sig(target,maxx=40):
    best=None
    for x in xrefs(target)[:maxx]:
        ins=list(dis(x,12,0x60))
        if not ins or ins[0].address!=x: continue
        first=ins[0];pat=[];cap=first.disp_offset
        for i in ins:
            b,m=ins_mask(i); pat+=list(zip(b,m))
            if len(pat)>=10 and count(pat)==1:
                if best is None or len(pat)<best[1]: best=(fmt(pat,cap),len(pat),hex(x),first.mnemonic+' '+first.op_str)
                break
    return best
