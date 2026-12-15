"""Paid renewal of an already active player's Gambling Den effect.

Code is placed in the shared new RX section by patch_storage.  This module
exports byte patches and standard Windows x64 unwind records; it never writes
the installed executable.  The native expiry controller supplies the validity,
active-state and expired-time gates before reaching SITE.
"""
import math
import struct

import inspect_pe as pe
from keystone import Ks, KS_ARCH_X86, KS_MODE_64
from patch_storage import make_patch, raw


SITE = 0x5B57738
CAVE = 0xBA3F000
PENDING_COIN_AVAILABLE = 0xBA3F800
UNWIND = 0xBA41C00
PENDING_UNWIND = 0xBA41C20


def absolute(rva):
    return pe.base + rva


ASM = f"""
push rbx
push rsi
push rdi
sub rsp, 0x40
mov rbx, rax
mov rdi, rdx
mov rax, qword ptr [rdi + 0x2a8]
test rax, rax
jz owner_ok
cmp byte ptr [rax + 0x59], 0
je failed
owner_ok:
mov rcx, rdi
call {absolute(0x5B48300)}
test al, al
jz failed
mov rcx, r15
call {absolute(0x5B57180)}
mov eax, dword ptr [rbx + 0x24]
test eax, eax
js failed
cmp eax, 0x7fffffff
je failed
mov rcx, r15
mov rdx, r14
call {absolute(0x5B50870)}
test eax, eax
jle failed
mov esi, eax
mov rcx, r15
mov rdx, rdi
call {absolute(0x5B511B0)}
test eax, eax
jle failed
cmp eax, 0x15555555
ja failed
mov dword ptr [rsp + 0x2c], eax
imul rsi, rax
cmp rsi, 0x7fffffff
ja failed
mov rcx, r15
mov rdx, r14
call {absolute(0x5B500A0)}
movd eax, xmm0
and eax, 0x7f800000
cmp eax, 0x7f800000
je failed
ucomiss xmm0, dword ptr [r15 + 0x4c1c]
jbe failed
jp failed
movss dword ptr [rsp + 0x30], xmm0
mov rcx, qword ptr [r15 + 0x18]
call {absolute(0x5E880F0)}
test rax, rax
jz failed
mov rdi, qword ptr [rax + 0x158]
test rdi, rdi
jz failed
cmp byte ptr [rdi + 0xb2], 0
je failed
mov rcx, r15
mov rdx, rdi
call {absolute(PENDING_COIN_AVAILABLE)}
cmp eax, esi
jl failed
mov rcx, r15
mov rdx, rdi
mov r8d, esi
xor r9d, r9d
mov byte ptr [rsp + 0x20], 1
call {absolute(0x5B62350)}
test eax, eax
jnz failed
inc dword ptr [rbx + 0x24]
mov eax, dword ptr [rsp + 0x2c]
imul eax, eax, 6
mov dword ptr [rbx + 0x20], eax
movss xmm0, dword ptr [rsp + 0x30]
movss dword ptr [rbx + 0x18], xmm0
mov word ptr [rbx + 0x1c], 0x0101
mov rcx, r15
mov rdx, r14
call {absolute(0x5B50170)}
movss dword ptr [rbx + 0x28], xmm0
mov rcx, r14
call {absolute(0x5B46810)}
jmp finished
failed:
mov byte ptr [rbx + 0x1d], 0
finished:
mov rax, rbx
mov rdx, qword ptr [r14]
mov r9d, 0x7fff
add rsp, 0x40
pop rdi
pop rsi
pop rbx
ret
"""


# Original central removal consumes entries in array order, using ActualAmount.
# Its category-1 path updates RemainingAmount first.  Stop at the first entry
# with a pending reduction; summing later entries would permit the original
# remover to overdraw the earlier entry before reaching those later entries.
PENDING_ASM = f"""
push rbx
push rbp
push rsi
push rdi
sub rsp, 0x28
mov rdi, rdx
xor ebp, ebp
mov rbx, qword ptr [rcx + 0x2bd8]
movsxd rsi, dword ptr [rcx + 0x2be0]
test rsi, rsi
jle result
test rbx, rbx
jz result
imul rsi, rsi, 0x78
add rsi, rbx
entry:
lea rcx, [rbx + 8]
call {absolute(0x169D2A0)}
test al, al
jz next_entry
lea rcx, [rbx + 8]
call {absolute(0x169A7A0)}
cmp rax, rdi
jne next_entry
movsxd rcx, dword ptr [rbx + 0x10]
movsxd rdx, dword ptr [rbx + 0x28]
movsxd r8, dword ptr [rbx + 0x2c]
test r8, r8
js invalid
mov r9, rcx
sub r9, r8
jle next_entry
cmp rcx, rdx
cmovg rcx, rdx
sub rcx, r8
test rcx, rcx
jle result
add rbp, rcx
cmp rcx, r9
jl result
next_entry:
add rbx, 0x78
cmp rbx, rsi
jb entry
result:
mov eax, 0x7fffffff
cmp rbp, rax
cmovl rax, rbp
jmp finished
invalid:
xor eax, eax
finished:
add rsp, 0x28
pop rdi
pop rsi
pop rbp
pop rbx
ret
"""


assembler = Ks(KS_ARCH_X86, KS_MODE_64)
stub = bytes(assembler.asm(ASM, addr=absolute(CAVE))[0])
pending_stub = bytes(assembler.asm(PENDING_ASM, addr=absolute(PENDING_COIN_AVAILABLE))[0])
assert len(stub) < PENDING_COIN_AVAILABLE - CAVE
assert len(pending_stub) < 0x800

# UNWIND_INFO version 1, no handler, no frame register.  Codes are in descending
# prologue-offset order, as required by the Windows x64 unwinder.
unwind = bytes([1, 7, 4, 0, 7, 0x72, 3, 0x70, 2, 0x60, 1, 0x30])
pending_unwind = bytes([
    1, 8, 5, 0, 8, 0x42, 4, 0x70, 3, 0x60, 2, 0x50, 1, 0x30, 0, 0
])
assert stub[:7] == bytes.fromhex("5356574883ec40")
assert pending_stub[:8] == bytes.fromhex("535556574883ec28")

PATCHES = [
    make_patch(
        "gambling_den_expiry_paid_renewal_call", SITE,
        b"\xe8" + struct.pack("<i", CAVE - SITE - 5) + b"\x90\x90",
    ),
    make_patch("gambling_den_paid_renewal", CAVE, stub),
    make_patch("pending_coin_available_for_automatic_payments", PENDING_COIN_AVAILABLE, pending_stub),
    make_patch("gambling_den_paid_renewal_unwind", UNWIND, unwind),
    make_patch("pending_coin_available_unwind", PENDING_UNWIND, pending_unwind),
]
assert PATCHES[0]["before"] == "4488681d498b16"
RUNTIME_FUNCTIONS = [
    (CAVE, CAVE + len(stub), UNWIND),
    (PENDING_COIN_AVAILABLE, PENDING_COIN_AVAILABLE + len(pending_stub), PENDING_UNWIND),
]


def verify(image):
    from buff_renew_verify import verify as verify_native
    return verify_native(image)
