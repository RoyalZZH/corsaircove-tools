"""Refill + native source dispatch/removal + the shared pending-Coin ledger."""
import hashlib
import json
import struct
import inspect_pe as pe
import buff_renew_patch as renewal
import expedition_refill_patch as refill
from expedition_refill_verify import Refill, MODEL, CONTEXT, ASSETS
from unicorn.x86_const import *


class NativePayment(Refill):
    def __init__(self, base):
        super().__init__(refill.CODE, base)
        self.uc.mem_map((base+renewal.PENDING_COIN_AVAILABLE)&~0xfff,0x1000)
        self.uc.mem_write(base+renewal.PENDING_COIN_AVAILABLE,renewal.pending_stub)
        self.native_seen=set()

    def configure(self, **kwargs):
        super().configure(**kwargs)
        self.entry=MODEL+0x9000
        self.w64(MODEL+0x2bd8,self.entry);self.w32(MODEL+0x2be0,1)
        self.uc.mem_write(self.entry,b'\0'*0x78)
        self.w32(self.entry+0x10,self.balances[0])
        self.w32(self.entry+0x28,self.balances[0])
        self.coin_mode=self.options.get('coin_mode',1)
        if self.coin_mode==6:
            self.w32(self.entry+0x28,self.balances[0]+1000000)
        self.w64(MODEL+0x2d18,MODEL+0xa000)
        self.w32(MODEL+0x2d20,0);self.w32(MODEL+0x2d24,16)
        self.w64(CONTEXT+0x20,CONTEXT+0x8000)
        self.w64(CONTEXT+0x28,CONTEXT+0x9000)
        self.uc.mem_write(CONTEXT+0x9000,b'\x01\0\x02\0')
        self.w64(CONTEXT+0x30,0);self.w64(CONTEXT+0x38,0)
        self.local_fraction=self.options.get('local_fraction',1)
        self.active_debit=None

    def hook(self,u,address,size,user):
        r=address-self.base
        if r in (0x5C058D0,0x5D25EC0,0x5B62350,0x5B62180,
                 0x5CC9F40,renewal.PENDING_COIN_AVAILABLE):self.native_seen.add(r)
        if r==refill.NATIVE['pending']:
            return  # Run the real shared pending-prefix helper.
        if r==0x5C058D0:
            assert u.reg_read(UC_X86_REG_RCX)==MODEL
            assert u.reg_read(UC_X86_REG_RDX)==CONTEXT
            k=(u.reg_read(UC_X86_REG_R8)-ASSETS)//0x100
            fee=-struct.unpack('<i',struct.pack('<I',u.reg_read(UC_X86_REG_R9D)))[0]
            assert 0<fee<=self.balances[k]
            self.active_debit=(k,fee)
            return
        if r==0x5D25EC0:
            assert u.reg_read(UC_X86_REG_RCX)==CONTEXT+0x20
            return
        if r==0x5C0594A:
            k,fee=self.active_debit
            if k==0:
                assert self.i32(self.entry+(0x10 if self.coin_mode==6 else 0x28))==self.balances[0]-fee
                self.balances[0]-=fee
            self.debits.append((k,fee));self.active_debit=None
            return
        if r in (0x169D2A0,0x169A7A0):
            assert u.reg_read(UC_X86_REG_RCX)==self.entry+8
            self.ret(1 if r==0x169D2A0 else ASSETS);return
        if r==0x5B4EC00:
            assert u.reg_read(UC_X86_REG_RDX)==ASSETS
            self.ret(self.i32(self.entry+0x10));return
        if r==0x5B1E940:
            self.ret(self.coin_mode);return # model's removal mode; default is 6, not asset category.
        if r in (0x5CDAA20,0x5B55A50):
            self.ret();return
        if r==0x1695FE0:
            self.w64(u.reg_read(UC_X86_REG_RCX),self.q64(u.reg_read(UC_X86_REG_RDX)))
            self.ret();return
        if r==0x5BC6980:
            assert u.reg_read(UC_X86_REG_RCX)==MODEL
            assert u.reg_read(UC_X86_REG_RDX)==CONTEXT+0x20
            k=(u.reg_read(UC_X86_REG_R8)-ASSETS)//0x100
            amount=struct.unpack('<f',struct.pack('<I',u.reg_read(UC_X86_REG_XMM3)&0xffffffff))[0]
            paid=min(int(amount*self.local_fraction),self.balances[k])
            self.balances[k]-=paid
            u.reg_write(UC_X86_REG_XMM0,struct.unpack('<I',struct.pack('<f',paid))[0])
            self.ret();return
        if r==0x5B62350:
            k=(u.reg_read(UC_X86_REG_RDX)-ASSETS)//0x100
            if k:
                fee=u.reg_read(UC_X86_REG_R8D)
                assert fee<=self.balances[k]
                self.balances[k]-=fee
                self.ret(0)
            return
        if r==0x8238800:
            self.ret(u.reg_read(UC_X86_REG_RAX));return
        super().hook(u,address,size,user)


def verify():
    cases=0;seen=set()
    for base in (pe.base,0x180000000,0x7ff600000000):
        m=NativePayment(base)
        for mode in (0,2):
            for balances in ([200,100,100,100,100],[7,12,20,25,14],[0,0,25,0,18],[0]*5):
                for fraction in (0,0.5,1):
                    for factor in (0.5,1,1.25):
                        m.configure(mode=mode,current=1,maximum=30,balances=balances,
                                    factor=factor,local_fraction=fraction)
                        m.run();cases+=1
                        assert m.i32(m.entry+0x10)==balances[0]
                        assert m.i32(m.entry+0x28)==m.balances[0]
        # A second purchase reuses the unchanged actual balance and must see the
        # pending reduction left by the preceding payment before accepting more.
        for _ in range(2):
            m.configure(mode=0,current=1,maximum=20,balances=[9,0,0,0,0])
            m.run();cases+=1
            remain=m.balances[0]
            m.w32(0x300000+0xd8,1)
            m.current=1;m.initial_balances=m.balances[:]
            m.before=bytes(m.uc.mem_read(0x300000,0x100));m.debits=[]
            m.run();cases+=1
            assert m.balances[0]<=remain
        seen|=m.native_seen
    synchronous_cases=0
    for base in (pe.base,0x180000000,0x7ff600000000):
        m=NativePayment(base)
        for mode in (0,2):
            for balances in ([200,100,100,100,100],[7,12,20,25,14],[0,0,25,0,18],[0]*5):
                for fraction in (0,0.5,1):
                    for factor in (0.5,1,1.25):
                        m.configure(mode=mode,current=1,maximum=30,balances=balances,
                                    factor=factor,local_fraction=fraction,coin_mode=6)
                        m.run();cases+=1;synchronous_cases+=1
                        assert m.i32(m.entry+0x10)==m.balances[0]
                        assert m.i32(m.entry+0x28)==balances[0]+1000000
        seen|=m.native_seen
    return {'status':'passed','cases':cases,'failed':0,'aslr_bases':3,
            'coin_removal_modes':[1,6],'synchronous_coin_cases':synchronous_cases,
            'native_instruction_paths':[hex(r) for r in sorted(seen)],
            'shared_pending_debit_recheck':True,
            'helper_sha256':{
              'expedition_health_supply_paid_refill':hashlib.sha256(refill.CODE).hexdigest(),
              'pending_coin_available_for_automatic_payments':hashlib.sha256(renewal.pending_stub).hexdigest()},
            'boundary':'Original 5C058D0,5D25EC0,5B62350 Coin branch,5B62180,5CC9F40 and shared pending helper run as instructions. Resource resolution, expense modifier lookups, weak-object APIs, Coin getter/removal-mode lookup, material container debit, bookkeeping notifications and CRT cookie check are fixtures. No game run.'}


if __name__=='__main__':
    result=verify()
    (pe.ROOT/'expedition_payment_native_results.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,indent=2))
