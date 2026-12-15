"""Run both native cleanup callsites -> real purchase helpers in one native VM.

The original capacity, price and crew mutation instructions execute. Budgets,
debits, asset lookup, population/cohort notifications and original cleanup are
controlled fixtures. This complements, rather than replaces, payment-primitive
and game-runtime testing.
"""
import hashlib
import json
import struct

import inspect_pe as pe
import expedition_end_patch as end
import expedition_refill_patch as refill
import expedition_crew_patch as crew
import expedition_crew_verify as cv
import expedition_resource_patch as resources
from unicorn.x86_const import *

EVENTS = 0x700000
EVENT, CAPTAIN, OWNER, EVENT_WEAK, SHIP_WEAK, GAMEOBJECT, INVENTORY = [
    EVENTS+o for o in (0,0xD00,0xE00,0x1800,0x1810,0x2000,0x3000)]
LIST = EVENTS+0x4000
GROUP, GROUP_WEAK = EVENTS+0x5100, EVENTS+0x5200
RESOURCES = [cv.COIN, *[cv.ASSETS+0x7000+k*0x100 for k in range(1,5)]]


class Combined(cv.Crew):
    def __init__(self, base=pe.base, resolver=resources):
        super().__init__(crew.CODE, base)
        self.uc.mem_map(EVENTS,0x10000)
        self.uc.mem_map(base+0xBA40000,0x1000)
        self.uc.mem_write(base+end.CAVE,end.CODE)
        self.uc.mem_write(base+refill.CAVE,refill.CODE)
        self.uc.mem_map(base+0x5AA8000,0x2000)
        self.uc.mem_write(base+0x5AA8000,pe.data[pe.raw(0x5AA8000):pe.raw(0x5AA8000)+0x2000])
        for item in end.PATCHES:
            if item['name'].endswith(('_cleanup_call','_repeat_call','_group_detach_call')):
                self.uc.mem_write(base+item['rva'],bytes.fromhex(item['after']))
        self.resolver=resolver
        if resolver is not None:
            self.uc.mem_map(base+0xBA3F000,0x1000)
            self.uc.mem_write(base+resolver.CAVE,resolver.CODE)
            self.uc.mem_write(base+resolver.STRINGS,resolver.STRING_DATA)

    def weak(self, at, pointer, control):
        self.w64(at,pointer);self.w64(at+8,control)
        self.uc.mem_write(control,b'\1\0\x64\0')

    def configure_all(self, *, hp=10, hpmax=30, supplies=5, supplymax=20,
                      coin=1000, materials=(1000,1000,1000,1000),
                      types=None, old=4, new=5, duplicate=False, enemy=False,
                      factor=1, total_cap=10,group_match=True):
        for address in (cv.MODEL,cv.SHIP,cv.DATA,cv.ASSETS,cv.CONTEXT,EVENTS):
            self.uc.mem_write(address,bytes(0x10000))
        super().configure(types=types,coin=coin,total_cap=total_cap,enemy=enemy)
        self.factor,self.pipeline,self.notified=factor,[],[]
        self.duplicate=duplicate
        self.invocations=[]
        self.w32(cv.SHIP+0xD4,hpmax);self.w32(cv.SHIP+0xD8,hp)
        self.w32(cv.SHIP+0xE4,supplymax);self.w32(cv.SHIP+0xE8,supplies)
        self.weak(cv.SHIP+0x20,GAMEOBJECT,EVENTS+0x1820)
        self.weak(cv.SHIP+0x60,OWNER,EVENTS+0x1824)
        self.weak(cv.SHIP+0x78,INVENTORY,EVENTS+0x1828)
        self.weak(EVENT+0x40,CAPTAIN,EVENTS+0x182C)
        self.weak(CAPTAIN+8,OWNER,EVENTS+0x1830)
        self.weak(OWNER+0x38,cv.SHIP,SHIP_WEAK)
        self.weak(OWNER+0x28,GAMEOBJECT,EVENTS+0x1834)
        self.uc.mem_write(OWNER+0x6C0,bytes([3 if enemy else 2]))
        self.uc.mem_write(EVENT+0x128,bytes([new]))
        self.weak(LIST,EVENT,EVENT_WEAK)
        self.weak(GROUP_WEAK,GROUP,EVENTS+0x1840)
        self.weak(GROUP,CAPTAIN if group_match else OWNER,EVENTS+0x1844)
        self.weak(EVENT+0x30,GROUP,EVENTS+0x1840)
        self.group_match=group_match
        self.uc.mem_write(LIST+16,bytes([old]))
        if duplicate:
            self.weak(LIST+24,EVENT,EVENT_WEAK)
            self.uc.mem_write(LIST+40,bytes([old]))
        # Native Ended supplies the weak pair directly. An empty/poisoned
        # old notification list must have no bearing on purchase eligibility.
        self.w64(cv.MODEL+0x820,0);self.w32(cv.MODEL+0x828,0)
        for k,asset in enumerate(RESOURCES):
            self.uc.mem_write(asset+0xB2,bytes([k==0]))
            if k:self.balances[asset]=materials[k-1]
            self.w64(asset+0x18,100+k)
        self.map(cv.SETTINGS+0x108,cv.DATA+0x8000,list(range(4)),96)
        for k,asset in enumerate(RESOURCES[1:]):
            self.w64(cv.DATA+0x8000+96*k,asset)
        self.start_balances=self.balances.copy()
        self.start_stats=(hp,self.i32(cv.RUNTIME),supplies)
        self.expected_refill=new==5 and not enemy and hp>0 and hpmax>0
        self.initial_controls=bytes(self.uc.mem_read(EVENTS+0x1800,0x40))
        self.initial_inventory=bytes(self.uc.mem_read(INVENTORY,0x100))

    def context(self,p):
        assert cv.STACK<=p<cv.STACK+0x10000
        assert self.q64(p)==self.q64(p+8)==0
        assert self.q64(p+0x20)==INVENTORY
        assert self.q64(p+0x28)==EVENTS+0x1828
        assert self.q64(p+0x30)==self.q64(p+0x38)==0

    def hook(self,u,address,size,user):
        r=address-self.base
        if address==getattr(self,'auto_return',None):
            u.emu_stop();return
        if r==end.CAVE:
            return
        if r in (refill.CAVE,crew.CAVE):
            assert u.reg_read(UC_X86_REG_RCX)==cv.MODEL
            assert u.reg_read(UC_X86_REG_RDX)==cv.SHIP
            self.context(u.reg_read(UC_X86_REG_R8))
            mode=u.reg_read(UC_X86_REG_R9D) if r==refill.CAVE else 1
            self.pipeline.append(('helper',mode))
            return
        if r==end.PLAYER:
            # Execute the actual native owner predicate, including its call.
            return
        if r==end.NOTIFY:
            assert u.reg_read(UC_X86_REG_RCX)==cv.MODEL
            assert u.reg_read(UC_X86_REG_RDX)==OWNER+0x38
            self.notified.append(u.reg_read(UC_X86_REG_R8D))
            self.ret();return
        if r in (end.CLEANUP,end.REPEAT,end.GROUP):
            assert u.reg_read(UC_X86_REG_RCX)==cv.MODEL
            assert u.reg_read(UC_X86_REG_RDX)==(GROUP_WEAK if r==end.GROUP else LIST)
            assert u.reg_read(UC_X86_REG_R8)==(LIST if r==end.GROUP else 0xAABBCCDDEEFF1122)
            assert u.reg_read(UC_X86_REG_R9)==0x123456789ABCDE01
            assert r==self.original_callee
            self.pipeline.append(('original',r))
            self.ret(0xABCD123487654321);return
        if r==refill.NATIVE['resource'] and self.resolver is None:
            k=u.reg_read(UC_X86_REG_EDX)
            assert u.reg_read(UC_X86_REG_RCX)==cv.MODEL
            self.ret(RESOURCES[k]);return
        if self.resolver is not None and r==self.resolver.NATIVE['fname_find']:
            out=u.reg_read(UC_X86_REG_RCX)
            address=u.reg_read(UC_X86_REG_RDX)
            name=bytes(u.mem_read(address,96)).decode('utf-16le').split('\0')[0]
            assert u.reg_read(UC_X86_REG_R8D)==0
            self.w64(out,101+self.resolver.NAMES.index(name))
            self.ret(out);return
        if r in (refill.NATIVE['pending'],refill.NATIVE['budget']):
            assert u.reg_read(UC_X86_REG_RCX)==cv.MODEL
            if r==refill.NATIVE['budget']:
                self.context(u.reg_read(UC_X86_REG_RDX))
                assert u.reg_read(UC_X86_REG_R9D)==1
                asset=u.reg_read(UC_X86_REG_R8)
            else:asset=u.reg_read(UC_X86_REG_RDX)
            self.ret(self.balances.get(asset,0));return
        if r==refill.NATIVE['debit']:
            assert u.reg_read(UC_X86_REG_RCX)==cv.MODEL
            self.context(u.reg_read(UC_X86_REG_RDX))
            asset=u.reg_read(UC_X86_REG_R8)
            amount=-struct.unpack('<i',struct.pack('<I',u.reg_read(UC_X86_REG_R9D)))[0]
            assert 0<amount<=self.balances.get(asset,0),(asset,amount,self.balances)
            self.balances[asset]-=amount;self.debits.append((asset,amount))
            self.ret(1);return
        if r==refill.NATIVE['price']:
            assert u.reg_read(UC_X86_REG_RDX)==cv.MODEL
            self.context(u.reg_read(UC_X86_REG_R8))
            return
        if r==0x5B1D8C0:self.ret(1);return
        if r==0x5B1D7C0:
            out=u.reg_read(UC_X86_REG_RCX);self.w64(out,cv.COIN);self.ret(out);return
        if r==0x5D01C00:
            u.reg_write(UC_X86_REG_XMM0,struct.unpack('<I',struct.pack('<f',self.factor))[0])
            self.ret();return
        super().hook(u,address,size,user)

    def run_all(self,site_index=0):
        u=self.uc;sp=cv.STACK+0xF000
        site,self.original_callee=end.AUTO_SITES[site_index]
        self.auto_return=self.base+site+5
        for attempt in range(2 if self.duplicate else 1):
            first_debits=list(self.debits)
            u.reg_write(UC_X86_REG_RSP,sp)
            for n,r in enumerate(cv.NONVOLATILE):u.reg_write(r,0xDD000+n)
            before=[u.reg_read(r)for r in cv.NONVOLATILE]
            u.reg_write(UC_X86_REG_RCX,cv.MODEL)
            u.reg_write(UC_X86_REG_RDX,GROUP_WEAK if self.original_callee==end.GROUP else LIST)
            u.reg_write(UC_X86_REG_R8,LIST if self.original_callee==end.GROUP else 0xAABBCCDDEEFF1122)
            u.reg_write(UC_X86_REG_R9,0x123456789ABCDE01)
            u.reg_write(UC_X86_REG_MXCSR,0x1F80)
            u.emu_start(self.base+site,self.auto_return,count=1000000)
            assert u.reg_read(UC_X86_REG_RIP)==self.auto_return
            assert u.reg_read(UC_X86_REG_RSP)==sp
            assert u.reg_read(UC_X86_REG_RAX)==0xABCD123487654321
            assert [u.reg_read(r)for r in cv.NONVOLATILE]==before
            self.invocations.append(self.original_callee)
            if attempt:assert self.debits==first_debits
        expected=[]
        for callee in self.invocations:
            expected+=([('helper',0),('helper',1),('helper',2)]if self.expected_refill else [])+[('original',callee)]
        assert self.pipeline==expected
        assert sum(self.counts())==self.i32(cv.RUNTIME)
        assert self.i32(cv.RUNTIME)<=self.i32(cv.SHIP_DA+0xB8)
        final=(self.i32(cv.SHIP+0xD8),self.i32(cv.RUNTIME),self.i32(cv.SHIP+0xE8))
        for v,start,cap in zip(final,self.start_stats,(self.i32(cv.SHIP+0xD4),self.i32(cv.SHIP_DA+0xB8),self.i32(cv.SHIP+0xE4))):
            assert start<=v<=cap
        spent={}
        for asset,amount in self.debits:spent[asset]=spent.get(asset,0)+amount
        assert all(self.start_balances[a]-self.balances[a]==spent.get(a,0) and self.balances[a]>=0 for a in self.balances)
        assert self.notified==[n for n,(a,b)in enumerate(zip(final,self.start_stats))if a>b]
        assert bytes(u.mem_read(EVENTS+0x1800,0x40))==self.initial_controls
        assert bytes(u.mem_read(INVENTORY,0x100))==self.initial_inventory
        return dict(stats=final,coin=self.balances[cv.COIN],debits=self.debits)


def verify_combined(resolver=resources):
    cases=[{},dict(duplicate=True),dict(coin=0,materials=(0,0,0,0)),
           dict(coin=1,materials=(0,0,0,0)),dict(coin=29,materials=(0,0,0,0)),
           dict(coin=30,materials=(0,0,0,0)),dict(coin=79,materials=(0,0,0,0)),
           dict(coin=80,materials=(0,0,0,0)),dict(coin=0),dict(factor=.5),
           dict(factor=2),dict(new=0),dict(new=4),dict(new=7),dict(enemy=True),
           dict(hp=0),dict(hp=30,supplies=20,types=[dict(tier=0,cap=10,count=10,cost=3,balance=100)]),
           dict(types=[dict(tier=0,cap=4,count=1,cost=3,balance=100),dict(tier=0,cap=6,count=0,cost=5,balance=100)])]
    results=[]
    for base in (pe.base,0x180000000,0x7FF600000000):
        f=Combined(base,resolver)
        for site in range(3):
            for case in cases:
                f.configure_all(**case);result=f.run_all(site)
                if not case:assert result['stats']==(30,10,20)
                results.append(result)
    from expedition_group_payment_verify import verify_group_payments
    group_report=verify_group_payments()
    return dict(cases=len(results)+group_report['cases'],status='passed',aslr_bases=3,
                direct_call_cases=len(results),native_group_payment_cases=group_report['cases'],
                native_group_detach_before_late_call=True,
                partial_group_purchase_not_repeated=True,
                actual_end_refill_crew_helpers=True,actual_capacity_price_and_crew_mutation=True,
                actual_resource_resolver=resolver is not None,
                original_arguments_and_return_preserved=True,
                state_change_queue_empty=True,
                helper_code_sha256={
                    'expedition_end_refill_controller':hashlib.sha256(end.CODE).hexdigest(),
                    'expedition_health_supply_paid_refill':hashlib.sha256(refill.CODE).hexdigest(),
                    'expedition_highest_compatible_crew_refill':hashlib.sha256(crew.CODE).hexdigest(),
                    **({'expedition_payment_asset_resolver':hashlib.sha256(resolver.CODE).hexdigest(),
                        'expedition_payment_asset_names':hashlib.sha256(resolver.STRING_DATA).hexdigest()}
                       if resolver is not None else {})},
                boundary='Actual native cleanup call instructions and purchase helpers; budget/debit, FName/settings lookup, notifications and original cleanup callees are controlled; no game run.')


if __name__=='__main__':
    result=verify_combined()
    (pe.ROOT/'expedition_combined_results.json').write_text(json.dumps(result,indent=2)+'\n','utf-8')
    print(json.dumps(result,indent=2))
