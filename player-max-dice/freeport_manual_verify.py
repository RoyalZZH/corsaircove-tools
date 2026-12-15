"""Exercise the Freeport dispatcher, real purchase helpers and event stat setter.

Runs original capacity, crew mutation, price, 5C9CA20/5CB6C70 and settlement
calculation instructions. Resource balances, lookup, tags and notifications are
controlled. Never calls into the running game or writes an installed image.
"""
import hashlib
import json
import struct

import inspect_pe as pe
import expedition_end_patch as end
import expedition_refill_patch as refill
import expedition_crew_patch as crew
import expedition_crew_verify as cv
from expedition_combined_verify import Combined, EVENT, CAPTAIN, OWNER, EVENTS, RESOURCES
from unicorn.x86_const import *


class Manual(Combined):
    def __init__(self, base=pe.base):
        super().__init__(base)
        self.manual_return = base + end.UI_START + 0x20
        page = (base + end.CREW_PLAYER_TAG) & ~0xFFF
        self.uc.mem_map(page, 0x1000)
        self.w64(base + end.CREW_PLAYER_TAG, 0xABC001)

    def configure_manual(self, event_hp=None, event_crew=None, event_supply=None,
                         tag=True, **options):
        options.setdefault('new', 4)
        options.setdefault('types', [dict(tier=0, cap=10, count=4, cost=3, balance=100)])
        self.configure_all(**options)
        self.w64(self.base + end.CREW_PLAYER_TAG, 0xABC001 if tag else 0)
        # Freeport starts its preview from ship values; explicit pairs test
        # distinct event scaling and an already modified preview as well.
        hp = event_hp or (self.i32(cv.SHIP+0xD4), self.i32(cv.SHIP+0xD8))
        count = self.i32(cv.RUNTIME)
        members = event_crew or (self.i32(cv.SHIP_DA+0xB8), count)
        supply = event_supply or (self.i32(cv.SHIP+0xE4), self.i32(cv.SHIP+0xE8))
        for offset, pair in ((0x17C,hp),(0x184,members),(0x18C,supply)):
            self.w32(EVENT+offset,pair[0]); self.w32(EVENT+offset+4,pair[1])
        self.w64(EVENT+0x828, EVENTS+0x5000)
        self.stat_before = tuple(self.i32(EVENT+off) for off in (0x180,0x188,0x190))
        self.native_setter_calls = 0
        self.initial_ship_hp = self.i32(cv.SHIP+0xD8)
        self.initial_ship_supply = self.i32(cv.SHIP+0xE8)
        self.initial_count = count
        self.runtime_before = self.q64(EVENT+0x828)
        self.state_before = self.uc.mem_read(EVENT+0x128,1)[0]
        self.before_event = bytes(self.uc.mem_read(EVENT,0xC00))

    def hook(self, machine, address, size, user):
        rva = address-self.base
        if address == self.manual_return:
            machine.emu_stop()
            return
        if rva == refill.CAVE:
            assert machine.reg_read(UC_X86_REG_RCX) == cv.MODEL
            assert machine.reg_read(UC_X86_REG_RDX) == EVENT+0xA8
            self.context(machine.reg_read(UC_X86_REG_R8))
            self.pipeline.append(('helper',machine.reg_read(UC_X86_REG_R9D)))
            return
        if rva == end.ADD_EVENT_VALUE:
            assert machine.reg_read(UC_X86_REG_RCX) == EVENT+0x150
            assert self.q64(machine.reg_read(UC_X86_REG_RDX)) == 0xABC001
            self.native_setter_calls += 1
            return
        if rva == 0x5CAA200:
            assert machine.reg_read(UC_X86_REG_RCX) == EVENT+0x150
            self.ret(self.i32(EVENT+0x188))
            return
        if rva in (0x5CA9DF0,0x5CA94B0):
            assert self.q64(machine.reg_read(UC_X86_REG_RCX)) == 0xABC001
            self.ret(0 if rva == 0x5CA9DF0 else 1)
            return
        if rva == 0x5CE55A0:
            # Resource-reference assignment of the settlement command target.
            # Amount/type calculation and queue append execute natively.
            self.ret()
            return
        if rva == 0x5AD5000:
            self.ret(cv.DATA+0xF000)
            return
        if rva == 0x37DF6F0:
            self.ret()
            return
        super().hook(machine,address,size,user)

    def run_manual(self, model=None, event=None):
        machine=self.uc;sp=cv.STACK+0xF008
        self.w64(sp,self.manual_return)
        machine.reg_write(UC_X86_REG_RSP,sp)
        for n,reg in enumerate(cv.NONVOLATILE):machine.reg_write(reg,0xA50000+n)
        before=[machine.reg_read(reg) for reg in cv.NONVOLATILE]
        machine.reg_write(UC_X86_REG_RCX,cv.MODEL if model is None else model)
        machine.reg_write(UC_X86_REG_RDX,EVENT if event is None else event)
        machine.reg_write(UC_X86_REG_MXCSR,0x1F80)
        machine.emu_start(self.base+end.CAVE,self.manual_return,count=1000000)
        assert machine.reg_read(UC_X86_REG_RIP)==self.manual_return
        assert machine.reg_read(UC_X86_REG_RSP)==sp+8
        assert [machine.reg_read(reg) for reg in cv.NONVOLATILE]==before
        assert not any(item[0]=='original'for item in self.pipeline)
        assert self.q64(EVENT+0x828)==self.runtime_before
        assert self.uc.mem_read(EVENT+0x128,1)[0]==self.state_before
        assert self.i32(cv.SHIP+0xD8)==self.initial_ship_hp
        assert self.i32(cv.SHIP+0xE8)==self.initial_ship_supply
        now=tuple(self.i32(EVENT+off) for off in (0x180,0x188,0x190))
        expected=bytearray(self.before_event)
        for off,value in zip((0x180,0x188,0x190),now):struct.pack_into('<i',expected,off,value)
        assert bytes(machine.mem_read(EVENT,0xC00))==expected
        added=self.i32(cv.RUNTIME)-self.initial_count
        assert now[1]==min(self.i32(EVENT+0x184),self.stat_before[1]+added)
        assert self.native_setter_calls==int(added>0)
        assert all(value>=0 for value in self.balances.values())
        spent={}
        for asset,amount in self.debits:spent[asset]=spent.get(asset,0)+amount
        assert all(self.start_balances[asset]-balance==spent.get(asset,0)
                   for asset,balance in self.balances.items())
        return dict(event_stats=now,added_crew=added,counts=self.counts(),
                    coin=self.balances[cv.COIN],debits=self.debits)

    def settlement(self):
        """Original 5B01A30 converts the updated preview to final target values."""
        self.w64(cv.MODEL+0x43E8,cv.MODEL+0xC000)
        self.w32(cv.MODEL+0x43F0,0);self.w32(cv.MODEL+0x43F4,16)
        machine=self.uc;sp=cv.STACK+0xF008
        before=(self.i32(cv.SHIP+0xD8),self.i32(cv.SHIP+0xE0))
        self.w64(sp,cv.STOP);machine.reg_write(UC_X86_REG_RSP,sp)
        for reg,value in ((UC_X86_REG_RCX,cv.MODEL),(UC_X86_REG_RDX,EVENT),
                          (UC_X86_REG_R8,cv.SHIP),(UC_X86_REG_R9,0)):
            machine.reg_write(reg,value)
        machine.emu_start(self.base+0x5B01A30,cv.STOP,count=1000000)
        assert machine.reg_read(UC_X86_REG_RIP)==cv.STOP
        assert self.i32(cv.MODEL+0x43F0)==2
        targets=[]
        for n,(event_off,ship_off) in enumerate(((0x17C,0xD4),(0x184,0xDC))):
            # This mirrors the publicly visible integer target; actual queue
            # generation above uses the original ratio and rounding code.
            f32=lambda value:struct.unpack('<f',struct.pack('<f',value))[0]
            ratio=f32(f32(self.i32(EVENT+event_off+4))/f32(self.i32(EVENT+event_off)))
            total=f32(f32(self.i32(cv.SHIP+ship_off))*ratio)
            target=round(f32(f32(total+total)-0.5))>>1
            command=cv.MODEL+0xC000+n*0x58
            assert self.uc.mem_read(command+0x50,1)[0]==n
            amount=struct.unpack('<f',self.uc.mem_read(command+0x54,4))[0]
            assert amount==before[n]-target
            targets.append(target)
        return targets


def verify():
    scenarios=[{},dict(coin=78,hp=251,hpmax=300,supplies=32,supplymax=46,
                      materials=(0,0,0,0)),dict(coin=0),
               dict(coin=0,materials=(0,0,0,0)),dict(coin=10),dict(factor=.5),
               dict(event_hp=(40,3),event_supply=(25,2)),dict(new=5),
               dict(new=3),dict(enemy=True),dict(hp=0),dict(event_hp=(30,0)),
               dict(event_hp=(30,31)),dict(tag=False),
               dict(types=[dict(tier=0,cap=10,count=2,cost=3,balance=100),
                           dict(tier=6,cap=5,count=0,cost=4,balance=100),
                           dict(tier=5,cap=9,count=0,cost=5,balance=100)]),
               dict(types=[dict(tier=6,cap=10,count=0,locked=True),
                           dict(tier=1,cap=10,count=2)]),
               # Original HireCrew first checks actual crew capacity. An event
               # preview loss does not authorize creating crew above that cap.
               dict(event_crew=(10,4),
                    types=[dict(tier=0,cap=10,count=10,cost=3,balance=100)]),
               dict(event_crew=(10,2),
                    types=[dict(tier=0,cap=10,count=6,cost=3,balance=100)])]
    results=[];settlements=0
    for base in (pe.base,0x180000000,0x7FF600000000):
        fixture=Manual(base)
        for index,scenario in enumerate(scenarios):
            fixture.configure_manual(**scenario)
            result=fixture.run_manual()
            if not scenario:
                assert result['event_stats']==(30,10,20)
                assert result['added_crew']==6
            if index==1:
                assert result['event_stats']==(300,4,37)
                assert result['coin']==0
            if index in (7,8,9,10,11,12):assert not fixture.debits
            if index==14:assert result['counts']==[2,5,3]
            if index==15:assert result['counts']==[0,10]
            if index==16:
                assert result['added_crew']==0 and result['event_stats'][1]==4
            if index==17:
                assert result['added_crew']==4 and result['event_stats'][1]==6
            if index in (0,1,2,4,5,6,14,15,16,17):
                result['settlement_targets']=fixture.settlement();settlements+=1
            results.append(result)
        # A second click against a full preview and full actual crew cannot
        # charge again or re-run Ended/flow selection.
        fixture.configure_manual();fixture.run_manual()
        fixture.stat_before=tuple(fixture.i32(EVENT+off) for off in (0x180,0x188,0x190))
        fixture.initial_count=fixture.i32(cv.RUNTIME)
        fixture.before_event=bytes(fixture.uc.mem_read(EVENT,0xC00))
        fixture.start_balances=fixture.balances.copy()
        fixture.native_setter_calls=0;fixture.debits=[];fixture.pipeline=[]
        fixture.run_manual()
        assert not fixture.debits and fixture.native_setter_calls==0
        results.append(dict(repeated_full_click_no_charge=True))
        for field in (EVENT+0x40,CAPTAIN+8,OWNER+0x38,cv.SHIP+0x60,cv.SHIP+0x20):
            for failure in ('null','control_null','expired'):
                fixture.configure_manual()
                if failure=='null':fixture.w64(field,0)
                elif failure=='control_null':fixture.w64(field+8,0)
                else:fixture.uc.mem_write(fixture.q64(field+8),b'\0')
                fixture.before_event=bytes(fixture.uc.mem_read(EVENT,0xC00))
                fixture.run_manual()
                assert not fixture.debits and not fixture.pipeline
                results.append(dict(weak_failure=failure,field=hex(field)))
        # Null inputs return without invoking the automatic controller.
        for kwargs in (dict(model=0),dict(event=0)):
            fixture.configure_manual();fixture.run_manual(**kwargs)
            assert not fixture.debits
            results.append(dict(null_argument=kwargs))
    return dict(status='passed',cases=len(results),settlement_cases=settlements,
                aslr_bases=3,manual_keeps_active_menu=True,
                native_event_crew_setter=True,
                respects_original_actual_crew_capacity=True,
                native_final_settlement_targets=True,
                code_sha256={name:hashlib.sha256(value).hexdigest() for name,value in (
                    ('expedition_end_refill_controller',end.CODE),
                    ('expedition_health_supply_paid_refill',refill.CODE),
                    ('expedition_highest_compatible_crew_refill',crew.CODE))},
                boundary='Actual dispatcher, refill, crew, event setter and final target calculations; controlled resources/debits/tags/notifications. Final damage consumer and in-game UI are not executed.')


if __name__=='__main__':
    result=verify()
    (pe.ROOT/'freeport_manual_results.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,indent=2))
