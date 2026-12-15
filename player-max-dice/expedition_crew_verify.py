"""Execute crew helper plus native capacity and native crew-count mutation.

Asset resolution, unlock policy, balances, debit and population/cohort
notifications are controlled fixtures. No live process or game save is used.
"""
import hashlib
import json
import struct

import inspect_pe as pe
import expedition_crew_patch as patch
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE, UC_HOOK_MEM_UNMAPPED
from unicorn.x86_const import *

STACK, MODEL, SHIP, DATA, ASSETS, CONTEXT = (
    0x100000, 0x200000, 0x300000, 0x400000, 0x500000, 0x600000)
STRUCTURE, RUNTIME, SHIP_DA = SHIP + 0x1000, SHIP + 0x2000, DATA
SETTINGS, POPULATION, REQUIRED, RECORDS = DATA+0x1000, DATA+0x2000, DATA+0x3000, DATA+0x4000
COUNTS, COIN, WORLD, WEAK, STOP = DATA+0x5000, ASSETS, DATA+0x6000, ASSETS+0x200, CONTEXT+0x8000
NONVOLATILE = [UC_X86_REG_RBX, UC_X86_REG_RBP, UC_X86_REG_RSI, UC_X86_REG_RDI,
               UC_X86_REG_R12, UC_X86_REG_R13, UC_X86_REG_R14, UC_X86_REG_R15,
               *range(UC_X86_REG_XMM6, UC_X86_REG_XMM15+1)]


class Crew:
    def __init__(self, code, base=pe.base):
        self.base = base
        self.uc = Uc(UC_ARCH_X86, UC_MODE_64)
        for address in (STACK, MODEL, SHIP, DATA, ASSETS, CONTEXT):
            self.uc.mem_map(address, 0x10000)
        self.uc.mem_map(base+patch.CAVE, 0x1000)
        self.uc.mem_write(base+patch.CAVE, code)
        self.uc.hook_add(UC_HOOK_MEM_UNMAPPED, self.unmapped)
        self.uc.hook_add(UC_HOOK_CODE, self.hook)

    def unmapped(self, uc, access, address, size, value, user):
        if self.base <= address < self.base+0xBA50000:
            page = address & ~0xFFF
            uc.mem_map(page, 0x1000)
            try:
                off = pe.raw(page-self.base)
                uc.mem_write(page, pe.data[off:off+0x1000])
            except ValueError:
                pass
            return True
        raise AssertionError(("unmapped", hex(address), hex(uc.reg_read(UC_X86_REG_RIP))))

    def w32(self, p, v): self.uc.mem_write(p, struct.pack("<I", v & 0xFFFFFFFF))
    def w64(self, p, v): self.uc.mem_write(p, struct.pack("<Q", v))
    def i32(self, p): return struct.unpack("<i", self.uc.mem_read(p, 4))[0]
    def q64(self, p): return struct.unpack("<Q", self.uc.mem_read(p, 8))[0]

    def map(self, address, entries, live, stride=24):
        """Native one-bucket hash with valid sparse slots and allocation bits."""
        slots = max(live, default=-1)+1
        self.w64(address, entries)
        self.w32(address+8, slots)
        self.w32(address+0xC, slots)
        bits = ASSETS+0x8000+(address & 0xFFF)
        self.w64(address+0x20, bits)
        self.w32(address+0x28, slots)
        self.w32(address+0x2C, max(128, slots))
        self.w32(address+0x30, -1)
        self.w32(address+0x34, slots-len(live))
        self.w32(address+0x38, live[-1] if live else -1)
        self.w32(address+0x48, 1)
        for index in live:
            word = bits+(index//32)*4
            self.w32(word, self.i32(word) | (1 << (index % 32)))
        previous = -1
        for index in live:
            self.w32(entries+stride*index+stride-8, previous)
            previous = index

    def configure(self, types=None, coin=10000, total_cap=10, **options):
        self.options = options
        self.types = types or [dict(tier=0, cap=10, count=0, cost=3, balance=100)]
        self.balances = {COIN: coin}
        self.initial_balances = {COIN: coin}
        self.debits, self.hires, self.cohorts, self.notifications = [], [], [], []
        self.aggregate = 0
        self.uc.mem_write(WEAK, b"\1\0\x64\0")
        self.w64(MODEL+0x18, WORLD)
        self.w64(SETTINGS+0x158, 0 if options.get("missing_coin") else COIN)
        self.uc.mem_write(COIN+0xB2, bytes([0 if options.get("noncentral_coin") else 1]))
        self.w32(SHIP+0xD8, options.get("health", 100))
        self.w32(SHIP+0xDC, options.get("crew_health_max", 100))
        self.w64(SHIP+0x88, STRUCTURE)
        self.w64(SHIP+0x90, WEAK)
        self.w64(STRUCTURE+0x2D8, 0 if options.get("missing_runtime") else RUNTIME)
        self.w64(RUNTIME+0xE8, SHIP)
        self.w64(RUNTIME+0xF0, WEAK)
        self.w32(SHIP_DA+0xB8, total_cap)
        self.w64(MODEL+0x3A50, MODEL+0x8000)
        self.w64(MODEL+0x3B20, MODEL+0x9000)
        self.w32(MODEL+0x3B2C, 100)
        self.w32(RUNTIME, sum(t.get("count",0) for t in self.types))
        self.w32(SHIP+0xE0, int(self.i32(SHIP+0xDC)*self.i32(RUNTIME)/total_cap) if total_cap>0 else 0)
        self.type_by_asset = {}
        live = [t.get("slot", n) for n,t in enumerate(self.types)]
        self.map(SHIP_DA+0xC0, REQUIRED, live)
        self.map(RUNTIME+8, COUNTS, list(range(len(self.types))))
        self.map(POPULATION+0x40, RECORDS, list(range(len(self.types))), 0x78)
        for n,t in enumerate(self.types):
            crew = ASSETS+0x1000+n*0x100
            material = ASSETS+0x3000+n*0x100
            self.type_by_asset[crew] = n
            self.w64(REQUIRED+24*live[n], crew)
            self.w32(REQUIRED+24*live[n]+8, t.get("cap",10))
            self.w64(COUNTS+24*n, crew)
            self.w32(COUNTS+24*n+8, t.get("count",0))
            record = RECORDS+0x78*n
            self.w64(record, crew)
            self.w32(record+8, t.get("tier",0))
            cost_entries = DATA+0x7000+n*0x100
            costs = t.get("costs", [(material,t.get("cost",3))])
            self.map(record+0x10, cost_entries, list(range(len(costs))))
            for k,(asset,cost) in enumerate(costs):
                self.w64(cost_entries+24*k, asset)
                self.uc.mem_write(cost_entries+24*k+8, struct.pack("<f", cost))
                self.balances[asset] = t.get("balances",{}).get(asset,t.get("balance",100))
                self.initial_balances[asset] = self.balances[asset]
        self.before_counts = self.counts()

    def counts(self):
        return [self.i32(COUNTS+24*n+8) for n in range(len(self.types))]

    def ret(self, value=0):
        u=self.uc
        rsp=u.reg_read(UC_X86_REG_RSP)
        assert rsp%16==8, hex(rsp)
        u.reg_write(UC_X86_REG_RAX,value)
        u.reg_write(UC_X86_REG_RIP,self.q64(rsp))
        u.reg_write(UC_X86_REG_RSP,rsp+8)

    def hook(self, u, address, size, user):
        r=address-self.base
        if address==STOP:
            u.emu_stop();return
        if r==patch.NATIVE['player']:
            assert u.reg_read(UC_X86_REG_RCX)==SHIP
            self.ret(not self.options.get('enemy'));return
        if r in (0x169A7A0,0x169D2A0):
            assert u.reg_read(UC_X86_REG_RCX)==SHIP+8
            value=0 if self.options.get('missing_asset') else (SHIP_DA if r==0x169A7A0 else 1)
            self.ret(value);return
        if r==patch.NATIVE['coin_settings']:
            self.ret(0 if self.options.get('missing_settings') else SETTINGS);return
        if r==patch.NATIVE['population_settings']:
            self.ret(0 if self.options.get('missing_population') else POPULATION);return
        if r in (patch.NATIVE['budget'],patch.NATIVE['pending']):
            assert u.reg_read(UC_X86_REG_RCX)==MODEL
            if r==patch.NATIVE['budget']:
                assert u.reg_read(UC_X86_REG_RDX)==CONTEXT
                assert u.reg_read(UC_X86_REG_R9D)==1
                asset=u.reg_read(UC_X86_REG_R8)
            else:
                asset=u.reg_read(UC_X86_REG_RDX)
            self.ret(self.balances.get(asset,0));return
        if r==0x5B2B3A0:
            assert u.reg_read(UC_X86_REG_RCX)==MODEL
            assert u.reg_read(UC_X86_REG_DL)==8
            index=self.type_by_asset[u.reg_read(UC_X86_REG_R8)]
            self.ret(not self.types[index].get('locked'));return
        if r==patch.NATIVE['hire']:
            crew=u.reg_read(UC_X86_REG_R8)
            amount=u.reg_read(UC_X86_REG_R9D)
            self.hires.append((self.type_by_asset[crew],amount))
            if self.options.get('hire_fail'):
                self.ret(0);return
            if self.options.get('partial_hire'):
                u.reg_write(UC_X86_REG_R9D,min(amount,2))
        if r==0x5CCA020:
            self.aggregate+=u.reg_read(UC_X86_REG_EDX)
            self.ret();return
        if r==0x5BB1C90:
            self.cohorts.append((u.reg_read(UC_X86_REG_R9),u.reg_read(UC_X86_REG_R8D)))
            self.ret();return
        if r==0x5B04DE0:
            assert u.reg_read(UC_X86_REG_RDX)==SHIP+0x88
            self.notifications.append(SHIP)
            self.ret();return
        if r==patch.NATIVE['debit']:
            assert u.reg_read(UC_X86_REG_RCX)==MODEL
            assert u.reg_read(UC_X86_REG_RDX)==CONTEXT
            asset=u.reg_read(UC_X86_REG_R8)
            signed=u.reg_read(UC_X86_REG_R9D)
            if signed & 0x80000000:signed-=0x100000000
            assert signed<0
            amount=-signed
            assert 0<amount<=self.balances[asset], (asset,amount,self.balances[asset])
            self.balances[asset]-=amount
            self.debits.append((asset,amount))
            self.ret(1);return
        if r==0x8238800:
            self.ret();return

    def run(self):
        u=self.uc
        rsp=STACK+0xF008
        self.w64(rsp,STOP)
        for n,reg in enumerate(NONVOLATILE):u.reg_write(reg,0x123000+n)
        before=[u.reg_read(reg) for reg in NONVOLATILE]
        u.reg_write(UC_X86_REG_RSP,rsp)
        u.reg_write(UC_X86_REG_RCX,MODEL)
        u.reg_write(UC_X86_REG_RDX,SHIP)
        u.reg_write(UC_X86_REG_R8,CONTEXT)
        u.reg_write(UC_X86_REG_MXCSR,0x1F80)
        u.emu_start(self.base+patch.CAVE,STOP,count=1000000)
        assert u.reg_read(UC_X86_REG_RIP)==STOP
        assert u.reg_read(UC_X86_REG_RSP)==rsp+8
        assert before==[u.reg_read(reg) for reg in NONVOLATILE]
        count=u.reg_read(UC_X86_REG_EAX)
        assert sum(self.counts())==self.i32(RUNTIME)
        assert sum(self.counts())-sum(self.before_counts)==count==self.aggregate
        assert all(a>=b for a,b in zip(self.counts(),self.before_counts))
        assert all(v>=0 for v in self.balances.values())
        if count:
            f32=lambda x:struct.unpack('<f',struct.pack('<f',x))[0]
            ratio=f32(f32(self.i32(RUNTIME))/f32(self.i32(SHIP_DA+0xB8)))
            amount=f32(f32(self.i32(SHIP+0xDC))*ratio)
            expected=round(f32(f32(amount+amount)-0.5))>>1
            assert self.i32(SHIP+0xE0)==expected
        return count


def verify_helper(code):
    results=[]
    def case(name,expected,**config):
        c=Crew(code,config.pop('base',pe.base));c.configure(**config)
        actual=c.run()
        assert actual==expected,(name,actual,expected,c.counts(),c.debits)
        results.append(dict(name=name,added=actual,counts=c.counts(),debits=len(c.debits)))
        return c
    case('full_native_capacity_and_hire',10)
    case('coin_partial',4,coin=49)
    case('no_coin',0,coin=9)
    case('material_partial',2,types=[dict(cap=10,cost=3,balance=8)])
    case('no_material',0,types=[dict(cap=10,cost=3,balance=2)])
    case('existing_preserved',6,types=[dict(cap=10,count=4,cost=3,balance=100)])
    case('already_full',0,types=[dict(cap=10,count=10)])
    c=case('highest_tier_first',10,total_cap=10,types=[dict(tier=0,cap=10),dict(tier=6,cap=7),dict(tier=5,cap=9)])
    assert c.counts()==[0,7,3]
    c=case('equal_tier_native_order',10,total_cap=10,types=[dict(tier=5,cap=7),dict(tier=5,cap=9)])
    assert c.counts()==[7,3]
    c=case('locked_high_tier_fallback',10,types=[dict(tier=0,cap=10),dict(tier=6,cap=10,locked=True)])
    assert c.counts()==[10,0]
    c=case('high_tier_unaffordable_fallback',10,types=[dict(tier=0,cap=10),dict(tier=6,cap=10,balance=0)])
    assert c.counts()==[10,0]
    c=case('global_capacity_after_first_type',5,total_cap=10,types=[dict(tier=0,cap=10,count=5),dict(tier=6,cap=10)])
    assert c.counts()==[5,5]
    case('sparse_required_slots',10,types=[dict(tier=6,cap=10,slot=33)])
    case('actual_hire_failure_no_payment',0,hire_fail=True)
    c=case('actual_partial_only_pays_actual',2,partial_hire=True)
    assert sum(a for p,a in c.debits if p==COIN)==20
    case('fractional_native_ceil_cost',5,types=[dict(cap=10,cost=1.5,balance=8)])
    case('fractional_native_ceil_cost_boundary',6,types=[dict(cap=10,cost=1.5,balance=9)])
    case('multiple_material_minimum',2,types=[dict(cap=10,costs=[(ASSETS+0x3000,2),(ASSETS+0x3100,3)],balances={ASSETS+0x3000:20,ASSETS+0x3100:8})])
    case('large_coin_safe_int',10,coin=0x7FFFFFFF)
    case('aslr',10,base=0x180000000)
    for option in ('enemy','missing_runtime','missing_coin','noncentral_coin','missing_settings','missing_population','missing_asset'):
        case(option,0,**{option:True})
    case('dead_ship',0,health=0)
    for cost in (float('nan'),float('inf'),-1):
        case('invalid_cost_'+str(cost),0,types=[dict(cap=10,cost=cost)])
    case('unrecognized_coin_default_rejected',0,types=[dict(cap=10,costs=[(COIN,1)])])
    case('unknown_high_tier_is_native_ordered',10,types=[dict(tier=42,cap=10)])
    c=case('coin_pending_across_types',4,coin=49,types=[dict(tier=6,cap=3),dict(tier=5,cap=10)])
    assert c.counts()==[3,1] and c.balances[COIN]==9
    c=case('native_crew_health_scaled_from_counts',4,coin=49,total_cap=250,crew_health_max=1000,types=[dict(tier=6,cap=140,count=42)])
    assert c.i32(SHIP+0xE0)==184
    return dict(kind='native_x64_crew_helper',cases=len(results),code_sha256=hashlib.sha256(code).hexdigest(),results=results,
                limitations='UObject resolution, unlock flags, balances/debit, cohort and population notifications use controlled fixtures; native capacity, crew count mutation and crew-health refresh execute original x64.')


if __name__=='__main__':
    result=verify_helper(patch.CODE)
    from pathlib import Path
    Path(__file__).with_name('expedition_crew_results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in result.items() if k!='results'},ensure_ascii=False,indent=2))
