"""Native instruction tests for the bounded loaded-resource resolver."""
import struct
import inspect_pe  # Adds the local, pinned tools directory.
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn.x86_const import *


def verify_helper(code, strings):
    import expedition_resource_patch as p
    cases = 0
    for base in (p.pe.base, 0x180000000):
        uc = Uc(UC_ARCH_X86, UC_MODE_64)
        pages = set()
        def mapped(addr, size=0x1000):
            for page in range(addr & ~0xfff, (addr+size+0xfff)&~0xfff, 0x1000):
                if page not in pages:
                    uc.mem_map(page, 0x1000); pages.add(page)
        mapped(base+p.CAVE)
        uc.mem_write(base+p.CAVE, code)
        uc.mem_write(base+p.STRINGS, strings)
        mapped(base+0xAD29438)
        for rva in p.NATIVE.values():
            mapped(base+rva); uc.mem_write(base+rva, b'\xc3')
        memory, stack = 0x200000, 0x100000
        mapped(memory, 0xC0000); mapped(stack, 0x10000)
        model, world, settings = memory, memory+0x1000, memory+0x2000
        entries, bits, assets = memory+0x4000, memory+0x90000, memory+0xA0000
        stop = stack+0x100
        calls = []
        config = {}
        def pack(addr, fmt, *values): uc.mem_write(addr, struct.pack(fmt,*values))
        def hook(uc, address, size, user):
            kind = next((k for k,v in p.NATIVE.items() if address==base+v),None)
            if not kind: return
            assert uc.reg_read(UC_X86_REG_RSP)%16==8
            calls.append(kind)
            if kind=='settings':
                assert uc.reg_read(UC_X86_REG_RCX)==world
                result = 0 if config.get('no_settings') else settings
            elif kind=='fname_find':
                assert uc.reg_read(UC_X86_REG_R8D)==0
                textaddr=uc.reg_read(UC_X86_REG_RDX)
                text=bytes(uc.mem_read(textaddr,96)).decode('utf-16-le').split('\0')[0]
                expected=p.NAMES[config['kind']-1]
                assert text==expected
                ident=0 if config.get('missing_name') else p.NAMES.index(text)+0x12345
                result=uc.reg_read(UC_X86_REG_RCX)
                pack(result,'<II',ident,0)
            else:
                assert uc.reg_read(UC_X86_REG_RCX)>=assets
                result=0
            # Model native volatility so accidental preservation assumptions fail.
            for reg in (UC_X86_REG_RCX,UC_X86_REG_RDX,UC_X86_REG_R8,
                        UC_X86_REG_R9,UC_X86_REG_R10,UC_X86_REG_R11):
                uc.reg_write(reg,0x1122334455667788)
            uc.reg_write(UC_X86_REG_RAX,result)
        uc.hook_add(UC_HOOK_CODE,hook)
        configs=[]
        for kind in range(5):
            for index in (0,3,31,32,63,127,128,4095):
                configs.append(dict(kind=kind,index=index))
        for kind in (1,2,3,4):
            configs.extend(dict(kind=kind,index=3,**{reason:True}) for reason in (
                'missing_name','missing_asset','slot_hole','wrong_number','barrier',
                'null_key','null_data','mismatched_bits','oversized','inline_oversized'))
        configs.extend(dict(kind=k,index=3,**{reason:True}) for k in (0,1) for reason in (
            'null_model','null_world','no_settings','null_coin'))
        configs.extend([dict(kind=-1,index=3),dict(kind=5,index=3),dict(kind=0x7fffffff,index=3)])
        for config in configs:
            calls.clear()
            uc.mem_write(memory,b'\0'*0xC0000)
            pack(model+0x18,'<Q',0 if config.get('null_world') else world)
            pack(settings+0x158,'<Q',0 if config.get('null_coin') else assets+0x8000)
            index=config['index']; n=index+1
            n=4097 if config.get('oversized') else n
            n=129 if config.get('inline_oversized') else n
            bitptr=bits if n>128 and not config.get('inline_oversized') else settings+0x118
            pack(settings+0x108,'<QII',0 if config.get('null_data') else entries,n,n)
            pack(settings+0x128,'<QII',0 if bitptr==settings+0x118 else bits,
                 n+1 if config.get('mismatched_bits') else n, max(n,128))
            if not config.get('slot_hole'):
                pack(bitptr+index//32*4,'<I',1<<(index%32))
            asset=assets+0x100
            pack(entries+index*96,'<Q',0 if config.get('null_key') else asset)
            ident=config['kind']-1+0x12345
            if config.get('missing_asset'): ident=0x99999
            pack(asset+0x18,'<II',ident&0xffffffff,1 if config.get('wrong_number') else 0)
            uc.mem_write(base+0xAD29438,bytes([bool(config.get('barrier'))]))
            preserved={reg:0x7890000+i for i,reg in enumerate((UC_X86_REG_RBX,
                UC_X86_REG_RBP,UC_X86_REG_RSI,UC_X86_REG_RDI,UC_X86_REG_R12,
                UC_X86_REG_R13,UC_X86_REG_R14,UC_X86_REG_R15))}
            for reg,value in preserved.items():uc.reg_write(reg,value)
            sp=stack+0x8008
            pack(sp,'<Q',stop)
            uc.reg_write(UC_X86_REG_RSP,sp)
            uc.reg_write(UC_X86_REG_RCX,0 if config.get('null_model') else model)
            uc.reg_write(UC_X86_REG_EDX,config['kind']&0xffffffff)
            before=bytes(uc.mem_read(memory,0xC0000))
            uc.emu_start(base+p.CAVE,stop,count=100000)
            assert uc.reg_read(UC_X86_REG_RIP)==stop,config
            assert uc.reg_read(UC_X86_REG_RSP)==sp+8,config
            assert all(uc.reg_read(reg)==val for reg,val in preserved.items()),config
            assert bytes(uc.mem_read(memory,0xC0000))==before,config
            bad=(config['kind'] not in range(5) or any(config.get(k) for k in
                ('null_model','null_world','no_settings')))
            if config['kind']==0:
                expected=0 if bad or config.get('null_coin') else assets+0x8000
            else:
                bad=bad or any(config.get(k) for k in ('missing_name','missing_asset',
                    'slot_hole','wrong_number','null_key','null_data','mismatched_bits',
                    'oversized','inline_oversized'))
                expected=0 if bad else asset
            assert uc.reg_read(UC_X86_REG_RAX)==expected,(config,hex(uc.reg_read(UC_X86_REG_RAX)))
            cases+=1
    return {'asset_resolver_cases':cases,'aslr_bases':2,
            'boundary':'Native settings/FName/GC read-barrier calls are controlled fixtures; no game launch.'}


if __name__=='__main__':
    import expedition_resource_patch as p
    print(verify_helper(p.CODE,p.STRING_DATA))
