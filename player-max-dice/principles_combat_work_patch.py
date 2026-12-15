"""Global player-camp AHOD / tower queries, preserving native local fallback.

The shared lifecycle patch invalidates the original production modifiers.
These helpers only select their sources; they never mutate camp membership.
"""
import hashlib
import struct

import inspect_pe as pe
from keystone import Ks, KS_ARCH_X86, KS_MODE_64
from patch_storage import make_patch, raw

AHOD_SITE, TOWER_SITE = 0x5D49850, 0x5C83880
AHOD, TOWER, LIMIT = 0xBA47000, 0xBA48000, 0xBA49000
AHOD_UNWIND, TOWER_UNWIND = 0xBA4E400, 0xBA4E420
NATIVE = {
    'model': 0x5E3FD60, 'find_camp': 0x5B4F9C0,
    'building_camp': 0x5C72F50, 'building_actor': 0x5C74960,
    'actor_world': 0x396AD90, 'player_building': 0x5C7B420,
    'source_available': 0x5B48300, 'is_unfinished': 0x5C7B450,
    'is_dead': 0x5C7B400, 'has_ahod': 0x5B5C110,
    'tower_bonus': 0x5B52EC0, 'object_invalid': 0x1D5CCC0,
    'object_get': 0x169A7A0, 'gc_barrier': 0x156A490,
    'free_weak': 0x12A3580,
}
GC_FLAG = 0xAD29438
assert pe.data[pe.raw(AHOD_SITE):pe.raw(AHOD_SITE)+9] == bytes.fromhex('4883ec3848895c2448')
assert pe.data[pe.raw(TOWER_SITE):pe.raw(TOWER_SITE)+9] == bytes.fromhex('48895c241856574156')
assert 0x5D4991D + 0x4FDFB1B == GC_FLAG


def call(name):
    return f'call {pe.base + NATIVE[name]:#x}'


PROLOGUE = '''
push rbx
push rbp
push rsi
push rdi
push r12
push r13
push r14
push r15
sub rsp, 0x58
'''
EPILOGUE = '''
add rsp, 0x58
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

# Native find_camp/building_camp return an owned weak pair at stack+20/+28.
# Preserve its 15-bit count and high flag exactly as the native destructor.
RELEASE_CAMP = f'''
mov rcx, [rsp+0x28]
test rcx, rcx
je released
movzx edx, word ptr [rcx+2]
lea r8d, [rdx-1]
movzx eax, r8w
xor ax, dx
and ax, 0x7fff
xor ax, dx
mov [rcx+2], ax
test r8w, 0x7fff
jne released
test byte ptr [rcx], 1
jne released
mov edx, 4
{call('free_weak')}
released:
'''

AHOD_ASM = PROLOGUE + f'''
mov r15, rcx
xor eax, eax
mov [rsp+0x20], rax
mov [rsp+0x28], rax
mov [rsp+0x30], eax
mov [rsp+0x34], eax
mov rax, [r15]
test rax, rax
je select_effect
mov rcx, [rax]
{call('model')}
mov r14, rax
test rax, rax
je select_effect
mov rsi, [r15+8]
test rsi, rsi
je select_effect
mov r8, [rsi]
test r8, r8
je select_effect
lea rcx, [rsp+0x20]
mov rdx, r14
{call('find_camp')}
mov rax, [rsp+0x20]
test rax, rax
je select_effect
mov rcx, [rsp+0x28]
test rcx, rcx
je select_effect
test byte ptr [rcx], 1
je select_effect
mov rbp, [rax+0x2e8]
test rbp, rbp
je select_effect
mov rcx, rsi
{call('player_building')}
test al, al
je local_sources
mov rbx, [r14+0x1928]
mov r12d, [r14+0x1930]
mov dword ptr [rsp+0x30], 1
jmp sources_ready
local_sources:
mov rbx, [rbp+0x240]
mov r12d, [rbp+0x248]
sources_ready:
test rbx, rbx
je select_effect
cmp r12d, 0x10000
ja select_effect
shl r12, 4
add r12, rbx
source_loop:
cmp rbx, r12
jae select_effect
mov r13, [rbx]
test r13, r13
je source_next
mov rax, [rbx+8]
test rax, rax
je source_next
test byte ptr [rax], 1
je source_next
cmp dword ptr [rsp+0x30], 0
je original_source_gates
mov rcx, r13
{call('source_available')}
test al, al
je source_next
original_source_gates:
mov rcx, r13
{call('is_unfinished')}
test al, al
jne source_next
mov rcx, r13
{call('is_dead')}
test al, al
jne source_next
mov rcx, rbx
{call('has_ahod')}
test al, al
je source_next
mov dword ptr [rsp+0x34], 1
jmp select_effect
source_next:
add rbx, 16
jmp source_loop
select_effect:
mov rbx, [r15+0x18]
test rbx, rbx
je effect_null
add rbx, 0xc0
cmp dword ptr [rsp+0x34], 0
je effect_selected
add rbx, 8
effect_selected:
cmp byte ptr [rip+{GC_FLAG-(AHOD):#x}], 0
je read_effect
mov rcx, [rbx]
test rcx, rcx
je read_effect
{call('gc_barrier')}
read_effect:
mov rax, [rbx]
jmp write_effect
effect_null:
xor eax, eax
write_effect:
mov rcx, [r15+0x10]
mov [rcx], rax
''' + RELEASE_CAMP + EPILOGUE

TOWER_ASM = PROLOGUE + f'''
mov r15, rcx
xor r14d, r14d
xor edi, edi
xor eax, eax
mov [rsp+0x20], rax
mov [rsp+0x28], rax
mov [rsp+0x30], eax
test r15, r15
je done
mov rcx, [r15+0x2b8]
test rcx, rcx
je base_done
add rcx, 0x24
xor edx, edx
{call('object_invalid')}
test al, al
jne base_done
mov rcx, [r15+0x2b8]
add rcx, 0x24
{call('object_get')}
test rax, rax
je base_done
mov r14d, [rax+0x38]
base_done:
lea rcx, [rsp+0x20]
mov rdx, r15
{call('building_camp')}
mov rax, [rsp+0x20]
test rax, rax
je done
mov rcx, [rsp+0x28]
test rcx, rcx
je done
test byte ptr [rcx], 1
je done
mov rbp, [rax+0x2e8]
test rbp, rbp
je done
mov rcx, r15
{call('player_building')}
test al, al
je local_sources
mov rcx, r15
{call('building_actor')}
test rax, rax
je local_sources
mov rcx, rax
{call('actor_world')}
test rax, rax
je local_sources
mov rcx, rax
{call('model')}
test rax, rax
je local_sources
mov rbx, [rax+0x1928]
mov r12d, [rax+0x1930]
mov dword ptr [rsp+0x30], 1
jmp sources_ready
local_sources:
mov rbx, [rbp+0x240]
mov r12d, [rbp+0x248]
sources_ready:
test rbx, rbx
je done
cmp r12d, 0x10000
ja done
shl r12, 4
add r12, rbx
source_loop:
cmp rbx, r12
jae done
mov r13, [rbx]
test r13, r13
je source_next
mov rax, [rbx+8]
test rax, rax
je source_next
test byte ptr [rax], 1
je source_next
mov rcx, r13
{call('player_building')}
test al, al
je source_next
cmp dword ptr [rsp+0x30], 0
je source_available
mov rcx, r13
{call('source_available')}
test al, al
je source_next
source_available:
mov rcx, r13
{call('tower_bonus')}
add edi, eax
source_next:
add rbx, 16
jmp source_loop
done:
''' + RELEASE_CAMP + '''
lea eax, [r14+rdi]
''' + EPILOGUE

ks = Ks(KS_ARCH_X86, KS_MODE_64)


def assemble(asm, rva):
    code = bytes(ks.asm(asm, pe.base+rva)[0])
    # Resolve the sole RIP-relative GC flag using instruction end, rather
    # than relying on an assembler-specific absolute-address convention.
    for ins in pe.md.disasm(code, pe.base+rva):
        if ins.mnemonic == 'cmp' and 'byte ptr [rip' in ins.op_str:
            b = bytearray(code)
            struct.pack_into('<i', b, ins.address-(pe.base+rva)+ins.disp_offset,
                             pe.base+GC_FLAG-(ins.address+ins.size))
            code = bytes(b)
    return code


AHOD_CODE = assemble(AHOD_ASM, AHOD)
TOWER_CODE = assemble(TOWER_ASM, TOWER)
assert len(AHOD_CODE) <= TOWER-AHOD
assert len(TOWER_CODE) <= LIMIT-TOWER
PROLOGUE_CODE = bytes(ks.asm(PROLOGUE)[0])
_pushes = [(1,3),(2,5),(3,6),(4,7),(6,12),(8,13),(10,14),(12,15)]
UNWIND_CODE = bytes([1,len(PROLOGUE_CODE),9,0,len(PROLOGUE_CODE),0xA2])
UNWIND_CODE += b''.join(bytes([off,reg<<4]) for off,reg in reversed(_pushes))+bytes(2)
assert len(UNWIND_CODE)==24
PATCHES = [
    make_patch('principles_global_ahod_query_hook', AHOD_SITE,
               bytes(ks.asm(f'jmp {pe.base+AHOD:#x}',pe.base+AHOD_SITE)[0])+bytes.fromhex('90909090')),
    make_patch('principles_global_tower_query_hook', TOWER_SITE,
               bytes(ks.asm(f'jmp {pe.base+TOWER:#x}',pe.base+TOWER_SITE)[0])+bytes.fromhex('90909090')),
    make_patch('principles_global_ahod_query', AHOD, AHOD_CODE),
    make_patch('principles_global_tower_query', TOWER, TOWER_CODE),
    make_patch('principles_global_ahod_unwind', AHOD_UNWIND, UNWIND_CODE),
    make_patch('principles_global_tower_unwind', TOWER_UNWIND, UNWIND_CODE),
]
RUNTIME_FUNCTIONS = [(AHOD,AHOD+len(AHOD_CODE),AHOD_UNWIND),
                     (TOWER,TOWER+len(TOWER_CODE),TOWER_UNWIND)]
CODE_SHA256 = {name:hashlib.sha256(code).hexdigest() for name,code in [
    ('principles_global_ahod_query',AHOD_CODE),('principles_global_tower_query',TOWER_CODE)]}


def verify(image):
    for p in PATCHES:
        assert image[p['offset']:p['offset']+len(bytes.fromhex(p['after']))] == bytes.fromhex(p['after'])
    from principles_combat_work_verify import verify_helpers
    return verify_helpers()


if __name__=='__main__':
    import json
    from principles_combat_work_verify import verify_helpers
    print(json.dumps(verify_helpers(),ensure_ascii=False,indent=2))
