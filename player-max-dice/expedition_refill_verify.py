"""Execute refill helper and original price/provider-null machine instructions.

Inventory and modifier lookup APIs are controlled fixtures. This is not gameplay.
"""
import hashlib
import json
import math
import random
import struct
import inspect_pe as pe
import expedition_refill_patch as patch
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE, UC_HOOK_MEM_UNMAPPED
from unicorn.x86_const import *

STACK, MODEL, SHIP, CONTEXT, ASSETS, STOP = 0x100000, 0x200000, 0x300000, 0x400000, 0x500000, 0x600000
NONVOLATILE = [UC_X86_REG_RBX, UC_X86_REG_RBP, UC_X86_REG_RSI, UC_X86_REG_RDI,
               UC_X86_REG_R12, UC_X86_REG_R13, UC_X86_REG_R14, UC_X86_REG_R15,
               *range(UC_X86_REG_XMM6, UC_X86_REG_XMM15+1)]

def f32(v): return struct.unpack('<f', struct.pack('<f', v))[0]
def cost(n, rate, factor):
    base = math.floor(f32(f32(n)*rate))
    signed = f32(f32(-base) * f32(factor))
    return -(int(round(f32(f32(signed+signed)-0.5))) >> 1)

class Refill:
    def __init__(self, code, base=pe.base):
        self.base = base
        self.uc = Uc(UC_ARCH_X86, UC_MODE_64)
        for address in (STACK, MODEL, SHIP, CONTEXT, ASSETS, STOP):
            self.uc.mem_map(address, 0x10000)
        page = (base+patch.CAVE)&~0xfff
        self.uc.mem_map(page, 0x2000)
        self.uc.mem_write(base+patch.CAVE, code)
        self.uc.hook_add(UC_HOOK_MEM_UNMAPPED, self.unmapped)
        self.uc.hook_add(UC_HOOK_CODE, self.hook)

    def unmapped(self, u, access, address, size, value, user):
        if self.base <= address < self.base+0xBA50000:
            page = address&~0xfff
            u.mem_map(page, 0x1000)
            try:
                off=pe.raw(page-self.base)
                u.mem_write(page, pe.data[off:off+0x1000])
            except ValueError: pass
            return True
        raise AssertionError(('unmapped',hex(address),hex(u.reg_read(UC_X86_REG_RIP))))

    def w32(self,p,v): self.uc.mem_write(p,struct.pack('<I',v&0xffffffff))
    def w64(self,p,v): self.uc.mem_write(p,struct.pack('<Q',v))
    def i32(self,p): return struct.unpack('<i',self.uc.mem_read(p,4))[0]
    def q64(self,p): return struct.unpack('<Q',self.uc.mem_read(p,8))[0]

    def configure(self, mode=0, current=10, maximum=100, balances=None, factor=1, **options):
        self.mode,self.current,self.maximum,self.factor=mode,current,maximum,factor
        self.balances=list(balances if balances is not None else [10000]*5)
        self.initial_balances=self.balances[:]
        self.options=options
        self.debits=[]; self.quotes=0; self.lookups=[]
        self.uc.mem_write(SHIP,b'\0'*0x100)
        self.w64(MODEL+0x18,MODEL+0x8000)
        self.w32(SHIP+0xD4,100)
        self.w32(SHIP+0xD8,options.get('health',100))
        if mode in (0,2):
            self.w32(SHIP+0xD4+mode*8,maximum)
            self.w32(SHIP+0xD8+mode*8,current)
        for k in range(5): self.uc.mem_write(ASSETS+k*0x100+0xb2,bytes([k==0]))
        self.before=bytes(self.uc.mem_read(SHIP,0x100))

    def ret(self,value=0):
        u=self.uc;sp=u.reg_read(UC_X86_REG_RSP)
        assert sp%16==8
        u.reg_write(UC_X86_REG_RAX,value&0xffffffffffffffff)
        u.reg_write(UC_X86_REG_RIP,self.q64(sp));u.reg_write(UC_X86_REG_RSP,sp+8)

    def hook(self,u,address,size,user):
        r=address-self.base
        if address==STOP: u.emu_stop();return
        if r==patch.NATIVE['resource']:
            k=u.reg_read(UC_X86_REG_EDX)
            assert u.reg_read(UC_X86_REG_RCX)==MODEL and 0<=k<5
            self.lookups.append(k)
            self.ret(0 if k in self.options.get('missing',[]) else ASSETS+0x100*k);return
        if r in (patch.NATIVE['pending'],patch.NATIVE['budget']):
            assert u.reg_read(UC_X86_REG_RCX)==MODEL
            central=r==patch.NATIVE['pending']
            asset=u.reg_read(UC_X86_REG_RDX if central else UC_X86_REG_R8)
            k=(asset-ASSETS)//0x100
            assert central==(k==0)
            if not central:
                assert u.reg_read(UC_X86_REG_RDX)==CONTEXT
                assert u.reg_read(UC_X86_REG_R9D)==1
            self.ret(self.balances[k]);return
        if r==patch.NATIVE['debit']:
            assert u.reg_read(UC_X86_REG_RCX)==MODEL and u.reg_read(UC_X86_REG_RDX)==CONTEXT
            k=(u.reg_read(UC_X86_REG_R8)-ASSETS)//0x100
            signed=struct.unpack('<i',struct.pack('<I',u.reg_read(UC_X86_REG_R9D)))[0]
            assert signed<0 and -signed<=self.balances[k]
            if self.options.get('debit_failure'):
                self.ret(0);return
            self.balances[k]+=signed; self.debits.append((k,-signed))
            self.ret(1);return
        if r==patch.NATIVE['price']:
            self.quotes+=1
            assert u.reg_read(UC_X86_REG_RDX)==MODEL and u.reg_read(UC_X86_REG_R8)==CONTEXT
        if r==0x5B1D8C0:
            self.ret(1);return
        if r==0x5B1D7C0:
            out=u.reg_read(UC_X86_REG_RCX)
            self.w64(out,0 if self.options.get('no_modifier') else ASSETS)
            self.ret(out);return
        if r==0x5D01C00:
            assert u.reg_read(UC_X86_REG_RCX)==MODEL+0x670
            u.reg_write(UC_X86_REG_XMM0,struct.unpack('<I',struct.pack('<f',self.factor))[0])
            self.ret();return

    def run(self):
        u=self.uc;sp=STACK+0xeff8
        for n,reg in enumerate(NONVOLATILE): u.reg_write(reg,0x777000+n)
        before=[u.reg_read(reg) for reg in NONVOLATILE]
        self.w64(sp,STOP);u.reg_write(UC_X86_REG_RSP,sp)
        for reg,val in [(UC_X86_REG_RCX,MODEL),(UC_X86_REG_RDX,SHIP),(UC_X86_REG_R8,CONTEXT),(UC_X86_REG_R9D,self.mode)]:u.reg_write(reg,val)
        u.emu_start(self.base+patch.CAVE,STOP,count=1000000)
        assert u.reg_read(UC_X86_REG_RIP)==STOP
        assert u.reg_read(UC_X86_REG_RSP)==sp+8
        assert [u.reg_read(reg) for reg in NONVOLATILE]==before
        result=u.reg_read(UC_X86_REG_EAX)
        expected=bytearray(self.before)
        valid=(self.mode in (0,2) and 0<=self.current<self.maximum<=0x1000000
               and self.i32(SHIP+0xD8)>0 and math.isfinite(self.factor))
        # For HP the post-run alive test is valid because the helper never revives zero HP.
        left=self.maximum-self.current;expected_debits=[];b=self.initial_balances[:];bought=0
        if valid:
            choices=[(0,1.5),(1,2.5),(2,1.5)] if self.mode==0 else [(0,1),(3,5),(4,2)]
            factor=1 if self.options.get('no_modifier') else self.factor
            for k,rate in choices:
                if k in self.options.get('missing',[]) or b[k]<0:continue
                n=max((x for x in range(left+1) if cost(x,rate,factor)<=b[k]),default=0)
                fee=cost(n,rate,factor)
                if not n or (fee and self.options.get('debit_failure')):continue
                if fee:b[k]-=fee;expected_debits.append((k,fee))
                bought+=n;left-=n
            struct.pack_into('<i',expected,0xD8+self.mode*8,self.current+bought)
        assert result==bought,(self.options,self.mode,result,bought,self.current,self.maximum,self.initial_balances,self.factor)
        assert bytes(u.mem_read(SHIP,0x100))==expected
        assert self.debits==expected_debits,(self.debits,expected_debits)
        assert self.balances==b
        return result

def verify_helper(code):
    rng=random.Random(1500);cases=[]
    for mode in (0,2):
        for balances in ([10000]*5,[0]*5,[1,100,100,100,100],[9,2,10,5,8],[20,0,0,0,0]):
            for factor in (0,.5,1,1.25,2):
                cases.append(dict(mode=mode,current=1,maximum=30,balances=balances,factor=factor))
    for _ in range(100):
        cases.append(dict(mode=rng.choice([0,2]),current=rng.randrange(1,20),maximum=30,
                          balances=[rng.randrange(60) for _ in range(5)],factor=rng.choice([.25,.75,1,1.5,3])))
    cases += [dict(current=0),dict(current=-1),dict(maximum=0),dict(current=100),dict(current=110),
              dict(mode=1),dict(mode=3),dict(mode=2,health=0),dict(mode=2,current=0),
              dict(missing=[0]),dict(missing=[0,1,2,3,4]),dict(debit_failure=True),dict(factor=.5,no_modifier=True),
              dict(factor=float('nan'),balances=[0x7fffffff]*5),
              dict(factor=float('inf'),balances=[0x7fffffff]*5)]
    count=0
    for base in (pe.base,0x180000000,0x7ff600000000):
        fixture=Refill(code,base)
        for case in cases:
            fixture.configure(**case);fixture.run();count+=1
    return {'cases':count,'status':'passed','native_price_and_null_provider_instructions':True,
            'coin_first_material_fallback':True,'partial_purchase_native_group_rounding':True,
            'expense_modifier_preserved':True,'capacity_no_revive_and_nonvolatile_checked':True,
            'aslr_bases':3,'code_sha256':hashlib.sha256(code).hexdigest(),
            'boundary':'Balances, debit, resource resolution and expense-modifier lookup are controlled fixtures; no game run.'}

if __name__=='__main__':
    result=verify_helper(patch.CODE)
    (pe.ROOT/'expedition_refill_results.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,indent=2))
