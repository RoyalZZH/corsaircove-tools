"""Execute Range hooks and original activation/removal/weak-array instructions.

Allocator, TSet primitives, and range-change notification are controlled
fixtures. Native gates, per-camp one-bonus calculation and weak lifetime run.
"""
import hashlib
import json
from pathlib import Path
import struct
import inspect_pe as pe
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn.x86_const import *

STACK, ARENA, STOP = 0x100000, 0x200000, 0x500000
NONVOL = [UC_X86_REG_RBX,UC_X86_REG_RBP,UC_X86_REG_RSI,UC_X86_REG_RDI,
          UC_X86_REG_R12,UC_X86_REG_R13,UC_X86_REG_R14,UC_X86_REG_R15,
          *range(UC_X86_REG_XMM6,UC_X86_REG_XMM15+1)]

class RangeMachine:
    def __init__(self,base):
        import principles_range_patch as p
        self.p,self.base=p,base
        self.uc=Uc(UC_ARCH_X86,UC_MODE_64)
        self.uc.mem_map(STACK,0x10000);self.uc.mem_map(ARENA,0x200000);self.uc.mem_map(STOP,0x1000)
        self.pages=set()
        for rva in (0x5B04DE0,0x5B1C720,0x5C7B420,0x5B48300,0x5CC7B30,
                    0x5CDD850,0x5CE7DA0,0x47B8000):self.native_page(rva)
        self.stub={0x126F280,0x12FA1F0,0x12A3580,0x5A93F10,0x5B05410,
                   0x5ABFAD0,0x5D94F40,p.NATIVE['collect']}
        for rva in self.stub:
            if rva&~0xfff not in self.pages:self.map_page(rva)
            self.uc.mem_write(base+rva,b'\xc3')
        self.uc.mem_map(base+p.COLLECTOR,0x2000)
        for rva,code in ((p.COLLECTOR,p.COLLECTOR_CODE),(p.NEW_CAMP,p.NEW_CAMP_CODE),(p.RANGE_INIT,p.INIT_CODE)):
            self.uc.mem_write(base+rva,code)
        for patch in p.PATCHES:
            if patch['rva'] in (p.ACTIVATE_SITE,p.DEACTIVATE_SITE):
                self.uc.mem_write(base+patch['rva'],bytes.fromhex(patch['after']))
        self.uc.hook_add(UC_HOOK_CODE,self.hook)
        self.reset()

    def map_page(self,rva):
        page=rva&~0xfff;self.uc.mem_map(self.base+page,0x1000);self.pages.add(page)
    def native_page(self,rva):
        page=rva&~0xfff
        if page not in self.pages:
            self.map_page(page);self.uc.mem_write(self.base+page,pe.data[pe.raw(page):pe.raw(page)+0x1000])
    def reset(self):
        self.uc.mem_write(ARENA,bytes(0x200000));self.cursor=ARENA+0x10000
        self.model=ARENA;self.sets={};self.calls=[];self.refs=[];self.original_args=None
    def alloc(self,size=0x100):
        at=self.cursor;self.cursor+=(size+15)&~15;return at
    def q(self,a,v=None):
        if v is not None:self.uc.mem_write(a,struct.pack('<Q',v))
        return struct.unpack('<Q',self.uc.mem_read(a,8))[0]
    def d(self,a,v=None):
        if v is not None:self.uc.mem_write(a,struct.pack('<i',v))
        return struct.unpack('<i',self.uc.mem_read(a,4))[0]
    def b(self,a,v=None):
        if v is not None:self.uc.mem_write(a,bytes([v]))
        return self.uc.mem_read(a,1)[0]
    def f(self,a,v=None):
        if v is not None:self.uc.mem_write(a,struct.pack('<f',v))
        return struct.unpack('<f',self.uc.mem_read(a,4))[0]
    def weak(self,at,obj,valid=True):
        ctrl=self.alloc(16);self.q(at,obj);self.q(at+8,ctrl)
        self.uc.mem_write(ctrl,bytes([int(valid),0,32,0]));self.refs.append(ctrl);return ctrl
    def array(self,at,rows):
        ptr=self.alloc(max(16,len(rows)*16))
        for i,(obj,valid) in enumerate(rows):self.weak(ptr+i*16,obj,valid)
        self.q(at,ptr);self.d(at+8,len(rows));self.d(at+12,len(rows));return ptr
    def building(self,player=True,active=True):
        obj=self.alloc(0x400);ref=self.alloc(16);self.weak(ref,obj);self.q(obj,ref)
        owner=self.alloc();self.q(obj+0x2a8,owner);self.b(owner+0x59,int(player))
        conn=self.alloc();self.q(obj+0x2f8,conn);self.b(conn+0x32,0)
        hp=self.alloc();self.q(obj+0x1c8,hp);self.f(hp+0x14,100)
        rt=self.alloc();self.q(obj+0x328,rt);self.b(rt+0x80,int(active))
        return obj
    def camp(self,player=True,base_range=10000):
        obj=self.building(player);rt=self.alloc(0x400);self.q(obj+0x2e8,rt)
        self.f(rt+0x328,base_range);self.f(rt+0x32c,base_range);self.sets[rt+0x2d8]=set()
        return obj
    def source(self,**kw):
        obj=self.building(kw.get('player',True),kw.get('active',True));rt=self.q(obj+0x328)
        effect=self.alloc();self.q(effect,self.base+self.p.VTABLE if not kw.get('other') else 0x12345678)
        self.f(effect+0x28,5000);arr=self.alloc(16);self.q(arr,effect);self.q(rt,arr);self.d(rt+8,1)
        for flag,off in [('unavailable',0x10),('deleted',0x11),('disabled',0xa0)]:
            if kw.get(flag):self.b(obj+off,1)
        if kw.get('paused'):self.b(self.q(obj+0x1c8)+0x20,1)
        if kw.get('unfinished'):self.q(obj+0x1b8,self.alloc())
        if kw.get('disconnected'):self.b(self.q(obj+0x2f8)+0x32,1)
        return obj,effect
    def seed(self,camp,source):
        rt=self.q(camp+0x2e8);ss=self.sets[rt+0x2d8];ss.add(source)
        self.d(rt+0x2e0,len(ss));self.f(rt+0x32c,self.f(rt+0x328)+5000)
    def ret(self,value=0):
        u=self.uc;sp=u.reg_read(UC_X86_REG_RSP)
        assert sp%16==8
        u.reg_write(UC_X86_REG_RIP,self.q(sp));u.reg_write(UC_X86_REG_RSP,sp+8)
        for reg in (UC_X86_REG_RCX,UC_X86_REG_RDX,UC_X86_REG_R8,UC_X86_REG_R9,UC_X86_REG_R10,UC_X86_REG_R11):u.reg_write(reg,0xeeee0000+reg)
        u.reg_write(UC_X86_REG_RAX,value&0xffffffffffffffff)
    def hook(self,u,address,size,user):
        rva=address-self.base
        if rva not in self.stub:return
        self.calls.append(rva)
        rcx,rdx,r8,r9=[u.reg_read(r)for r in (UC_X86_REG_RCX,UC_X86_REG_RDX,UC_X86_REG_R8,UC_X86_REG_R9)]
        result=0
        if rva==0x126F280:
            assert rcx==0x810
            old=self.q(rdx);count=self.d(rdx+8);buf=self.alloc(0x1000)
            if count:self.uc.mem_write(buf,bytes(self.uc.mem_read(old,count*16)))
            self.q(rdx,buf);self.d(rdx+12,256);result=count
        elif rva in (0x12FA1F0,0x12A3580):pass
        elif rva==self.p.NATIVE['collect']:
            self.original_args=(rcx,rdx,r8,r9,self.q(u.reg_read(UC_X86_REG_RSP)+0x28))
            result=0x8765432101234567
        elif rva==0x5A93F10:
            source=self.q(r8);result=0 if source in self.sets[rcx] else -1
        elif rva==0x5B05410:
            source=self.q(r8);ss=self.sets[rcx];ss.add(source);self.d(rcx+8,len(ss));self.d(rdx,0);result=rdx
        elif rva==0x5ABFAD0:
            ss=self.sets[rcx];ss.discard(self.q(rdx));self.d(rcx+8,len(ss));result=1
        elif rva==0x5D94F40:
            assert rcx==self.model
            value=struct.unpack('<f',struct.pack('<I',u.reg_read(UC_X86_REG_XMM2)&0xffffffff))[0]
            self.f(self.q(rdx+0x2e8)+0x32c,value)
        self.ret(result)
    def run(self,rva,rcx=0,rdx=0,r8=0,r9=0,arg5=0,regs=None,flags=2):
        u=self.uc;sp=STACK+0x8008
        preserved={r:0x7890000+i for i,r in enumerate(NONVOL)}
        if regs:preserved.update({r:v for r,v in regs.items()if r in NONVOL})
        for reg,v in preserved.items():u.reg_write(reg,v)
        self.q(sp,STOP);self.q(sp+0x28,arg5)
        u.reg_write(UC_X86_REG_RSP,sp)
        for reg,v in zip((UC_X86_REG_RCX,UC_X86_REG_RDX,UC_X86_REG_R8,UC_X86_REG_R9),(rcx,rdx,r8,r9)):u.reg_write(reg,v)
        if regs:
            for reg,v in regs.items():u.reg_write(reg,v)
        u.reg_write(UC_X86_REG_EFLAGS,flags)
        try:u.emu_start(self.base+rva,STOP,count=200000)
        except Exception as exc:raise AssertionError((hex(rva),hex(u.reg_read(UC_X86_REG_RIP)),str(exc)))from exc
        assert u.reg_read(UC_X86_REG_RIP)==STOP
        assert u.reg_read(UC_X86_REG_RSP)==sp+8
        assert all(u.reg_read(reg)==value for reg,value in preserved.items())
        return u.reg_read(UC_X86_REG_RAX)
    def counts(self):
        return {c:struct.unpack('<H',self.uc.mem_read(c+2,2))[0] for c in self.refs}

def verify_helpers():
    import principles_range_patch as p
    cases=0
    for base in (pe.base,0x180000000,0x7ff600000000):
        m=RangeMachine(base)
        # Real native weak-array deduplication, increment and release.
        for mode in ('normal','duplicates','enemy','unfinished','deleted','expired','null_control','missing_camp','negative_count','null_owner'):
            m.reset();src,_=m.source();a=m.camp();b=m.camp();c=m.camp(False)
            rows=[(a,True),(b,True),(c,True)]
            expected=[a,b]
            if mode=='duplicates':rows+=[(a,True),(b,True)]
            if mode=='enemy':m.b(m.q(b+0x2a8)+0x59,0);expected=[a]
            if mode=='unfinished':m.q(b+0x1b8,m.alloc());expected=[a]
            if mode=='deleted':m.b(b+0x11,1);expected=[a]
            if mode=='expired':rows[1]=(b,False);expected=[a]
            if mode=='missing_camp':m.q(b+0x2e8,0);expected=[a]
            if mode=='null_owner':m.q(b+0x2a8,0)
            arr=m.array(m.model+0x1898,rows)
            if mode=='null_control':m.q(arr+16+8,0);expected=[a]
            if mode=='negative_count':m.d(m.model+0x18a0,-1);expected=[]
            out=m.alloc();before=m.counts()
            m.run(p.COLLECTOR,m.model,src,out,0x111100000001,arg5=0x222200000001)
            got=[m.q(m.q(out)+i*16)for i in range(m.d(out+8))]
            assert got==expected,(mode,got,expected)
            m.run(0x47B8000,m.q(out),len(got))
            assert m.counts()==before,mode
            cases+=1
        m.reset();src,_=m.source(player=False);out=m.alloc()
        result=m.run(p.COLLECTOR,m.model,src,out,0xabc000000001,arg5=0xdef000000001)
        assert m.original_args==(m.model,src,out,0xabc000000001,0xdef000000001)
        assert result==0x8765432101234567;cases+=1
        # Preserve COMISS outcome for all non-global cases, including NaN flags.
        for original_flags,original in [(2,1),(0x42,0),(3,0),(0x47,0)]:
            for mode in ('normal','enemy_source','enemy_target','inactive','expired_source','expired_target','null_source','null_target','null_control','no_runtime'):
                m.reset();src,_=m.source(player=mode!='enemy_source',active=mode!='inactive');camp=m.camp(mode!='enemy_target')
                sr=m.alloc(16);cr=m.alloc(16)
                m.weak(sr,0 if mode=='null_source' else src,mode!='expired_source')
                m.weak(cr,0 if mode=='null_target' else camp,mode!='expired_target')
                if mode=='null_control':m.q(sr+8,0)
                if mode=='no_runtime':m.q(src+0x328,0)
                result=m.run(p.NEW_CAMP,regs={UC_X86_REG_RSI:sr,UC_X86_REG_R14:cr,UC_X86_REG_RAX:0xabcdef1234567800},flags=original_flags)
                expected=1 if mode=='normal' else original
                assert result==0xabcdef1234567800+expected,(mode,original_flags,result)
                assert bool(m.uc.reg_read(UC_X86_REG_EFLAGS)&0x40)==(expected==0)
                cases+=1
        # Run original activate/remove and native one-bonus decision through the hooks.
        for mode in ('active','inactive','paused','unfinished','deleted','disabled','unavailable','disconnected','expired','other','nonplayer','not_initializing'):
            m.reset();opts={mode:True}if mode not in('active','inactive','nonplayer','not_initializing','expired')else{}
            src,eff=m.source(active=mode!='inactive',player=mode!='nonplayer',**opts)
            a=m.camp();b=m.camp();enemy=m.camp(False)
            m.array(m.model+0x1898,[(a,True),(b,True),(enemy,True)])
            m.array(m.model+0x1928,[(src,mode!='expired')])
            m.b(m.model+0x24,int(mode!='not_initializing'))
            m.seed(a,src)
            before=m.counts()
            m.run(p.RANGE_INIT,m.model)
            expect_on=(mode=='active')
            skip=mode in('expired','other','nonplayer','not_initializing')
            assert m.f(m.q(a+0x2e8)+0x32c)==(15000 if expect_on or skip else 10000),mode
            assert m.f(m.q(b+0x2e8)+0x32c)==(15000 if expect_on else 10000),mode
            assert m.f(m.q(enemy+0x2e8)+0x32c)==10000
            m.run(p.RANGE_INIT,m.model)
            assert m.f(m.q(a+0x2e8)+0x32c)==(15000 if expect_on or skip else 10000),mode
            assert m.counts()==before,mode
            cases+=1
        # Two sources never stack; removing first retains bonus, last resets.
        m.reset();a=m.camp();b=m.camp();m.array(m.model+0x1898,[(a,True),(b,True)])
        src1,e1=m.source();src2,e2=m.source();before=m.counts()
        for src,effect in ((src1,e1),(src2,e2),(src1,e1)):
            m.run(p.NATIVE['activate'],effect,m.model,src)
            assert all(m.f(m.q(c+0x2e8)+0x32c)==15000 for c in (a,b));cases+=1
        m.run(p.NATIVE['deactivate'],e1,m.model,src1)
        assert all(m.f(m.q(c+0x2e8)+0x32c)==15000 for c in (a,b));cases+=1
        m.run(p.NATIVE['deactivate'],e2,m.model,src2)
        assert all(m.f(m.q(c+0x2e8)+0x32c)==10000 for c in (a,b));cases+=1
        assert m.counts()==before
    report={'range_cases':cases,'aslr_bases':3,'helper_sha256':p.CODE_SHA256,
            'native':'5C7B420, 5B48300 and subpredicates; 5B04DE0/5B1C720 dedupe; 47B8000 weak release; 5CC7B30/5CDD850 activation/removal',
            'fixtures':'Allocator and TSet lookup/insertion/removal, nonplayer selector forwarding, final range-change notification. No game or save mutation.'}
    (Path(__file__).parent/'principles_range_results.json').write_text(json.dumps(report,indent=2)+'\n','utf-8')
    return report

if __name__=='__main__':print(json.dumps(verify_helpers(),indent=2))
