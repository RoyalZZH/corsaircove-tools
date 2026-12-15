"""Fill compatible crew vacancies by descending native hiring tier.

RCX=model, RDX=ShipData*, R8=CScriptContext* (not a weak-holder pointer).
All materials and Coin10 per person are paid through the native context debit.
The caller runs this after DamageCommands has applied expedition casualties.
"""
import struct

import inspect_pe as pe
from keystone import Ks, KS_ARCH_X86, KS_MODE_64
from patch_storage import make_patch

CAVE = 0xBA41000
UNWIND = 0xBA41D80
NATIVE = {
    "player": 0x5C4B960,
    "ship_asset": 0x169A7A0,
    "population_settings": 0x5E882C0,
    "coin_settings": 0x5E880F0,
    "capacity": 0x5E17BA0,
    "hire": 0x5BB0150,
    "budget": 0x5C11550,
    "pending": 0xBA3F800,
    "debit": 0x5C058D0,
    "sync_crew_health": 0x5CE4BF0,
}


def call(name):
    return f"call {pe.base + NATIVE[name]:#x}"


PROLOGUE = """
push rbx
push rbp
push rsi
push rdi
push r12
push r13
push r14
push r15
sub rsp, 0xf8
"""
ASM = PROLOGUE + f"""
mov r15, rcx
mov r14, rdx
mov r13, r8
mov dword ptr [rsp+0x30], 0
test rcx, rcx
jz done
test rdx, rdx
jz done
test r8, r8
jz done
mov rcx, r14
{call("player")}
test al, al
jz done
cmp dword ptr [r14+0xd8], 0
jle done
mov rax, [r14+0x88]
test rax, rax
jz done
mov rcx, [r14+0x90]
test rcx, rcx
jz done
test byte ptr [rcx], 1
jz done
cmp qword ptr [rax+0x2d8], 0
je done
lea rcx, [r14+8]
{call("ship_asset")}
test rax, rax
jz done
mov r12, rax
mov eax, [r12+0xe8]
cmp eax, 256
ja done
mov [rsp+0x48], eax
test eax, eax
jz done
cmp qword ptr [r12+0xc0], 0
je done
mov rcx, [r15+0x18]
test rcx, rcx
jz done
{call("coin_settings")}
test rax, rax
jz done
mov rax, [rax+0x158]
test rax, rax
jz done
cmp byte ptr [rax+0xb2], 0
je done
mov [rsp+0x38], rax
mov rcx, [r15+0x18]
{call("population_settings")}
test rax, rax
jz done
lea rbp, [rax+0x40]
mov ecx, [rbp+0x28]
cmp ecx, 256
ja done
test ecx, ecx
jz done
cmp qword ptr [rbp], 0
je done
xor esi, esi
mov dword ptr [rsp+0x34], 0
max_tier_loop:
cmp esi, [rbp+0x28]
jae tier_begin
mov rax, [rbp+0x20]
lea rdx, [rbp+0x10]
test rax, rax
cmovz rax, rdx
bt dword ptr [rax], esi
jnc max_tier_next
imul eax, esi, 0x78
add rax, [rbp]
mov edx, [rax+8]
cmp edx, 255
ja max_tier_next
cmp edx, [rsp+0x34]
jle max_tier_next
mov [rsp+0x34], edx
max_tier_next:
inc esi
jmp max_tier_loop
tier_begin:
xor esi, esi
type_loop:
cmp esi, [rsp+0x48]
jae tier_next
mov rax, [r12+0xe0]
lea rdx, [r12+0xd0]
test rax, rax
cmovz rax, rdx
bt dword ptr [rax], esi
jnc type_next
imul eax, esi, 24
add rax, [r12+0xc0]
cmp dword ptr [rax+8], 0
jle type_next
mov rbx, [rax]
test rbx, rbx
jz type_next
mov rcx, rbp
mov rdx, rbx
call find_record
test rax, rax
jz type_next
mov ecx, [rax+8]
cmp ecx, [rsp+0x34]
jne type_next
lea rdi, [rax+0x10]
mov [rsp+0x50], rdi
mov eax, [rdi+0x28]
cmp eax, 64
ja type_next
test eax, eax
jz type_next
mov [rsp+0x74], eax
cmp qword ptr [rdi], 0
je type_next
mov [rsp+0xd0], rbx
lea rcx, [rsp+0x90]
lea rdx, [rsp+0x60]
mov r8, r14
{call("capacity")}
cmp byte ptr [rsp+0x64], 0
je type_next
mov eax, [rsp+0x60]
test eax, eax
jle type_next
cmp eax, 0x100000
ja type_next
mov [rsp+0x68], eax
mov dword ptr [rsp+0x6c], 0
budget_loop:
mov ecx, [rsp+0x6c]
cmp ecx, [rsp+0x74]
ja budget_done
call get_cost
test eax, eax
jz budget_next
cmp eax, -1
je type_next
mov [rsp+0x78], r8
movss [rsp+0x70], xmm1
mov rcx, r15
mov rdx, r13
call safe_budget
test eax, eax
jle type_next
mov [rsp+0x88], eax
mov dword ptr [rsp+0x80], 0
mov eax, [rsp+0x68]
mov [rsp+0x84], eax
search_loop:
mov eax, [rsp+0x80]
mov edx, [rsp+0x84]
cmp eax, edx
jae search_done
sub edx, eax
inc edx
shr edx, 1
add edx, eax
mov [rsp+0x8c], edx
mov ecx, edx
movss xmm1, [rsp+0x70]
call price
test eax, eax
js search_too_much
cmp eax, [rsp+0x88]
ja search_too_much
mov eax, [rsp+0x8c]
mov [rsp+0x80], eax
jmp search_loop
search_too_much:
mov eax, [rsp+0x8c]
dec eax
mov [rsp+0x84], eax
jmp search_loop
search_done:
test eax, eax
jz type_next
mov [rsp+0x68], eax
budget_next:
inc dword ptr [rsp+0x6c]
jmp budget_loop
budget_done:
mov rcx, r15
lea rdx, [r14+0x88]
mov r8, rbx
mov r9d, [rsp+0x68]
{call("hire")}
test eax, eax
jle type_next
cmp eax, [rsp+0x68]
ja done
mov [rsp+0x68], eax
add [rsp+0x30], eax
mov dword ptr [rsp+0x6c], 0
debit_loop:
mov ecx, [rsp+0x6c]
cmp ecx, [rsp+0x74]
ja type_next
call get_cost
test eax, eax
jle debit_next
mov [rsp+0x78], r8
mov ecx, [rsp+0x68]
call price
test eax, eax
jle debit_next
neg eax
mov r9d, eax
mov r8, [rsp+0x78]
mov rdx, r13
mov rcx, r15
{call("debit")}
debit_next:
inc dword ptr [rsp+0x6c]
jmp debit_loop
type_next:
inc esi
jmp type_loop
tier_next:
sub dword ptr [rsp+0x34], 1
jns tier_begin
done:
cmp dword ptr [rsp+0x30], 0
jle no_health_sync
mov rax, [r14+0x88]
mov rax, [rax+0x2d8]
cvtsi2ss xmm1, dword ptr [rax]
cvtsi2ss xmm0, dword ptr [r12+0xb8]
divss xmm1, xmm0
lea rcx, [r14+0xdc]
{call("sync_crew_health")}
no_health_sync:
mov eax, [rsp+0x30]
add rsp, 0xf8
pop r15
pop r14
pop r13
pop r12
pop rdi
pop rsi
pop rbp
pop rbx
ret

find_record:
xor r8d, r8d
find_loop:
cmp r8d, [rcx+0x28]
jae find_none
mov r9, [rcx+0x20]
lea r10, [rcx+0x10]
test r9, r9
cmovz r9, r10
bt dword ptr [r9], r8d
jnc find_next
imul eax, r8d, 0x78
add rax, [rcx]
cmp [rax], rdx
je find_return
find_next:
inc r8d
jmp find_loop
find_none:
xor eax, eax
find_return:
ret

get_cost:
cmp ecx, [rsp+0x7c]
je get_coin
mov rdx, [rsp+0x58]
mov rax, [rdx+0x20]
lea r9, [rdx+0x10]
test rax, rax
cmovz rax, r9
bt dword ptr [rax], ecx
jnc cost_zero
imul eax, ecx, 24
add rax, [rdx]
mov r8, [rax]
test r8, r8
jz cost_bad
cmp r8, [rsp+0x40]
je cost_bad
mov edx, [rax+8]
test edx, edx
jz cost_zero
js cost_bad
cmp edx, 0x7f800000
jae cost_bad
movd xmm1, edx
mov eax, 1
ret
get_coin:
mov r8, [rsp+0x40]
mov eax, 0x41200000
movd xmm1, eax
mov eax, 1
ret
cost_bad:
mov eax, -1
ret
cost_zero:
xor eax, eax
ret

safe_budget:
cmp byte ptr [r8+0xb2], 0
je ordinary_budget
mov rdx, r8
jmp {pe.base + NATIVE["pending"]:#x}
ordinary_budget:
mov r9d, 1
jmp {pe.base + NATIVE["budget"]:#x}

price:
cvtsi2ss xmm0, ecx
mulss xmm0, xmm1
movd eax, xmm0
cmp eax, 0x4e800000
jae price_bad
addss xmm0, xmm0
mov eax, 0xbf000000
movd xmm1, eax
subss xmm1, xmm0
cvtss2si eax, xmm1
sar eax, 1
neg eax
ret
price_bad:
mov eax, -1
ret
"""

ks = Ks(KS_ARCH_X86, KS_MODE_64)
CODE = bytes(ks.asm(ASM, pe.base + CAVE)[0])
PROLOGUE_CODE = bytes(ks.asm(PROLOGUE, pe.base + CAVE)[0])
assert len(CODE) <= 0xC00, len(CODE)
_main_end = next(i.address + i.size - pe.base for i in pe.md.disasm(CODE, pe.base + CAVE)
                 if i.mnemonic == "ret")
_pushes = [(1, 3), (2, 5), (3, 6), (4, 7), (6, 12), (8, 13), (10, 14), (12, 15)]
UNWIND_CODE = bytes([1, len(PROLOGUE_CODE), 10, 0, len(PROLOGUE_CODE), 1])
UNWIND_CODE += struct.pack("<H", 0xF8 // 8)
UNWIND_CODE += b"".join(bytes([offset, reg << 4]) for offset, reg in reversed(_pushes))
PATCHES = [
    make_patch("expedition_highest_compatible_crew_refill", CAVE, CODE),
    make_patch("expedition_crew_refill_unwind", UNWIND, UNWIND_CODE),
]
RUNTIME_FUNCTIONS = [(CAVE, _main_end, UNWIND)]


def verify(image):
    from expedition_crew_verify import verify_helper
    for item in PATCHES:
        expected = bytes.fromhex(item["after"])
        assert image[item["offset"]:item["offset"]+len(expected)] == expected
    return verify_helper(CODE)


if __name__ == "__main__":
    print(len(CODE), "bytes", hex(_main_end))
