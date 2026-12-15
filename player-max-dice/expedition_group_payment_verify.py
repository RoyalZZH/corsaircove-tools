"""Original group detach plus actual paid refill, followed by a late hook.

Runs 5AFAA10 and 5B02FB0, including native input-reference releases. The
unrelated group-list removal/dirty-map insertion use controlled fixtures.
Purchase calculations and crew mutation are the real Combined instructions;
balances, debit, names/settings and notifications remain controlled.
"""
import hashlib
import json

import inspect_pe as pe
import expedition_end_patch as end
import expedition_crew_verify as cv
from expedition_combined_verify import Combined, EVENT, LIST, GROUP, GROUP_WEAK
from unicorn.x86_const import *


class GroupPayment(Combined):
    def hook(self, machine, address, size, user):
        rva = address-self.base
        if rva == end.GROUP:
            assert machine.reg_read(UC_X86_REG_RCX)==cv.MODEL
            assert machine.reg_read(UC_X86_REG_RDX)==GROUP_WEAK
            assert machine.reg_read(UC_X86_REG_R8)==LIST
            assert machine.reg_read(UC_X86_REG_R9)==0x123456789ABCDE01
            self.pipeline.append(('native_group',))
            return
        if rva == 0x5A97910:
            self.ret(0);return
        if rva == 0x5AD48A0:
            self.ret(GROUP+0x300);return
        if rva == 0x5AFACEF:
            self.group_return = machine.reg_read(UC_X86_REG_RAX)
        super().hook(machine,address,size,user)

    def invoke(self, index):
        machine=self.uc;sp=cv.STACK+0xF000
        site,self.original_callee=end.AUTO_SITES[index]
        self.auto_return=self.base+site+5
        machine.reg_write(UC_X86_REG_RSP,sp)
        saved={reg:0x13245000+reg for reg in cv.NONVOLATILE}
        for reg,value in saved.items():machine.reg_write(reg,value)
        machine.reg_write(UC_X86_REG_RCX,cv.MODEL)
        machine.reg_write(UC_X86_REG_RDX,GROUP_WEAK if index==2 else LIST)
        machine.reg_write(UC_X86_REG_R8,LIST if index==2 else 0xAABBCCDDEEFF1122)
        machine.reg_write(UC_X86_REG_R9,0x123456789ABCDE01)
        machine.reg_write(UC_X86_REG_MXCSR,0x1F80)
        machine.emu_start(self.base+site,self.auto_return,count=1000000)
        assert machine.reg_read(UC_X86_REG_RIP)==self.auto_return
        assert machine.reg_read(UC_X86_REG_RSP)==sp
        assert all(machine.reg_read(reg)==value for reg,value in saved.items())
        assert machine.reg_read(UC_X86_REG_RAX)==(self.group_return if index==2 else 0xABCD123487654321)


def verify_group_payments():
    cases=0
    full_crew=[dict(tier=0,cap=10,count=10,cost=3,balance=100)]
    scenarios=[{},dict(coin=2,materials=(0,0,0,0),supplies=20,types=full_crew),
               dict(coin=4,factor=.5,materials=(0,0,0,0),supplies=20,types=full_crew),
               dict(coin=78,hp=251,hpmax=300,supplies=32,supplymax=46,materials=(0,0,0,0)),
               dict(coin=0),dict(coin=0,materials=(0,0,0,0))]
    for base in (pe.base,0x180000000,0x7FF600000000):
        fixture=GroupPayment(base);baseline=Combined(base)
        for scenario in scenarios:
            for late in (0,1):
                baseline.configure_all(**scenario);expected=baseline.run_all(late)
                for match in (False,True):
                    fixture.configure_all(group_match=match,**scenario)
                    fixture.invoke(2)
                    before_late_debits=list(fixture.debits)
                    assert sum(x[0]=='helper'for x in fixture.pipeline)==(3 if match else 0)
                    assert bool(fixture.q64(EVENT+0x40)) is not match
                    assert fixture.q64(EVENT+0x30)==fixture.q64(EVENT+0x38)==0
                    fixture.invoke(late)
                    assert sum(x[0]=='helper'for x in fixture.pipeline)==3
                    if match:assert fixture.debits==before_late_debits
                    assert fixture.debits==baseline.debits
                    assert fixture.balances==baseline.balances
                    stats=(fixture.i32(cv.SHIP+0xD8),fixture.i32(cv.RUNTIME),fixture.i32(cv.SHIP+0xE8))
                    assert stats==expected['stats']
                    if scenario.get('coin')==2:
                        assert stats[0]==11 and fixture.balances[cv.COIN]==1
                    cases+=1
    return dict(status='passed',cases=cases,aslr_bases=3,
                native_group_detach_and_captain_clear=True,
                early_then_late_equals_one_grouped_purchase=True,
                partial_balance_and_modifier_rounding=True,
                four_original_arguments_and_return_preserved=True,
                helper_code_sha256=hashlib.sha256(end.CODE).hexdigest(),
                boundary='Actual group detach/captain clear and purchase helpers; group list/dirty insertion, balances/debit/settings/names/notifications controlled; no game run.')


if __name__=='__main__':
    print(json.dumps(verify_group_payments(),indent=2))
