"""Extend active player Spy Nest range sources to every eligible player camp.

Keep the original set membership, one-bonus rule, range recalculation and
owned weak-array cleanup. Initialization explicitly repairs pre-mod saves.
"""
import hashlib
import struct

import inspect_pe as pe
from keystone import Ks, KS_ARCH_X86, KS_MODE_64
from patch_storage import make_patch

COLLECTOR, NEW_CAMP, RANGE_INIT, LIMIT = 0xBA49000, 0xBA49300, 0xBA49400, 0xBA4B000
COLLECTOR_UNWIND, INIT_UNWIND = 0xBA4E800, 0xBA4E820
VTABLE = 0x953E418
ACTIVATE_SITE, DEACTIVATE_SITE, NEW_CAMP_SITE = 0x5CC7B75, 0x5CDD890, 0x5CAB774
NATIVE = {'collect': 0x5CA5F80, 'camp_valid': 0x5C7B420,
          'append_weak': 0x5B04DE0, 'source_available': 0x5B48300,
          'activate': 0x5CC7B30, 'deactivate': 0x5CDD850}
ks = Ks(KS_ARCH_X86, KS_MODE_64)

def call(name):
    return f'call {pe.base+NATIVE[name]:#x}'

PROLOGUE = '''
push rbx
push rbp
push rsi
push rdi
push r12
push r13
push r14
push r15
sub rsp, 0x38
'''
EPILOGUE = '''
add rsp, 0x38
pop r15
pop r14
pop r13
pop r12
pop rdi
pop rsi
pop rbp
pop rbx
ret
'''

# RCX=model, RDX=source StructureData*, R8=out owned weak TArray.
# All input parameters are preserved for the original nonplayer path.
COLLECTOR_ASM = PROLOGUE + f'''
mov r15, rcx
mov r14, rdx
mov r13, r8
mov r12, r9
mov rbp, [rsp+0xa0]
test rdx, rdx
je done
test rcx, rcx
je done
test r8, r8
je done
mov rax, [rdx+0x2a8]
test rax, rax
je player_source
cmp byte ptr [rax+0x59], 0
je original
player_source:
mov rbx, [r15+0x1898]
mov esi, [r15+0x18a0]
test rbx, rbx
je done
cmp esi, 0x10000
ja done
shl rsi, 4
add rsi, rbx
next_camp:
cmp rbx, rsi
jae done
mov rcx, [rbx]
test rcx, rcx
je advance
mov rax, [rbx+8]
test rax, rax
je advance
test byte ptr [rax], 1
je advance
cmp qword ptr [rcx+0x2e8], 0
je advance
{call('camp_valid')}
test al, al
je advance
mov rcx, r13
mov rdx, rbx
{call('append_weak')}
advance:
add rbx, 16
jmp next_camp
original:
mov [rsp+0x20], rbp
mov rcx, r15
mov rdx, r14
mov r8, r13
mov r9, r12
{call('collect')}
done:
''' + EPILOGUE

# The overwritten SETA consumes the immediately preceding COMISS flags.
# R10/R11 are dead across the original following native call/loop. RAX except
# AL, all other registers, XMM values and RSP remain unchanged.
NEW_CAMP_ASM = '''
seta al
mov r10, [rsi]
test r10, r10
je done
mov r11, [rsi+8]
test r11, r11
je done
test byte ptr [r11], 1
je done
mov r11, [r10+0x328]
test r11, r11
je done
cmp byte ptr [r11+0x80], 0
je done
mov r11, [r10+0x2a8]
test r11, r11
je source_owned
cmp byte ptr [r11+0x59], 0
je done
source_owned:
mov r10, [r14]
test r10, r10
je done
mov r11, [r14+8]
test r11, r11
je done
test byte ptr [r11], 1
je done
mov r11, [r10+0x2a8]
test r11, r11
je both_owned
cmp byte ptr [r11+0x59], 0
je done
both_owned:
mov al, 1
done:
test al, al
ret
'''

# The caller invokes this after native FCInitPrincipleDecorationController,
# whose Range +2B0 is a no-op. It has already normalized runtime.active.
# On reload, present/inactive source membership is removed globally through
# the native remove path; active sources are inserted through the native set.
INIT_ASM = PROLOGUE + f'''
mov r15, rcx
test rcx, rcx
je done
cmp byte ptr [rcx+0x24], 0
je done
mov r14, [r15+0x1928]
mov esi, [r15+0x1930]
test r14, r14
je done
cmp esi, 0x10000
ja done
shl rsi, 4
add rsi, r14
next_source:
cmp r14, rsi
jae done
mov r13, [r14]
test r13, r13
je advance_source
mov rax, [r14+8]
test rax, rax
je advance_source
test byte ptr [rax], 1
je advance_source
mov rax, [r13+0x2a8]
test rax, rax
je player_source
cmp byte ptr [rax+0x59], 0
je advance_source
player_source:
mov rdi, [r13+0x328]
test rdi, rdi
je advance_source
xor ebp, ebp
cmp byte ptr [rdi+0x80], 0
je state_ready
mov rcx, r13
{call('source_available')}
movzx ebp, al
state_ready:
mov rbx, [rdi]
mov r12d, [rdi+8]
test rbx, rbx
je advance_source
cmp r12d, 0x1000
ja advance_source
shl r12, 3
add r12, rbx
next_effect:
cmp rbx, r12
jae advance_source
mov rcx, [rbx]
test rcx, rcx
je advance_effect
lea rax, [rip+0x11223344]
cmp [rcx], rax
jne advance_effect
mov rdx, r15
mov r8, r13
test ebp, ebp
je deactivate
{call('activate')}
jmp advance_effect
deactivate:
{call('deactivate')}
advance_effect:
add rbx, 8
jmp next_effect
advance_source:
add r14, 16
jmp next_source
done:
''' + EPILOGUE

def assemble(asm, rva):
    code = bytearray(ks.asm(asm, pe.base+rva)[0])
    for ins in pe.md.disasm(bytes(code), pe.base+rva):
        if ins.mnemonic == 'lea' and any(op.type == 3 and op.mem.disp == 0x11223344 for op in ins.operands):
            struct.pack_into('<i', code, ins.address-pe.base-rva+ins.disp_offset,
                             pe.base+VTABLE-ins.address-ins.size)
    return bytes(code)

COLLECTOR_CODE = assemble(COLLECTOR_ASM, COLLECTOR)
NEW_CAMP_CODE = assemble(NEW_CAMP_ASM, NEW_CAMP)
INIT_CODE = assemble(INIT_ASM, RANGE_INIT)
assert COLLECTOR+len(COLLECTOR_CODE) < NEW_CAMP
assert NEW_CAMP+len(NEW_CAMP_CODE) < RANGE_INIT
assert RANGE_INIT+len(INIT_CODE) < LIMIT
PROLOGUE_CODE = bytes(ks.asm(PROLOGUE)[0])
_pushes = [(1,3),(2,5),(3,6),(4,7),(6,12),(8,13),(10,14),(12,15)]
UNWIND_CODE = bytes([1,len(PROLOGUE_CODE),9,0,len(PROLOGUE_CODE),0x62])
UNWIND_CODE += b''.join(bytes([off,reg<<4]) for off,reg in reversed(_pushes))+bytes(2)

PATCHES = []
for name, site, target, old in [
    ('principles_range_activate_selector', ACTIVATE_SITE, COLLECTOR, 'e806e4fdff'),
    ('principles_range_deactivate_selector', DEACTIVATE_SITE, COLLECTOR, 'e8eb86fcff'),
    ('principles_range_new_camp_selector', NEW_CAMP_SITE, NEW_CAMP, '0f97c084c0'),
]:
    assert pe.data[pe.raw(site):pe.raw(site)+5] == bytes.fromhex(old)
    PATCHES.append(make_patch(name, site, bytes(ks.asm(f'call {pe.base+target:#x}',pe.base+site)[0])))
PATCHES += [make_patch(name,rva,code) for name,rva,code in [
    ('principles_range_collect_all_camps',COLLECTOR,COLLECTOR_CODE),
    ('principles_range_new_camp_gate',NEW_CAMP,NEW_CAMP_CODE),
    ('principles_range_restore_on_load',RANGE_INIT,INIT_CODE),
    ('principles_range_collect_unwind',COLLECTOR_UNWIND,UNWIND_CODE),
    ('principles_range_restore_unwind',INIT_UNWIND,UNWIND_CODE)]]
RUNTIME_FUNCTIONS = [(COLLECTOR,COLLECTOR+len(COLLECTOR_CODE),COLLECTOR_UNWIND),
                     (RANGE_INIT,RANGE_INIT+len(INIT_CODE),INIT_UNWIND)]
CODE_SHA256 = {p['name']:hashlib.sha256(bytes.fromhex(p['after'])).hexdigest()
               for p in PATCHES if p['rva'] in (COLLECTOR,NEW_CAMP,RANGE_INIT)}

def verify(image):
    for p in PATCHES:
        expected = bytes.fromhex(p['after'])
        assert bytes(image[p['offset']:p['offset']+len(expected)]) == expected
    from principles_range_verify import verify_helpers
    return verify_helpers()

if __name__ == '__main__':
    print('collector',len(COLLECTOR_CODE),'new_camp',len(NEW_CAMP_CODE),'init',len(INIT_CODE))
