"""Isolated x64 shop/restock tests, including original pricing, ledgers and storage.

Only controlled engine lookups, notifications and allocation are fixtures.
No running process or save is read or written.
"""
import hashlib
import json
import math
import struct
import inspect_pe as pe
import autostock_patch as patch
import buff_renew_patch as renewal
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE, UC_HOOK_MEM_INVALID
from unicorn.x86_const import *
from buff_renew_verify import REGISTERS

STACK=0x100000; MODEL=0x200000; BUILDINGS=0x300000; ASSETS=0x600000
SETTINGS=0x703000; COIN=0x704000; LEDGER=0x705000; WORLD=0x707000; STOP=0x708000
CLASS=0x702000; TRADE=0x70B000; LIST=0x700000; STORES=0x800000
CONTAINERS=0x900000; ENTRIES=0xA00000; EFFECTS=0xB00000; FLOWS=0xC00000
NATIVE={0x5DF5FE0,0x5B62350,0x5B62180,0x5CC9F40,0x5B4EB60,0x5B4EC90,
        0x5D83680,0x5D86F20,0x5CC8D20,0x5CC6FE0,0x5B456F0,0x5B45520,
        0x5D80640,0x5B5C600,0x5C7B420,0x5C7B400,0x5C7B620,
        renewal.PENDING_COIN_AVAILABLE}

class Restock:
    def __init__(self,base=pe.base):
        self.base=base; self.uc=Uc(UC_ARCH_X86,UC_MODE_64); self.pages=set()
        for a in range(0x100000,0xD00000,0x100000):self.uc.mem_map(a,0x10000)
        self.uc.hook_add(UC_HOOK_MEM_INVALID,self.invalid)
        self.uc.hook_add(UC_HOOK_CODE,self.hook)
        for _,r,c,_,_ in patch.HELPERS:self.write_image(r,c)
        self.write_image(patch.STRINGS,patch.STRING_DATA)
        self.write_image(patch.OFFERS,patch.OFFER_DATA)
        self.write_image(renewal.PENDING_COIN_AVAILABLE,renewal.pending_stub)
        self.write_image(0xAD29438,b'\0')
        self.native_seen=set();self.configure()

    def write_image(self,r,data):
        for p in range(r&~4095,(r+len(data)+4095)&~4095,4096):self.map_native(p)
        self.uc.mem_write(self.base+r,data)

    def map_native(self,p):
        if p in self.pages:return
        self.uc.mem_map(self.base+p,4096);self.pages.add(p)
        try:o=pe.raw(p)
        except ValueError:return
        self.uc.mem_write(self.base+p,pe.data[o:o+4096])

    def invalid(self,u,access,address,size,value,user):
        r=address-self.base
        if 0<=r<0xBB00000:
            for p in range(r&~4095,(r+size+4095)&~4095,4096):self.map_native(p)
            return True
        raise AssertionError(f'unmapped {address:x} at RIP {u.reg_read(UC_X86_REG_RIP)-self.base:x}')

    def q(self,a):return struct.unpack('<Q',self.uc.mem_read(a,8))[0]
    def i(self,a):return struct.unpack('<i',self.uc.mem_read(a,4))[0]
    def wq(self,a,v):self.uc.mem_write(a,struct.pack('<Q',v))
    def wi(self,a,v):self.uc.mem_write(a,struct.pack('<i',v))
    def wb(self,a,v):self.uc.mem_write(a,bytes([v]))
    def wf(self,a,v):self.uc.mem_write(a,struct.pack('<f',v))
    def ret(self,value=None):
        u=self.uc;s=u.reg_read(UC_X86_REG_RSP)
        assert s%16==8,(hex(u.reg_read(UC_X86_REG_RIP)-self.base),hex(s))
        if value is not None:u.reg_write(UC_X86_REG_RAX,value&0xFFFFFFFFFFFFFFFF)
        u.reg_write(UC_X86_REG_RIP,self.q(s));u.reg_write(UC_X86_REG_RSP,s+8)

    def configure(self,coin=100000,entries=None,stores=None,flows=None,mode=6,factor=1,**options):
        u=self.uc
        for a in range(0x200000,0xD00000,0x100000):u.mem_write(a,b'\0'*0x10000)
        self.mode=mode;self.factor=factor;self.options=options;self.payments=[];self.grants=[]
        self.price_returns=[];self.native_seen=set();self.old_ticks=0;self.allocations=[]
        self.names={n:i+1 for i,n in enumerate(patch.NAMES)}
        for name in options.get('missing_names',[]):self.names.pop(name,None)
        self.wq(MODEL+0x18,WORLD if options.get('world',True) else 0)
        self.wi(MODEL+0x60FC,options.get('ready_count',1))
        self.wq(SETTINGS+0x158,COIN);self.wb(COIN+0xB2,1)
        self.entries=entries if entries is not None else [(coin,coin if mode==1 else coin+1000000,0)]
        self.wq(MODEL+0x2BD8,LEDGER);self.wi(MODEL+0x2BE0,len(self.entries))
        self.wq(MODEL+0x2D18,0x706000);self.wi(MODEL+0x2D24,512)
        for k,(actual,remain,reserve) in enumerate(self.entries):
            e=LEDGER+k*0x78;self.wq(e+8,COIN);self.wi(e+0x10,actual)
            self.wi(e+0x28,remain);self.wi(e+0x2C,reserve);self.wb(e+0x74,1)
        self.resources=[ASSETS+k*0x1000 for k in range(14)]
        self.maxima=[1000]*14;self.maxima[13]=50
        for k,v in options.get('maxima',{}).items():self.maxima[k]=v
        self.wq(SETTINGS+0x108,TRADE);self.wi(SETTINGS+0x110,14);self.wi(SETTINGS+0x130,14)
        self.wi(SETTINGS+0x118,(1<<14)-1)
        for k,a in enumerate(self.resources):
            self.wq(a+0x18,k+1);self.wf(a+0xBC,self.maxima[k]);self.wq(TRADE+k*96,a)
        self.stores=stores if stores is not None else [{}]
        self.wq(MODEL+0x1858,0x70E000);self.wi(MODEL+0x1860,len(self.stores))
        for k,s in enumerate(self.stores):
            b=STORES+k*0x1000;c=CONTAINERS+k*0x1000;e=ENTRIES+k*0x2000;ctrl=b+0x900
            self.wq(0x70E000+k*16,b);self.wq(0x70E008+k*16,ctrl);self.wb(ctrl,int(s.get('valid',True)))
            self.wq(b+0x208,c);self.wq(b+0x2A8,b+0xA00);self.wb(b+0xA59,int(s.get('player',True)))
            self.wq(b+0x1B8,b+0xB00 if s.get('unfinished') else 0)
            self.wb(b+0x11,int(s.get('removed',False)));self.wb(b+0xA0,int(s.get('paused',False)))
            self.wq(b+0x1C8,b+0xB00);self.wf(b+0xB14,0 if s.get('dead') else 100)
            mask=s.get('mask',1)
            for bit,off in ((1,0x268),(2,0x288),(4,0x278)):
                if mask&bit:self.wq(b+off,b+0xC00)
            if s.get('connected',True):
                self.wq(b+0x2F8,b+0x800);self.wq(b+0x810,b+0xD00);self.wq(b+0x818,ctrl)
            self.wq(c,e);self.wi(c+0xC,64)
            if 'slots' in s:self.wi(c+0x10,s['slots']);self.wb(c+0x14,1)
            for key,value in s.get('stock',{}).items():self.add_entry(c,self.resources[key],value)
        self.flows=flows if flows is not None else [0]
        self.wq(MODEL+0x1928,LIST);self.wi(MODEL+0x1930,1 if self.flows else 0)
        self.wq(LIST,BUILDINGS);self.wq(LIST+8,BUILDINGS+0x900);self.wb(BUILDINGS+0x900,1)
        self.wq(BUILDINGS+0x2A8,BUILDINGS+0xA00);self.wb(BUILDINGS+0xA59,int(options.get('player',True)))
        self.wq(BUILDINGS+0x328,BUILDINGS+0x400);self.wq(BUILDINGS+0x400,BUILDINGS+0x500)
        self.wi(BUILDINGS+0x408,1);self.wq(BUILDINGS+0x500,EFFECTS)
        self.wq(EFFECTS+0x10,CLASS if options.get('trigger_class',True) else CLASS+1)
        self.wq(EFFECTS+0x28,FLOWS);self.wi(EFFECTS+0x30,len(self.flows))
        for k,value in enumerate(self.flows):
            data=value if isinstance(value,dict) else {'menu':value};p=FLOWS+k*0x90;obj=FLOWS+0x8000+k*0x100
            self.wb(p,data.get('mode',0));self.wi(p+4,data.get('cooldown_tag',0))
            self.wi(p+0x10,data.get('cost_count',0));self.wi(p+0x3C,data.get('free_count',0))
            self.wq(p+0x88,obj);self.wq(obj+0x18,data.get('name',15+data.get('menu',0)))
        self.wb(STOP,0xCC)

    def add_entry(self,container,asset,actual=0):
        n=self.i(container+8);start=self.q(container)
        for k in range(n):
            if self.q(start+k*0x78+8)==asset:return start+k*0x78
        e=start+n*0x78;assert n<64
        self.wq(e+8,asset);self.wi(e+0x10,actual);self.wi(e+0x28,actual);self.wb(e+0x74,1)
        self.wi(container+8,n+1);return e

    def hook(self,u,address,size,user):
        r=address-self.base;rcx=u.reg_read(UC_X86_REG_RCX);rdx=u.reg_read(UC_X86_REG_RDX)
        r8=u.reg_read(UC_X86_REG_R8);s=u.reg_read(UC_X86_REG_RSP)
        if r in NATIVE:self.native_seen.add(r)
        if r==0xBA40000:self.old_ticks+=1;self.ret();return
        if r==0x5C04F60:self.ret(int(self.options.get('ready',True)));return
        if r==0x5B8BAB0:self.ret(int(self.options.get('loading',False)));return
        if r==0x593E330:self.ret(CLASS);return
        if r==0x5B48300:self.ret(int(self.options.get('available',True)));return
        if r==0x5E880F0:self.ret(SETTINGS if self.options.get('settings',True) else 0);return
        if r==0xBA3F200:self.ret(COIN if self.options.get('coin_asset',True) else 0);return
        if r==0x143C6A0:
            assert r8==0
            chars=[]
            while True:
                c=bytes(u.mem_read(rdx+len(chars)*2,2))
                if c==b'\0\0':break
                chars.append(c)
            name=b''.join(chars).decode('utf-16-le');self.wq(rcx,self.names.get(name,0));self.ret(rcx);return
        if r==0x156A490:self.ret();return
        if r==0x591FB00:assert self.q(rcx)==0;self.ret(0);return
        if r==0x5B1D8C0:self.ret(0);return
        if r==0x5B1D7C0:self.wq(rcx,1);self.ret(rcx);return
        if r==0x5D01C00:
            u.reg_write(UC_X86_REG_XMM0,struct.unpack('<I',struct.pack('<f',self.factor))[0]);self.ret();return
        if r==0x5B4E260:self.ret(self.options.get('extra_stock',0));return
        if r in (0x169A7A0,0x169D2A0):self.ret(self.q(rcx) if r==0x169A7A0 else int(bool(self.q(rcx))));return
        if r==0x5D86A50:
            self.allocations.append((rcx,r8));self.ret(self.add_entry(rcx,r8));return
        if r==0x5B1E940:self.ret(self.mode);return
        if r in (0x5CDAA20,0x5B55A50,0x5B401C0):self.ret();return
        if r==0x1695FE0:self.wq(rcx,self.q(rdx));self.ret();return
        if r==0x8238800:self.ret();return
        if r==0x5B62350:
            assert rcx==MODEL and rdx==COIN and u.reg_read(UC_X86_REG_R9D)==0
            assert u.mem_read(s+0x28,1)==b'\1';self.payments.append(r8)
        if r==0x5B456F0:self.grants.append((self.resources.index(rdx),r8))
        if r==0x5DF60DB:self.price_returns.append(u.reg_read(UC_X86_REG_EAX))

    def execute(self,rva,args=()):
        u=self.uc;initial=[0x123400+i for i in range(len(REGISTERS))]
        for r,v in zip(REGISTERS,initial):u.reg_write(r,v)
        # Unicorn's API writes EDX without emulating the instruction's x64
        # zero-extension; reset volatile GPRs between independent ABI calls.
        for r in (UC_X86_REG_RAX,UC_X86_REG_RCX,UC_X86_REG_RDX,UC_X86_REG_R8,
                  UC_X86_REG_R9,UC_X86_REG_R10,UC_X86_REG_R11):u.reg_write(r,0)
        rsp=STACK+0xE008;self.wq(rsp,STOP);u.reg_write(UC_X86_REG_RSP,rsp)
        for r,v in [(UC_X86_REG_RCX,MODEL),*args]:u.reg_write(r,v)
        try:u.emu_start(self.base+rva,STOP,count=3000000)
        except Exception as e:raise RuntimeError(f'{e}; RIP={u.reg_read(UC_X86_REG_RIP)-self.base:x}') from e
        assert u.reg_read(UC_X86_REG_RIP)==STOP,hex(u.reg_read(UC_X86_REG_RIP)-self.base)
        assert u.reg_read(UC_X86_REG_RSP)==rsp+8
        assert [u.reg_read(r) for r in REGISTERS]==initial
        return u.reg_read(UC_X86_REG_RAX)

    def buy(self,index):return self.execute(patch.BUY,[(UC_X86_REG_EDX,index)])
    def tick(self):return self.execute(patch.MAIN)
    def stock(self,index):
        return sum(self.i(ENTRIES+k*0x2000+j*0x78+0x10) for k in range(len(self.stores))
                   for j in range(self.i(CONTAINERS+k*0x1000+8))
                   if self.q(ENTRIES+k*0x2000+j*0x78+8)==self.resources[index])
    def budget(self):return self.execute(renewal.PENDING_COIN_AVAILABLE,[(UC_X86_REG_RDX,COIN)])

def verify_helpers():
    cases=0;seen=set();records=[];groups={}
    def check(label):
        nonlocal cases
        cases+=1;groups[label]=groups.get(label,0)+1;seen.update(m.native_seen)
    for base in (pe.base,0x180000000,0x7FF600000000):
        m=Restock(base)
        for mode in (1,6):
            for index,target,expected,count in ((1,2000,2000,10),(14,100,120,3)):
                m.configure(mode=mode);m.buy(index);assert m.stock(patch.GOODS[index][0])==expected
                assert len(m.payments)==count and set(m.payments)=={50};assert m.budget()==100000-count*50
                m.buy(index);assert len(m.payments)==count;check('threshold_and_second_pass')
            # Native debit modes must share the pending prefix across successive
            # full-price purchases, including split Coin entries and reserves.
            for balance in (0,49,50,99,100,149,150,499,500):
                m.configure(coin=balance,mode=mode);m.buy(1)
                n=min(balance//50,10)
                assert len(m.payments)==n and m.stock(1)==n*200
                assert m.budget()==balance-n*50;check('funds_and_pending')
            for entries,expected in (([(30,30,0),(80,80,0)],2),
                                     ([(70,30,0),(100,100,0)],0),
                                     ([(70,70,20),(100,100,50)],2)):
                m.configure(entries=entries,mode=mode);m.buy(1)
                if mode==1:expected=min(expected,1)  # Pending first entry blocks unsafe native re-use.
                assert len(m.payments)==expected,(mode,entries,m.payments)
                assert m.stock(1)==expected*200;check('multi_entry_pending_prefix')
            for factor,fee in ((0,0),(0.5,25),(1,50),(1.5,75),(2,100)):
                m.configure(coin=10000,mode=mode,factor=factor);m.buy(14)
                assert m.stock(13)==120 and m.payments==([fee]*3 if fee else [])
                assert m.price_returns and all(x==((-fee)&0xffffffff) for x in m.price_returns)
                check('native_expense_modifier')
        # Original slot arithmetic, store category/pause routing, and complete
        # batch room, including spare room spread across different containers.
        for stores,count in (([{'slots':0}],0),([{'slots':1}],5),([{'slots':2}],10),
                             ([{'mask':2,'paused':True}],0),([{'mask':4,'paused':True}],0),
                             ([{'mask':1,'paused':True}],10),([{'mask':2}],10),([{'mask':4}],10),
                             ([{'mask':0}],0),([{'player':False}],0),([{'unfinished':True}],0),
                             ([{'removed':True}],0),([{'valid':False}],0)):
            m.configure(stores=stores);m.buy(1);assert len(m.payments)==count,(stores,m.payments)
            assert m.stock(1)==count*200;check('native_storage_eligibility_and_capacity')
        for stores,count,stock in (([{'slots':1,'stock':{1:900}}],0,900),
                                  ([{'slots':1,'stock':{1:900}},{'slots':1,'stock':{1:900}}],1,2000),
                                  ([{'slots':1,'stock':{1:950}},{'slots':1,'stock':{1:900}}],0,1850),
                                  ([{'slots':1,'stock':{0:1000}}],0,0)):
            m.configure(stores=stores);m.buy(1)
            assert m.stock(1)==stock and len(m.payments)==count,(stores,m.payments,m.stock(1))
            check('complete_batch_room')
        for unsafe in ({'connected':False},{'dead':True}):
            for stores in ([unsafe],[{},unsafe],[unsafe,{}]):
                m.configure(stores=stores);m.buy(1)
                assert not m.payments and not m.grants;check('invisible_destination_rejected_before_payment')
            # A full invisible store cannot receive the batch and is harmless.
            m.configure(stores=[{},dict(unsafe,slots=0)]);m.buy(1)
            assert m.stock(1)==2000 and len(m.payments)==10;check('full_invisible_store_not_destination')
        # Entire periodic controller: shared Wine is sold by two menus; repeated
        # buildings/flows and second periodic tick must see the first deposits.
        m.configure(flows=[0,3,0,3,4],coin=100000)
        m.tick();assert m.old_ticks==1
        assert m.stock(1)==2000 and sum(k==1 for k,_ in m.grants)==10
        assert m.stock(13)==120
        before=(len(m.payments),len(m.grants),m.budget());m.tick()
        assert (len(m.payments),len(m.grants),m.budget())==before and m.old_ticks==2
        check('main_duplicate_menus_and_second_tick')
        m.configure(flows=list(range(5)));m.tick()
        for k in range(14):assert m.stock(k)>=2*m.maxima[k]
        assert set(k for k,_ in m.grants)==set(range(14));check('all_five_original_menus')
        actual=[1000,1000,500,500,250,500,500,300,250,500,150,250,250,50]
        m.configure(flows=list(range(5)),maxima=dict(enumerate(actual)),stores=[{'slots':40}])
        m.tick()
        batch_by_resource=dict(patch.GOODS)
        for k,maximum in enumerate(actual):
            batch=batch_by_resource[k]
            assert m.stock(k)==math.ceil(2*maximum/batch)*batch,(k,m.stock(k))
        assert m.budget()==100000-50*len(m.payments)
        before=len(m.payments);m.tick();assert len(m.payments)==before
        check('actual_fourteen_asset_stack_limits')
        m.configure(ready_count=0);m.tick()
        assert m.old_ticks==1 and len(m.payments)==30;check('shop_without_sea_shrine')
        for option in ({'world':False},{'ready':False},{'loading':True},
                       {'player':False},{'available':False},{'trigger_class':False},
                       {'missing_names':patch.NAMES[14:]}):
            m.configure(**option);m.tick();assert m.old_ticks==1 and not m.payments and not m.grants
            check('main_readiness_source_and_lookup_gates')
        for flow in ({'mode':1},{'cooldown_tag':1},{'cost_count':1},{'cost_count':0,'free_count':1},{'name':9999}):
            m.configure(flows=[flow]);m.tick();assert not m.payments and not m.grants;check('flow_eligibility')
        m.configure(flows=[{'cost_count':2,'free_count':2}]);m.tick()
        assert len(m.payments)==30;check('flow_cost_minus_free_equal_zero')
        for options in ({'settings':False},{'coin_asset':False},{'world':False},
                        {'missing_names':[patch.NAMES[1]]},{'maxima':{1:0}},
                        {'maxima':{1:-1}},{'maxima':{1:float('nan')}},
                        {'maxima':{1:float('inf')}},{'maxima':{1:0x1000002}}):
            m.configure(**options);m.buy(1);assert not m.payments and not m.grants;check('resource_and_stack_boundaries')
        m.configure(extra_stock=2000);m.buy(1);assert not m.payments;check('native_extra_inventory_in_threshold')
        m.configure();m.wb(m.resources[1]+0xB2,1);m.buy(1)
        assert not m.payments;check('central_resource_rejected')
        for index in (0,1,13,14,0xffffffff):
            m.configure();result=m.execute(patch.RESOLVE,[(UC_X86_REG_EDX,index)])
            assert result==(m.resources[index] if index<14 else 0);check('resource_index')
        for corrupt in ('hole','length','nullslots','heapbitmap','gc'):
            m.configure()
            if corrupt=='hole':m.wi(SETTINGS+0x118,((1<<14)-1)&~2)
            if corrupt=='length':m.wi(SETTINGS+0x130,13)
            if corrupt=='nullslots':m.wq(SETTINGS+0x108,0)
            if corrupt=='heapbitmap':m.wq(SETTINGS+0x128,0x70D000);m.wi(0x70D000,(1<<14)-1)
            if corrupt=='gc':m.write_image(0xAD29438,b'\1')
            result=m.execute(patch.RESOLVE,[(UC_X86_REG_EDX,1)])
            assert result==(m.resources[1] if corrupt in ('heapbitmap','gc') else 0)
            m.write_image(0xAD29438,b'\0');check('resource_sparse_map_and_gc')
        records.append({'base':hex(base),'wine_target':2000,'clothing_target':100,'clothing_full_batch_result':120})
    return {'status':'passed','cases':cases,'failed':0,'aslr_bases':3,'case_groups':groups,
            'coin_removal_modes':[1,6],'helper_sha256':patch.CODE_SHA256,
            'native_instruction_paths':[hex(r) for r in sorted(seen)],'threshold_examples':records,
            'boundary':'Actual x64 helper, price, pending budget, Coin removal, stock query, capacity, routing and deposit. Engine object lookup, allocation and notifications controlled; no gameplay.'}

if __name__=='__main__':
    result=verify_helpers();(pe.ROOT/'autostock_results.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,indent=2))
