"""Friendly Port explicit one-click choice. Two call sites, one unwind frame.

The execution dispatcher is provided by expedition_end_patch; this module
does not mutate event/ship statistics or calculate payments independently.
"""
import struct

import inspect_pe as pe
from keystone import Ks, KS_ARCH_X86, KS_MODE_64
from patch_storage import make_patch

CAVE = 0xBA3F900
UNWIND = 0xBA41DE0
DATA = CAVE + 0x580
POPULATE_HOOK = 0x5FA6620
CLICK_HOOK = 0x5FA91E7
POPULATE_RETURN = POPULATE_HOOK + 5
CLICK_RETURN = CLICK_HOOK + 5
GUIDS = tuple(bytes.fromhex(x) for x in (
    '16eb6d3df70a0b469fbdb0f3b3c2d012',
    '724b47046ec39e448f1d74b5ac2292e6',
    'e7ad4cd21fbf424c869458a70e882109',
    'f86d30d32228524f81ba12e76239258c',
))
MARKER = b'PMD1PORTONECLICK'
assert len(MARKER) == 16
TITLE = '一键最高补给'
DESCRIPTION = '按自由港口原价补齐生命、人员和物资。金币优先，不足时使用原替代材料；优先招募最高兼容等级人员。'
TEXT_DATA = b''.join(GUIDS) + MARKER
TITLE_RVA = DATA + len(TEXT_DATA)
TEXT_DATA += (TITLE + '\0').encode('utf-16-le')
DESCRIPTION_RVA = DATA + len(TEXT_DATA)
TEXT_DATA += (DESCRIPTION + '\0').encode('utf-16-le')
assert DATA + len(TEXT_DATA) <= 0xBA40000

NATIVE = {
    'runtime': 0x5CD23D0, 'valid': 0x5E19060,
    'choice': 0x5E11E00, 'reserve': 0x126C620,
    'construct': 0x58EE830, 'text': 0x133B030,
    'model': 0x5E3FD60, 'delegate_copy': 0x17CACA0,
}
PROLOGUE = 'push rbx; push rsi; push rdi; push r12; push r13; sub rsp, 0x40;'


def build_code(refill_rva):
    asm = PROLOGUE + f'''
mov rbx, rcx
mov rsi, rdx
lea rax, [rip+populate_return]
cmp [rsp+0x68], rax
je populate
lea rax, [rip+click_return]
cmp [rsp+0x68], rax
jne reject
mov r12d, 1
call {pe.base + NATIVE['valid']:#x}
test al, al
jz done
cmp byte ptr [rsi], 1
jne fallback
jmp identify
populate:
xor r12d, r12d
call {pe.base + NATIVE['runtime']:#x}
mov rbx, rax
test rax, rax
jz done
identify:
cmp dword ptr [rbx+8], 4
jne fallback
mov rdx, [rbx]
test rdx, rdx
jz fallback
lea r8, [rip+guids]
xor ecx, ecx
match_assets:
mov rax, [rdx+rcx*8]
test rax, rax
jz fallback
movdqu xmm0, [rax+0x130]
movdqu xmm1, [r8]
pcmpeqb xmm0, xmm1
pmovmskb eax, xmm0
cmp eax, 0xffff
jne fallback
add r8, 16
inc ecx
cmp ecx, 4
jb match_assets
test r12d, r12d
jnz click
mov r13d, [rbx+0x18]
cmp r13d, 64
ja fallback
cmp r13d, [rbx+0x1c]
ja fallback
mov rdi, [rbx+0x10]
test r13d, r13d
jz create
test rdi, rdi
jz fallback
xor r13d, r13d
movdqu xmm1, [rip+marker]
find_existing:
movdqu xmm0, [rdi+0x100]
pcmpeqb xmm0, xmm1
pmovmskb eax, xmm0
cmp eax, 0xffff
je append_handle
inc r13d
add rdi, 0x110
cmp r13d, [rbx+0x18]
jb find_existing
create:
cmp r13d, 64
jae fallback
lea r8d, [r13+1]
cmp r8d, [rbx+0x1c]
jbe construct
lea rax, [rbx+0x1c]
mov [rsp+0x28], rax
mov [rsp+0x20], r13d
lea r9, [rbx+0x10]
mov edx, 8
mov ecx, 0x110
call {pe.base + NATIVE['reserve']:#x}
construct:
mov rdi, [rbx+0x10]
test rdi, rdi
jz fallback
imul eax, r13d, 0x110
add rdi, rax
mov rcx, rdi
call {pe.base + NATIVE['construct']:#x}
mov rcx, [rdi+8]
test rcx, rcx
jz title
mov rax, [rcx]
call qword ptr [rax+0x10]
title:
lea rcx, [rdi+8]
lea rdx, [rip+title]
call {pe.base + NATIVE['text']:#x}
mov rcx, [rdi+0x18]
test rcx, rcx
jz description
mov rax, [rcx]
call qword ptr [rax+0x10]
description:
lea rcx, [rdi+0x18]
lea rdx, [rip+description]
call {pe.base + NATIVE['text']:#x}
movdqu xmm0, [rip+marker]
movdqu [rdi+0x100], xmm0
inc dword ptr [rbx+0x18]
append_handle:
mov ecx, [rbx+0x38]
cmp ecx, 128
ja fallback
cmp ecx, [rbx+0x3c]
ja fallback
mov rdx, [rbx+0x30]
test ecx, ecx
jz reserve_handle
test rdx, rdx
jz fallback
xor eax, eax
find_handle:
cmp byte ptr [rdx], 1
jne next_handle
cmp [rdx+4], r13d
jne next_handle
cmp dword ptr [rdx+8], 0
je fallback
next_handle:
add rdx, 12
inc eax
cmp eax, ecx
jb find_handle
reserve_handle:
cmp ecx, 128
jae fallback
lea r8d, [rcx+1]
cmp r8d, [rbx+0x3c]
jbe write_handle
mov [rsp+0x20], ecx
lea rax, [rbx+0x3c]
mov [rsp+0x28], rax
lea r9, [rbx+0x30]
mov edx, 4
mov ecx, 12
call {pe.base + NATIVE['reserve']:#x}
write_handle:
mov rdx, [rbx+0x30]
test rdx, rdx
jz fallback
mov eax, [rbx+0x38]
lea rax, [rax+rax*2]
lea rdx, [rdx+rax*4]
mov dword ptr [rdx], 1
mov [rdx+4], r13d
mov dword ptr [rdx+8], 0
inc dword ptr [rbx+0x38]
jmp fallback
click:
mov rcx, rbx
mov rdx, rsi
call {pe.base + NATIVE['choice']:#x}
test rax, rax
jz reject
movdqu xmm0, [rax+0x100]
movdqu xmm1, [rip+marker]
pcmpeqb xmm0, xmm1
pmovmskb eax, xmm0
cmp eax, 0xffff
jne fallback
xorps xmm0, xmm0
movdqu [rsp+0x30], xmm0
lea rdx, [rsp+0x30]
lea rcx, [rsi+0x10]
call {pe.base + NATIVE['delegate_copy']:#x}
mov rdi, [rsi-0x20]
test rdi, rdi
jz reject
mov rax, [rsi-0x18]
test rax, rax
jz reject
test byte ptr [rax], 1
jz reject
lea rax, [rdi+0x828]
cmp rax, rbx
jne reject
lea rcx, [rsi-0x48]
mov rax, [rcx]
call qword ptr [rax+0x180]
test rax, rax
jz reject
mov rcx, rax
call {pe.base + NATIVE['model']:#x}
test rax, rax
jz reject
mov rcx, rax
mov rdx, rdi
call {pe.base + refill_rva:#x}
reject:
xor eax, eax
jmp done
fallback:
mov rax, rbx
test r12d, r12d
jz done
mov eax, 1
done:
add rsp, 0x40
pop r13
pop r12
pop rdi
pop rsi
pop rbx
ret
'''
    # Distinct external symbols avoid collisions with the local title labels.
    targets = {'populate_return': POPULATE_RETURN, 'click_return': CLICK_RETURN,
               'guids': DATA, 'marker': DATA + 64,
               'title': TITLE_RVA, 'description': DESCRIPTION_RVA}
    markers = {}
    for index, (label, target) in enumerate(targets.items()):
        marker = 0x11223340 + index
        asm = asm.replace(f'[rip+{label}]', f'[rip+{marker:#x}]')
        markers[marker] = target
    ks = Ks(KS_ARCH_X86, KS_MODE_64)
    code = bytearray(ks.asm(asm, pe.base + CAVE)[0])
    for ins in pe.md.disasm(bytes(code), pe.base + CAVE):
        for op in ins.operands:
            if op.type == 3 and op.mem.disp in markers:
                target = markers[op.mem.disp]
                at = ins.address - pe.base - CAVE + ins.disp_offset
                struct.pack_into('<i', code, at, pe.base + target - ins.address - ins.size)
    assert len(code) <= DATA - CAVE
    return bytes(code)


def initialize(refill_rva):
    global CODE, PATCHES, RUNTIME_FUNCTIONS, REFILL
    REFILL = refill_rva
    CODE = build_code(refill_rva)
    ks = Ks(KS_ARCH_X86, KS_MODE_64)
    prologue = bytes(ks.asm(PROLOGUE, pe.base + CAVE)[0])
    # UWOP_ALLOC_SMALL 0x40; reverse-order five pushes.
    unwind = bytes([1, len(prologue), 6, 0,
                    len(prologue), 0x72, 7, 0xD0, 5, 0xC0,
                    3, 0x70, 2, 0x60, 1, 0x30])
    PATCHES = [make_patch('freeport_oneclick_ui', CAVE, CODE),
               make_patch('freeport_oneclick_text', DATA, TEXT_DATA),
               make_patch('freeport_oneclick_unwind', UNWIND, unwind)]
    for name, site, original in (
        ('freeport_oneclick_populate_call', POPULATE_HOOK, NATIVE['runtime']),
        ('freeport_oneclick_select_call', CLICK_HOOK, NATIVE['valid']),
    ):
        expected = b'\xE8' + struct.pack('<i', original-site-5)
        assert pe.data[pe.raw(site):pe.raw(site)+5] == expected
        PATCHES.append(make_patch(name, site, b'\xE8'+struct.pack('<i',CAVE-site-5)))
    RUNTIME_FUNCTIONS = [(CAVE, CAVE+len(CODE), UNWIND)]


def verify(image):
    for patch in PATCHES:
        replacement = bytes.fromhex(patch['after'])
        assert bytes(image[patch['offset']:patch['offset']+len(replacement)]) == replacement
    from freeport_oneclick_verify import verify_helper
    return verify_helper(CODE, REFILL)


# The shared End/manual dispatcher recognizes our call return address range.
# It must be packaged with the new manual branch; the 1.5 End body is incompatible.
initialize(0xBA40600)
