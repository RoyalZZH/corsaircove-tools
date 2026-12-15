"""Resolve expedition payment assets from the game's loaded ItemTradeDataList.

ABI: RCX=model, EDX=0 Coin / 1 Plank / 2 Rope / 3 BlackPowder / 4 Cannonball;
RAX=asset or null. No hardcoded FName indexes or mutable asset cache.
"""
import struct

import inspect_pe as pe
from keystone import Ks, KS_ARCH_X86, KS_MODE_64
from patch_storage import make_patch, raw

CAVE = 0xBA3F200
UNWIND = 0xBA41DC0
STRINGS = CAVE + 0x400
NAMES = (
    "DA_Resource_Construction_Plank",
    "DA_Resource_Intermediate_Rope",
    "DA_Resource_Intermediate_BlackPowder",
    "DA_Resource_Intermediate_Cannonball",
)
NATIVE = {"settings": 0x5E880F0, "fname_find": 0x143C6A0,
          "read_barrier": 0x156A490}
PROLOGUE = "push rbx; push rsi; push rdi; sub rsp, 0x30;"
ASM = PROLOGUE + f"""
mov [rsp+0x28], edx
cmp edx, 4
ja none
test rcx, rcx
jz none
mov rcx, [rcx+0x18]
test rcx, rcx
jz none
call {pe.base + NATIVE['settings']:#x}
test rax, rax
jz none
cmp dword ptr [rsp+0x28], 0
jne material
mov rax, [rax+0x158]
jmp done
material:
lea rsi, [rax+0x108]
mov eax, [rsi+8]
test eax, eax
jle none
cmp eax, 4096
ja none
cmp eax, [rsi+0x28]
jne none
cmp qword ptr [rsi], 0
je none
cmp qword ptr [rsi+0x20], 0
jne have_bits
cmp eax, 128
ja none
have_bits:
mov eax, [rsp+0x28]
dec eax
imul eax, eax, 96
lea rdx, [rip+strings]
add rdx, rax
lea rcx, [rsp+0x20]
xor r8d, r8d
call {pe.base + NATIVE['fname_find']:#x}
cmp dword ptr [rsp+0x20], 0
je none
xor edi, edi
next_slot:
cmp edi, [rsi+0x28]
jae none
mov rax, [rsi+0x20]
lea rcx, [rsi+0x10]
test rax, rax
cmovz rax, rcx
bt dword ptr [rax], edi
jnc advance
imul eax, edi, 96
add rax, [rsi]
mov rbx, [rax]
test rbx, rbx
jz advance
cmp byte ptr [rip+gc_barrier], 0
je compare_name
mov rcx, rbx
call {pe.base + NATIVE['read_barrier']:#x}
compare_name:
mov rax, [rsp+0x20]
cmp [rbx+0x18], rax
je found
advance:
inc edi
jmp next_slot
found:
mov rax, rbx
jmp done
none:
xor eax, eax
done:
add rsp, 0x30
pop rdi
pop rsi
pop rbx
ret
"""

# Keystone resolves local branches; replace external RIP labels with explicit
# displacements in a second pass, independent of the image's load address.
ks = Ks(KS_ARCH_X86, KS_MODE_64)
_template = ASM.replace("[rip+strings]", "[rip+0x11223344]")
_template = _template.replace("[rip+gc_barrier]", "[rip+0x11223345]")
CODE = bytearray(ks.asm(_template, pe.base+CAVE)[0])
for ins in pe.md.disasm(bytes(CODE), pe.base+CAVE):
    for marker, target in [(0x11223344, STRINGS), (0x11223345, 0xAD29438)]:
        if any(op.type == 3 and op.mem.disp == marker for op in ins.operands):
            at = ins.address-pe.base-CAVE+ins.disp_offset
            struct.pack_into('<i', CODE, at, pe.base+target-ins.address-ins.size)
CODE = bytes(CODE)
PROLOGUE_CODE = bytes(ks.asm(PROLOGUE, pe.base+CAVE)[0])
assert len(CODE) < 0x400
STRING_DATA = b''.join((name+'\0').encode('utf-16-le').ljust(96,b'\0') for name in NAMES)
assert len(STRING_DATA) == 384
UNWIND_CODE = bytes([1, len(PROLOGUE_CODE), 4, 0,
                     len(PROLOGUE_CODE), 0x52, 3, 0x70, 2, 0x60, 1, 0x30])
PATCHES = [make_patch('expedition_payment_asset_resolver', CAVE, CODE),
           make_patch('expedition_payment_asset_names', STRINGS, STRING_DATA),
           make_patch('expedition_payment_asset_resolver_unwind', UNWIND, UNWIND_CODE)]
RUNTIME_FUNCTIONS = [(CAVE, CAVE+len(CODE), UNWIND)]


def verify(image):
    for item in PATCHES:
        expected = bytes.fromhex(item['after'])
        assert bytes(image[item['offset']:item['offset']+len(expected)]) == expected
    from expedition_resource_verify import verify_helper
    return verify_helper(CODE, STRING_DATA)


if __name__ == '__main__':
    print(len(CODE), 'bytes', hex(CAVE+len(CODE)))
