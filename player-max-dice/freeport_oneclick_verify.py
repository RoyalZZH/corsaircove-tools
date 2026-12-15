"""Instruction-level UI insertion/click tests; no game or live process access."""
import struct
import inspect_pe as pe
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn.x86_const import *


def verify_helper(code, refill_rva):
    import freeport_oneclick_patch as p
    cases = 0
    native_calls = set()
    for base in (pe.base, 0x180000000):
        uc = Uc(UC_ARCH_X86, UC_MODE_64)
        pages = set()

        def mapped(addr, size=0x1000):
            for page in range(addr & ~0xfff, (addr+size+0xfff)&~0xfff, 0x1000):
                if page not in pages:
                    uc.mem_map(page, 0x1000)
                    pages.add(page)

        mapped(base+p.CAVE, 0x700)
        uc.mem_write(base+p.CAVE, code)
        uc.mem_write(base+p.DATA, p.TEXT_DATA)
        for rva in p.NATIVE.values():
            mapped(base+rva)
            uc.mem_write(base+rva, b'\xc3')
        # Execute the original handle validity and explicit-choice resolver.
        for start, length in ((0x5E11000,0x2000),(0x5E19000,0x1000),
                              (0x17CA000,0x1000),(0x4745000,0x1000)):
            mapped(base+start,length)
            uc.mem_write(base+start,pe.data[pe.raw(start):pe.raw(start)+length])
        mapped(base+0xAD29438)
        mapped(base+refill_rva)
        uc.mem_write(base+refill_rva,b'\xc3')
        mapped(0x100000,0x10000)
        mapped(0x200000,0x200000)
        mapped(0x700000)
        uc.mem_write(0x700000,b'\xc3')
        uc.mem_write(0x700100,b'\xc3')
        uc.mem_write(0x700200,b'\xc3')
        uc.mem_write(0x700300,b'\xc3')
        for rva in (0x12A8D00,0x12FA1F0):
            mapped(base+rva)
            uc.mem_write(base+rva,b'\xc3')
        event, entry, weak = 0x210000, 0x220000, 0x221000
        runtime, vtable, asset_array = event+0x828, 0x222000, 0x230000
        explicit, handles, assets = 0x240000, 0x250000, 0x260000
        handler, world, model = 0x270000, 0x280000, 0x290000
        empty_text, text_vtable = 0x2A0000, 0x2A1000
        calls, config = [], {}
        allocator = [0x300000]
        counts = {'constructed': 0, 'released': 0, 'texts': 0, 'refills': 0,
                  'continue_destroyed':0, 'continued':0}

        def write(addr, fmt, *values):
            uc.mem_write(addr,struct.pack(fmt,*values))

        def read(addr, fmt):
            return struct.unpack(fmt,bytes(uc.mem_read(addr,struct.calcsize(fmt))))[0]

        def hook(uc,address,size,user):
            kind = next((k for k,v in p.NATIVE.items() if address==base+v),None)
            if kind in ('valid','choice','delegate_copy'):
                native_calls.add(kind)
                return
            if address==0x700000: kind='world'
            if address==0x700100: kind='release'
            if address==0x700200: kind='delegate_destroy'
            if address==0x700300: kind='continue'
            if address==base+0x12A8D00: kind='delegate_resize'
            if address==base+0x12FA1F0: kind='free'
            if address==base+refill_rva: kind='refill'
            if not kind: return
            assert uc.reg_read(UC_X86_REG_RSP)%16==8,(kind,'alignment')
            calls.append(kind)
            rcx,rdx,r8,r9=(uc.reg_read(r) for r in (UC_X86_REG_RCX,
                UC_X86_REG_RDX,UC_X86_REG_R8,UC_X86_REG_R9))
            rsp=uc.reg_read(UC_X86_REG_RSP)
            result=0
            if kind=='runtime':
                assert rcx==handler
                result=0 if config.get('null_runtime') else runtime
            elif kind=='reserve':
                assert (rcx,rdx) in ((0x110,8),(12,4))
                oldnum=read(rsp+0x28,'<I'); maxaddr=read(rsp+0x30,'<Q')
                oldptr=read(r9,'<Q')
                assert maxaddr==r9+12
                assert r8==oldnum+1
                newptr=allocator[0]
                allocator[0]+=(r8*rcx+0xff)&~0xff
                if oldnum:
                    uc.mem_write(newptr,bytes(uc.mem_read(oldptr,oldnum*rcx)))
                write(r9,'<Q',newptr); write(maxaddr,'<I',r8)
            elif kind=='construct':
                counts['constructed']+=1
                uc.mem_write(rcx,b'\0'*0x110)
                write(rcx+8,'<Q',empty_text)
                write(rcx+0x18,'<Q',empty_text)
                write(rcx+0x84,'<I',1)
                result=rcx
            elif kind=='release':
                assert rcx==empty_text
                counts['released']+=1
            elif kind=='text':
                expected=p.TITLE if rdx==base+p.TITLE_RVA else p.DESCRIPTION
                length=(len(expected)+1)*2
                text=bytes(uc.mem_read(rdx,length)).decode('utf-16-le')
                assert text==expected+'\0'
                counts['texts']+=1
                # Distinct held text pointers model proper new ownership.
                write(rcx,'<QI',0x2B0000+counts['texts']*0x100,0)
                result=rcx
            elif kind=='world':
                assert rcx==entry
                result=0 if config.get('no_world') else world
            elif kind=='model':
                assert rcx==world
                result=0 if config.get('no_model') else model
            elif kind=='refill':
                assert (rcx,rdx)==(model,event)
                counts['refills']+=1
            elif kind=='delegate_destroy':
                assert rcx==0x2C0000 and rdx==0
                counts['continue_destroyed']+=1
            elif kind=='delegate_resize':
                assert rcx==entry+0x58 and (rdx,r8,r9)==(0,0,16)
                write(rcx,'<Q',0)
            elif kind=='continue':
                counts['continued']+=1
            elif kind=='free':
                raise AssertionError('Unexpected free after resize-zero fixture')
            else:
                raise AssertionError(kind)
            for reg in (UC_X86_REG_RCX,UC_X86_REG_RDX,UC_X86_REG_R8,
                        UC_X86_REG_R9,UC_X86_REG_R10,UC_X86_REG_R11):
                uc.reg_write(reg,0x1122334455667788)
            for reg in (UC_X86_REG_XMM0,UC_X86_REG_XMM1,UC_X86_REG_XMM2,
                        UC_X86_REG_XMM3,UC_X86_REG_XMM4,UC_X86_REG_XMM5):
                uc.reg_write(reg,0xAABBCCDDEEFF00112233445566778899)
            uc.reg_write(UC_X86_REG_RAX,result)
        uc.hook_add(UC_HOOK_CODE,hook)

        def reset(new_config=None, n=0, capacity=None, h=3, hcapacity=None):
            config.clear(); config.update(new_config or {})
            calls.clear()
            for key in counts: counts[key]=0
            allocator[0]=0x300000
            uc.mem_write(0x200000,b'\0'*0x200000)
            write(runtime,'<QII',asset_array,4,4)
            write(runtime+0x10,'<QII',explicit,n,n if capacity is None else capacity)
            write(runtime+0x30,'<QII',handles,h,h if hcapacity is None else hcapacity)
            uc.mem_write(runtime+0x50,b'selected_old')
            for i,guid in enumerate(p.GUIDS):
                write(asset_array+i*8,'<Q',assets+i*0x400)
                uc.mem_write(assets+i*0x400+0x130,guid)
            for i in range(n):
                uc.mem_write(explicit+i*0x110,bytes([0x50+i%32])*0x110)
            for i in range(h): write(handles+i*12,'<III',0,i,0)
            write(entry,'<Q',vtable)
            write(vtable+0x180,'<Q',0x700000)
            write(entry+0x28,'<QQ',event,weak)
            write(weak,'<I',1)
            write(empty_text,'<Q',text_vtable)
            write(text_vtable+0x10,'<Q',0x700100)
            write(entry+0x58,'<QI',0x2C0000,0x30)
            write(0x2C0000,'<Q',0x2C1000)
            write(0x2C1000,'<Q',0x700200)
            write(0x2C1000+0x60,'<Q',0x700300)

        preserved={reg:0x7890000+i for i,reg in enumerate((UC_X86_REG_RBX,
            UC_X86_REG_RBP,UC_X86_REG_RSI,UC_X86_REG_RDI,UC_X86_REG_R12,
            UC_X86_REG_R13,UC_X86_REG_R14,UC_X86_REG_R15))}

        def run(mode):
            nonlocal cases
            ret = base+(p.POPULATE_RETURN if mode=='populate' else p.CLICK_RETURN)
            sp=0x108008
            write(sp,'<Q',ret)
            for reg,value in preserved.items(): uc.reg_write(reg,value)
            for i in range(6,16): uc.reg_write(UC_X86_REG_XMM0+i,0x123456789+i)
            uc.reg_write(UC_X86_REG_RSP,sp)
            uc.reg_write(UC_X86_REG_RCX,handler if mode=='populate' else runtime)
            uc.reg_write(UC_X86_REG_RDX,0 if mode=='populate' else entry+0x48)
            selected=bytes(uc.mem_read(runtime+0x50,12))
            uc.emu_start(base+p.CAVE,ret,count=100000)
            assert uc.reg_read(UC_X86_REG_RIP)==ret
            assert uc.reg_read(UC_X86_REG_RSP)==sp+8
            assert all(uc.reg_read(r)==v for r,v in preserved.items())
            assert all(uc.reg_read(UC_X86_REG_XMM0+i)==0x123456789+i for i in range(6,16))
            assert bytes(uc.mem_read(runtime+0x50,12))==selected
            cases+=1
            return uc.reg_read(UC_X86_REG_RAX)

        def request_continue():
            nonlocal cases
            sp=0x108008
            stop=0x100100
            write(sp,'<Q',stop)
            uc.reg_write(UC_X86_REG_RSP,sp)
            uc.reg_write(UC_X86_REG_RCX,entry)
            uc.emu_start(base+0x4745A60,stop,count=10000)
            assert uc.reg_read(UC_X86_REG_RIP)==stop
            assert uc.reg_read(UC_X86_REG_RSP)==sp+8
            cases+=1

        for n in (0,1,3,16,63):
            for slack in (0,3):
                reset(n=n,capacity=n+slack,h=3,hcapacity=3+slack)
                old=bytes(uc.mem_read(explicit,n*0x110))
                assert run('populate')==runtime
                assert read(runtime+0x18,'<I')==n+1
                assert read(runtime+0x38,'<I')==4
                data=read(runtime+0x10,'<Q'); hp=read(runtime+0x30,'<Q')
                assert bytes(uc.mem_read(data,n*0x110))==old
                assert bytes(uc.mem_read(data+n*0x110+0x100,16))==p.MARKER
                assert bytes(uc.mem_read(hp+36,12))==struct.pack('<III',1,n,0)
                assert counts==dict(constructed=1,released=2,texts=2,refills=0,
                                    continue_destroyed=0,continued=0)
                for _ in range(2):
                    assert run('populate')==runtime
                    assert read(runtime+0x18,'<I')==n+1
                    assert read(runtime+0x38,'<I')==4
                    assert counts['constructed']==1
                write(entry+0x48,'<III',1,n,0)
                assert run('click')&0xff==0
                assert counts['refills']==1
                request_continue()
                assert counts['continued']==0 and counts['continue_destroyed']==1
                assert run('click')&0xff==0
                assert counts['refills']==2
                request_continue()
                assert counts['continued']==0 and counts['continue_destroyed']==1
                # Ordinary original choices remain on the original select path.
                for i in range(4):
                    write(entry+0x48,'<III',0,i,0)
                    assert run('click')&0xff==1
                assert counts['refills']==2

        for reason in ('null_runtime','wrong_guid','asset_count','null_assets','null_asset',
                       'too_many_explicit','negative_explicit','bad_capacity'):
            reset({reason:True})
            if reason=='wrong_guid': uc.mem_write(assets+0x130,b'wrong_guid_123456')
            if reason=='asset_count': write(runtime+8,'<I',3)
            if reason=='null_assets': write(runtime,'<Q',0)
            if reason=='null_asset': write(asset_array+16,'<Q',0)
            if reason=='too_many_explicit': write(runtime+0x18,'<I',65)
            if reason=='negative_explicit': write(runtime+0x18,'<I',0xffffffff)
            if reason=='bad_capacity': write(runtime+0x18,'<I',1)
            before=bytes(uc.mem_read(0x200000,0x200000))
            assert run('populate')==(0 if reason=='null_runtime' else runtime)
            assert bytes(uc.mem_read(0x200000,0x200000))==before
            assert counts['constructed']==0

        # Existing custom data with a rebuilt visible-handle array is reused.
        reset(n=1,h=0,hcapacity=0)
        uc.mem_write(explicit+0x100,p.MARKER)
        assert run('populate')==runtime
        assert read(runtime+0x18,'<I')==1 and read(runtime+0x38,'<I')==1
        assert counts['constructed']==0

        for reason in ('no_world','no_model','dead_event','null_event','null_weak','other_runtime'):
            reset({reason:True})
            run('populate')
            write(entry+0x48,'<III',1,0,0)
            if reason=='dead_event': write(weak,'<I',0)
            if reason=='null_event': write(entry+0x28,'<Q',0)
            if reason=='null_weak': write(entry+0x30,'<Q',0)
            if reason=='other_runtime': write(entry+0x28,'<Q',event+0x1000)
            assert run('click')&0xff==0
            assert counts['refills']==0

        reset(n=1)
        for source,index in ((1,99),(1,0xffffffff),(0,99),(255,0)):
            write(entry+0x48,'<III',source,index,0)
            assert run('click')&0xff==0
        write(entry+0x48,'<III',1,0,0)
        assert run('click')&0xff==1  # Original non-marker explicit choice.
        assert counts['refills']==0
    assert native_calls=={'valid','choice','delegate_copy'}
    return {'ui_cases':cases,'aslr_bases':2,
            'native_functions':['5E19060 handle validity','5E11E00 choice resolution',
                                '17CACA0 delegate copy/unbind','4745A60 RequestContinue'],
            'boundary':'Construction, reserve, FText, allocator/destructor, world/model and active-refill calls use contract fixtures. No game UI launch or click acceptance.'}


if __name__=='__main__':
    import freeport_oneclick_patch as p
    print(verify_helper(p.CODE,p.REFILL))
