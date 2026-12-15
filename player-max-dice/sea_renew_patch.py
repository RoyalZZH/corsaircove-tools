"""Sea Shrine repurchase: existing opt-in, missing buff at sea, full native fee.

Only the supported native Sea Shrine action is recognized. Runtime cost,
cooldown, resource and tag are read from its loaded asset. The persisted global
cooldown entry is the opt-in; an absent entry is never created by this helper.
"""
import struct

import inspect_pe as pe
from keystone import Ks, KS_ARCH_X86, KS_MODE_64
from patch_storage import make_patch, raw

SITE = 0x1088B19
CAVE = 0xBA40000
UNWIND = 0xBA41D00
PENDING_COIN_AVAILABLE = 0xBA3F800
NATIVE = {
    "original_controller": 0x5B57680,
    "available": 0x5C04F60,
    "attacked": 0x5B8BAB0,
    "coin_settings": 0x5E880F0,
    "sea_settings": 0x5EAC720,
    "sea_class": 0x593F0D0,
    "flow_class": 0x593E330,
    "building_available": 0x5B48300,
    "player_ship": 0x5C4B960,
    "docked": 0x5C4B9A0,
    "sea_count": 0x5ADCED0,
    "grant": 0x5ADB9C0,
    "spend": 0x5B62350,
    "pending_coin": PENDING_COIN_AVAILABLE,
}
assert pe.data[pe.raw(SITE):pe.raw(SITE) + 7] == bytes.fromhex("488d0560ebac04")


def call(name):
    return f"call {pe.base + NATIVE[name]:#x}"


# At entry RSP % 16 == 8. Eight pushes and allocation 0xb8 make calls aligned.
# Controller registration points at this wrapper, which first runs the native
# controller (including Gambling Den renewal), then checks Sea Shrine renewal.
# All registers used are saved; no native prologue is overwritten.
PROLOGUE = """
push rbx
push rbp
push rsi
push rdi
push r12
push r13
push r14
push r15
sub rsp, 0xb8
"""
ASM = PROLOGUE + f"""
mov r15, rcx
{call("original_controller")}
cmp dword ptr [r15+0x60fc], 0
jle done
cmp qword ptr [r15+0x18], 0
je done
mov rcx, r15
{call("available")}
test al, al
je done
mov rcx, r15
{call("attacked")}
test al, al
jne done
mov rcx, [r15+0x18]
{call("coin_settings")}
test rax, rax
je done
mov rax, [rax+0x158]
test rax, rax
je done
cmp byte ptr [rax+0xb2], 0
je done
mov [rsp+0x38], rax
mov rcx, [r15+0x18]
{call("sea_settings")}
test rax, rax
je done
cmp dword ptr [rax+0x2c8], 0
jle done
mov ecx, [rax+0x2e0]
cmp ecx, [rax+0x30c]
jle done
{call("sea_class")}
mov [rsp+0x48], rax
{call("flow_class")}
mov [rsp+0x50], rax
mov r12, [r15+0x1928]
mov r13d, [r15+0x1930]
test r12, r12
je done
cmp r13d, 0x10000
ja done
shl r13, 4
add r13, r12
structure_loop:
cmp r12, r13
jae done
mov rax, [r12]
test rax, rax
je structure_next
mov rcx, [r12+8]
test rcx, rcx
je structure_next
test byte ptr [rcx], 1
je structure_next
mov rcx, [rax+0x2a8]
test rcx, rcx
je owner_ok
cmp byte ptr [rcx+0x59], 0
je structure_next
owner_ok:
mov rcx, rax
{call("building_available")}
test al, al
je structure_next
mov rax, [r12]
mov rax, [rax+0x328]
test rax, rax
je structure_next
mov rbx, [rax]
mov ebp, [rax+8]
test rbx, rbx
je structure_next
cmp ebp, 0x100
ja structure_next
lea rbp, [rbx+rbp*8]
xor edi, edi
xor r14d, r14d
effect_loop:
cmp rbx, rbp
jae effects_done
mov rax, [rbx]
test rax, rax
je effect_next
mov rcx, [rax+0x10]
cmp rcx, [rsp+0x48]
jne check_flow
mov edi, 1
check_flow:
cmp rcx, [rsp+0x50]
cmove r14, rax
effect_next:
add rbx, 8
jmp effect_loop
effects_done:
test edi, edi
je structure_next
test r14, r14
je structure_next
cmp dword ptr [r14+0x30], 1
jne structure_next
mov r14, [r14+0x28]
test r14, r14
je structure_next
cmp byte ptr [r14], 0
jne structure_next
cmp byte ptr [r14+0x58], 1
jne structure_next
cmp qword ptr [r14+0x88], 0
je structure_next
mov eax, [r14+4]
test eax, eax
jle structure_next
cmp eax, 0x7f800000
jae structure_next
mov rax, [r14+0x5c]
test rax, rax
je structure_next
mov [rsp+0x60], r14
lea rsi, [r14+8]
mov eax, [rsi+8]
sub eax, [rsi+0x34]
cmp eax, 1
jne structure_next
mov ebp, [rsi+0x28]
test ebp, ebp
jle structure_next
cmp ebp, 0x100
ja structure_next
mov rdi, [rsi]
test rdi, rdi
je structure_next
lea rbx, [rsi+0x10]
mov rax, [rsi+0x20]
test rax, rax
cmovne rbx, rax
xor esi, esi
cost_loop:
cmp esi, ebp
jae structure_next
bt dword ptr [rbx], esi
jc cost_found
inc esi
jmp cost_loop
cost_found:
imul rsi, rsi, 24
add rsi, rdi
mov rax, [rsi]
cmp rax, [rsp+0x38]
jne structure_next
mov eax, [rsi+8]
test eax, eax
jle structure_next
mov [rsp+0x40], eax
lea rsi, [r15+0x72f8]
mov ebp, [rsi+0x28]
test ebp, ebp
jle structure_next
cmp ebp, 0x10000
ja structure_next
mov rdi, [rsi]
test rdi, rdi
je structure_next
lea rbx, [rsi+0x10]
mov rax, [rsi+0x20]
test rax, rax
cmovne rbx, rax
xor esi, esi
history_loop:
cmp esi, ebp
jae structure_next
bt dword ptr [rbx], esi
jnc history_next
imul rax, rsi, 20
add rax, rdi
mov rcx, [rax]
cmp rcx, [r14+0x5c]
je history_found
history_next:
inc esi
jmp history_loop
history_found:
add rax, 8
mov [rsp+0x30], rax
mov ecx, [rax]
test ecx, ecx
js structure_next
cmp ecx, 0x7f800000
jae structure_next
mov edx, [r15+0x4c1c]
test edx, edx
js structure_next
cmp edx, 0x7f800000
jae structure_next
mov [rsp+0x44], edx
movss xmm0, [r15+0x4c1c]
subss xmm0, [rax]
ucomiss xmm0, [r14+4]
jb structure_next
lea rsi, [r15+0x3cc8]
mov ebp, [rsi+0x28]
test ebp, ebp
jle structure_next
cmp ebp, 0x10000
ja structure_next
mov rdi, [rsi]
test rdi, rdi
je structure_next
lea rbx, [rsi+0x10]
mov rax, [rsi+0x20]
test rax, rax
cmovne rbx, rax
mov [rsp+0x80], rbx
mov [rsp+0x88], rdi
mov [rsp+0x90], ebp
xor esi, esi
missing_loop:
cmp esi, ebp
jae structure_next
bt dword ptr [rbx], esi
jnc missing_next
imul rax, rsi, 24
lea rdi, [rax+rdi]
mov rcx, [rdi]
test rcx, rcx
je missing_next_restore
mov rax, [rdi+8]
test rax, rax
je missing_next_restore
test byte ptr [rax], 1
je missing_next_restore
movzx ecx, word ptr [rax+2]
and ecx, 0x7fff
cmp ecx, 0x7ffe
jae missing_next_restore
mov rcx, [rdi]
{call("player_ship")}
test al, al
je missing_next_restore
mov rcx, [rdi]
{call("docked")}
test al, al
jne missing_next_restore
mov rdx, [rdi]
mov rcx, r15
{call("sea_count")}
test eax, eax
je eligible
missing_next_restore:
mov rdi, [rsp+0x88]
missing_next:
inc esi
jmp missing_loop
eligible:
mov rcx, r15
mov rdx, [rsp+0x38]
{call("pending_coin")}
cmp eax, [rsp+0x40]
jl done
mov dword ptr [rsp+0x98], 0
xor esi, esi
grant_loop:
cmp esi, [rsp+0x90]
jae grants_done
mov rbx, [rsp+0x80]
bt dword ptr [rbx], esi
jnc grant_next
imul rax, rsi, 24
mov rdi, [rsp+0x88]
add rdi, rax
mov rcx, [rdi]
test rcx, rcx
je grant_next
mov rax, [rdi+8]
test rax, rax
je grant_next
test byte ptr [rax], 1
je grant_next
{call("player_ship")}
test al, al
je grant_next
mov rax, [rdi]
mov [rsp+0xa0], rax
mov rax, [rdi+8]
mov [rsp+0xa8], rax
movzx ecx, word ptr [rax+2]
mov edx, ecx
and edx, 0x7fff
cmp edx, 0x7ffe
jae grant_next
lea edx, [rcx+1]
xor dx, cx
and dx, 0x7fff
xor dx, cx
mov [rax+2], dx
lea rdx, [rsp+0xa0]
mov rcx, r15
{call("grant")}
cmp al, 9
je grant_next
inc dword ptr [rsp+0x98]
grant_next:
inc esi
jmp grant_loop
grants_done:
cmp dword ptr [rsp+0x98], 0
je done
mov rax, [rsp+0x30]
mov edx, [rsp+0x44]
mov [rax], edx
mov rcx, r15
mov rdx, [rsp+0x38]
mov r8d, [rsp+0x40]
xor r9d, r9d
mov byte ptr [rsp+0x20], 1
{call("spend")}
jmp done
structure_next:
add r12, 16
jmp structure_loop
done:
add rsp, 0xb8
pop r15
pop r14
pop r13
pop r12
pop rdi
pop rsi
pop rbp
pop rbx
ret
"""
ks = Ks(KS_ARCH_X86, KS_MODE_64)
CODE = bytes(ks.asm(ASM, pe.base + CAVE)[0])
PROLOGUE_CODE = bytes(ks.asm(PROLOGUE, pe.base + CAVE)[0])
assert len(CODE) <= 0x1C00
# Unwind codes: ALLOC_LARGE (one uint16 slot), then PUSH_NONVOL in reverse.
_pushes = [(1, 3), (2, 5), (3, 6), (4, 7),
           (6, 12), (8, 13), (10, 14), (12, 15)]
UNWIND_CODE = bytes([1, len(PROLOGUE_CODE), 10, 0,
                     len(PROLOGUE_CODE), 1]) + struct.pack("<H", 0xB8 // 8)
UNWIND_CODE += b"".join(bytes([offset, reg << 4])
                       for offset, reg in reversed(_pushes))
assert len(UNWIND_CODE) == 24
PATCHES = [
    make_patch("sea_shrine_auto_repurchase_controller_registration", SITE,
               bytes(ks.asm(f"lea rax, [rip+{CAVE-(SITE+7):#x}]",
                            pe.base + SITE)[0])),
    make_patch("sea_shrine_auto_repurchase_helper", CAVE, CODE),
    make_patch("sea_shrine_auto_repurchase_unwind", UNWIND, UNWIND_CODE),
]
RUNTIME_FUNCTIONS = [(CAVE, CAVE + len(CODE), UNWIND)]


def verify(image, registration_target=None):
    from sea_renew_verify import verify_helper
    for patch in PATCHES:
        a = patch["offset"]
        expected = bytes.fromhex(patch["after"])
        if patch['rva'] == SITE and registration_target is not None:
            expected = bytes(ks.asm(f'lea rax, [rip+{registration_target-(SITE+7):#x}]',pe.base+SITE)[0])
        assert image[a:a + len(expected)] == expected
    return verify_helper(CODE)


if __name__ == "__main__":
    from sea_renew_verify import verify_helper
    import json
    print(json.dumps(verify_helper(CODE), ensure_ascii=False, indent=2))
