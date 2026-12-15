"""Isolated tests entering through both patched native Ended cleanup calls.

The new wrapper and original player-ship predicate execute as x64. Purchase
helpers, notifications and the original cleanup callees are controlled calls.
This checks lifecycle gating, ordering, weak-reference handling and ABI, not
the purchase calculations or in-game StateTree assets.
"""
import itertools
import json
import struct

import inspect_pe as pe
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn.x86_const import *

STACK, MODEL, OBJECTS, LIST, STOP = 0x100000, 0x200000, 0x300000, 0x400000, 0x500000
NONVOLATILE = [UC_X86_REG_RBX, UC_X86_REG_RBP, UC_X86_REG_RSI,
               UC_X86_REG_RDI, UC_X86_REG_R12, UC_X86_REG_R13,
               UC_X86_REG_R14, UC_X86_REG_R15,
               *range(UC_X86_REG_XMM6, UC_X86_REG_XMM15 + 1)]


class Completion:
    def __init__(self, code, base=pe.base):
        import expedition_end_patch as patch
        self.patch, self.base = patch, base
        self.uc = Uc(UC_ARCH_X86, UC_MODE_64)
        for a in (STACK, MODEL, OBJECTS, LIST, STOP):
            self.uc.mem_map(a, 0x10000)
        for rva in (0x5C4B000, 0x5C1E000):
            self.uc.mem_map(base + rva, 0x1000)
            self.uc.mem_write(base + rva, pe.data[pe.raw(rva):pe.raw(rva)+0x1000])
        for rva in (0x5AA8000, 0x5C36000, 0x5ACA000, 0x5AE2000, 0x5AFA000):
            self.uc.mem_map(base + rva, 0x2000)
        self.uc.mem_map(base + 0xBA40000, 0x2000)
        self.uc.mem_write(base + patch.CAVE, code)
        for item in patch.PATCHES:
            if item['name'].endswith(('_cleanup_call', '_repeat_call', '_group_detach_call')):
                self.uc.mem_write(base + item['rva'], bytes.fromhex(item['after']))
        self.uc.hook_add(UC_HOOK_CODE, self.hook)

    def q(self, at, value=None):
        if value is not None:
            self.uc.mem_write(at, struct.pack('<Q', value))
        return struct.unpack('<Q', self.uc.mem_read(at, 8))[0]

    def d(self, at, value=None):
        if value is not None:
            self.uc.mem_write(at, struct.pack('<i', value))
        return struct.unpack('<i', self.uc.mem_read(at, 4))[0]

    def b(self, at, value=None):
        if value is not None:
            self.uc.mem_write(at, bytes([value]))
        return self.uc.mem_read(at, 1)[0]

    def weak(self, at, target, ctrl):
        self.q(at, target)
        self.q(at + 8, ctrl)
        self.uc.mem_write(ctrl, b'\x01\x00\x20\x00')

    def configure(self, rows, **options):
        self.uc.mem_write(MODEL, bytes(0x10000))
        self.uc.mem_write(OBJECTS, bytes(0x10000))
        self.uc.mem_write(LIST, bytes(0x10000))
        self.rows, self.options, self.calls = rows, options, []
        self.events, self.ships, self.contexts, self.ship_weaks = {}, {}, {}, {}
        for index, row in enumerate(rows):
            ident = row.get('id', index)
            obj = OBJECTS + ident * 0x3000
            event, captain, owner, ship, gameobject = [obj + o for o in (0, 0xD00, 0xE00, 0x1600, 0x2300)]
            controls = obj + 0x2800
            if ident not in self.events:
                self.events[ident], self.ships[ident] = event, ship
                self.ship_weaks[ship] = owner + 0x38
                self.weak(event + 0x40, captain, controls + 4)
                self.weak(captain + 8, owner, controls + 8)
                self.weak(owner + 0x38, ship, controls + 12)
                self.weak(ship + 0x60, owner, controls + 16)
                self.weak(ship + 0x20, gameobject, controls + 20)
                self.weak(owner + 0x28, gameobject, controls + 24)
                self.weak(ship + 0x88, gameobject, controls + 28)
                self.weak(ship + 0x78, obj + 0x2500, controls + 32)
                self.b(owner + 0x6C0, 2 if row.get('player', True) else 3)
                self.b(event + 0x128, row.get('new', 5))
                self.d(ship + 0xD4, row.get('maximum', 100))
                self.d(ship + 0xD8, row.get('hp', 50))
                # Optional resource-context details are populated by the
                # implementation-specific fixture below when required.
                self.contexts[ship] = (event, captain, owner, gameobject)
            self.weak(LIST + index * 16, event, controls)
            group=obj+0x2A00
            self.weak(LIST+0x800+index*16,group,controls+36)
            self.weak(group,captain if row.get('group_match',True) else obj+0x2C00,controls+40)
            broken = row.get('broken')
            weak_fields = {'event': LIST + index*16, 'captain': event+0x40,
                           'captain_context': captain+8, 'ship': owner+0x38,
                           'owner': ship+0x60, 'gameobject': ship+0x20,
                           'inventory': ship+0x78,'group':LIST+0x800+index*16,
                           'group_captain':group}
            if broken:
                name, mode = broken.split(':')
                field = weak_fields[name]
                if mode == 'null': self.q(field, 0)
                elif mode == 'control_null': self.q(field+8, 0)
                elif mode == 'expired': self.b(self.q(field+8), 0)
                else: raise AssertionError(mode)
        # Poison the obsolete state-change list. Native cleanup calls supply
        # the live event weak pair directly and must never consult this list.
        self.q(MODEL + 0x820, 0xDEADBEEF)
        self.d(MODEL + 0x828, -1)
        self.before_controls = bytes(self.uc.mem_read(OBJECTS, 0x10000))
        return self

    def finish_call(self, result=0):
        uc = self.uc
        rsp = uc.reg_read(UC_X86_REG_RSP)
        assert rsp % 16 == 8
        uc.reg_write(UC_X86_REG_RIP, self.q(rsp))
        uc.reg_write(UC_X86_REG_RSP, rsp + 8)
        for reg in (UC_X86_REG_RCX, UC_X86_REG_RDX, UC_X86_REG_R8,
                    UC_X86_REG_R9, UC_X86_REG_R10, UC_X86_REG_R11):
            uc.reg_write(reg, 0xEEEE0000 + reg)
        uc.reg_write(UC_X86_REG_RAX, result & 0xFFFFFFFFFFFFFFFF)

    def hook(self, uc, address, size, user):
        p, rva = self.patch, address-self.base
        if address == STOP or address == getattr(self,'stop',None):
            uc.emu_stop()
        elif rva in (p.REPAIR, p.CREW):
            assert uc.reg_read(UC_X86_REG_RCX) == MODEL
            ship = uc.reg_read(UC_X86_REG_RDX)
            assert ship in self.contexts
            ctx = uc.reg_read(UC_X86_REG_R8)
            assert STACK <= ctx < STACK+0x10000
            inventory, control = self.q(ship+0x78), self.q(ship+0x80)
            live = inventory and control and self.b(control)&1
            assert self.q(ctx+0x20) == (inventory if live else 0)
            assert self.q(ctx+0x28) == (control if live else 0)
            assert self.q(ctx) == self.q(ctx+8) == 0
            assert self.q(ctx+0x30) == self.q(ctx+0x38) == 0
            mode = uc.reg_read(UC_X86_REG_R9) if rva == p.REPAIR else 1
            assert mode in (0, 1, 2)
            self.calls.append(('refill', ship, mode))
            self.finish_call(self.options.get('results', (1, 1, 1))[mode])
        elif rva == p.NOTIFY:
            assert uc.reg_read(UC_X86_REG_RCX) == MODEL
            weak = uc.reg_read(UC_X86_REG_RDX)
            ship = self.q(weak)
            assert weak == self.ship_weaks[ship]
            assert self.b(self.q(weak+8)) & 1
            self.calls.append(('notify', ship, uc.reg_read(UC_X86_REG_R8)))
            self.finish_call()
        elif rva in (p.CLEANUP,p.REPEAT,p.GROUP):
            assert uc.reg_read(UC_X86_REG_RCX) == self.model_argument
            assert uc.reg_read(UC_X86_REG_RDX) == self.weak_argument
            assert uc.reg_read(UC_X86_REG_R8) == self.r8_argument
            assert uc.reg_read(UC_X86_REG_R9) == self.r9_argument
            assert rva == self.original_callee
            self.calls.append(('original',rva,self.weak_argument))
            if self.options.get('clear_after_cleanup'):
                # Original 5AE20C0 clears event+40/48; the repeat callback
                # enters native repetition logic. Lifecycle-specific native
                # integration is tested separately from this ABI fixture.
                event=self.q(self.event_argument)
                if event:self.q(event+0x40,0);self.q(event+0x48,0)
            self.finish_call(0xFEDCBA9876543210)

    def run(self,site_index=0,model=MODEL):
        uc = self.uc
        site,self.original_callee=self.patch.AUTO_SITES[site_index]
        self.stop=self.base+site+5
        self.model_argument=model
        for index,row in enumerate(self.rows):
            rsp=STACK+0xF000
            uc.reg_write(UC_X86_REG_RSP,rsp)
            saved={reg:0x1122334455660000+reg for reg in NONVOLATILE}
            for reg,value in saved.items():uc.reg_write(reg,value)
            self.event_argument=LIST+index*16
            self.weak_argument=LIST+0x800+index*16 if self.original_callee==self.patch.GROUP else self.event_argument
            self.r8_argument=self.event_argument if self.original_callee==self.patch.GROUP else 0xFACE123456789ABC
            self.r9_argument=0xF1E2D3C4B5A69701
            uc.reg_write(UC_X86_REG_RCX,model)
            uc.reg_write(UC_X86_REG_RDX,self.weak_argument)
            uc.reg_write(UC_X86_REG_R8,self.r8_argument)
            uc.reg_write(UC_X86_REG_R9,self.r9_argument)
            uc.emu_start(self.base+site,self.stop,count=200000)
            assert uc.reg_read(UC_X86_REG_RIP)==self.stop
            assert uc.reg_read(UC_X86_REG_RSP)==rsp
            assert uc.reg_read(UC_X86_REG_RAX)==0xFEDCBA9876543210
            for reg,value in saved.items():assert uc.reg_read(reg)==value,reg
            assert self.calls[-1]==('original',self.original_callee,self.weak_argument)
        assert sum(c[0]=='original' for c in self.calls)==len(self.rows)
        # The wrapper owns no global state and must not mark native event,
        # ship, or weak-control records as a side effect of deduplication.
        if not self.options.get('clear_after_cleanup'):
            assert bytes(uc.mem_read(OBJECTS, 0x10000)) == self.before_controls
        return self.calls


def verify_helper(code):
    passed = 0
    for base in (pe.base, 0x180000000, 0x7FF600000000):
        fixture = Completion(code, base)
        for site,new,player,alive in itertools.product(range(3),range(8),(False,True),(False,True)):
            row = dict(new=new,player=player,hp=50 if alive else 0)
            calls = fixture.configure([row]).run(site)
            expected = new == 5 and player and alive
            assert sum(c[0]=='refill' for c in calls) == (3 if expected else 0), row
            if expected:
                assert [(c[0], c[2]) for c in calls[:-1]] == [
                    ('refill', 0), ('notify', 0), ('refill', 1),
                    ('notify', 1), ('refill', 2), ('notify', 2)]
            passed += 1
        for site,name,mode in itertools.product(range(3),('event','captain','captain_context','ship','owner','gameobject'),('null','control_null','expired')):
            calls=fixture.configure([dict(broken=name+':'+mode)]).run(site)
            assert len(calls)==1 and calls[0][0]=='original'
            passed += 1
        for site in range(3):
            calls=fixture.configure([dict(id=0),dict(id=0)],clear_after_cleanup=True).run(site)
            assert sum(c[0]=='refill' for c in calls)==3
            calls=fixture.configure([dict(id=0),dict(id=1)]).run(site)
            assert sum(c[0]=='refill' for c in calls)==6
            assert len(fixture.configure([{}]).run(site,model=0))==1
            passed += 3
        for name,mode in itertools.product(('group','group_captain'),('null','control_null','expired')):
            calls=fixture.configure([dict(broken=name+':'+mode)]).run(2)
            assert len(calls)==1 and calls[0][0]=='original'
            passed+=1
        calls=fixture.configure([dict(group_match=False)]).run(2)
        assert len(calls)==1 and calls[0][0]=='original'
        fixture.calls=[]
        assert sum(c[0]=='refill'for c in fixture.run(0))==3
        passed+=1
        for maximum in (0,-1):
            assert len(fixture.configure([dict(maximum=maximum)]).run())==1
            passed += 1
        for mode in ('null', 'control_null', 'expired'):
            calls = fixture.configure([dict(broken='inventory:'+mode)]).run()
            assert sum(c[0]=='refill' for c in calls) == 3
            passed += 1
        for results in ((0, 0, 0), (0, 1, 0), (1, 0, 2), (-1, -1, -1)):
            calls = fixture.configure([{}], results=results).run()
            assert [c[2] for c in calls if c[0]=='notify'] == [i for i,v in enumerate(results) if v>0]
            passed += 1
    return {'passed': passed, 'aslr_bases': 3, 'native_player_predicate': True,
            'native_call_sites': [hex(site)for site,_ in fixture.patch.AUTO_SITES],
            'original_arguments_and_64_bit_return_preserved':True,
            'scope': 'actual native call instructions and shared dispatcher; purchase, notification and original cleanup behavior controlled',
            'in_game_tested': False}


if __name__ == '__main__':
    import expedition_end_patch as patch
    result = verify_helper(patch.CODE)
    print(json.dumps(result, ensure_ascii=False, indent=2))
