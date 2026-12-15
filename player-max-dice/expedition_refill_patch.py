"""Native Freeport health/supply purchases, after expedition damage settlement.

RCX=model, RDX=ShipData*, R8=borrowed full CScriptContext*, R9D=0 HP/2 supply.
Return EAX=points purchased. The caller owns the native change notification.
"""
import struct
import inspect_pe as pe
from keystone import Ks, KS_ARCH_X86, KS_MODE_64
from patch_storage import make_patch

CAVE = 0xBA40C00
UNWIND = 0xBA41D60
NATIVE = {"resource": 0xBA3F200, "pending": 0xBA3F800,
          "budget": 0x5C11550, "price": 0x5DF5FE0, "debit": 0x5C058D0}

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
sub rsp, 0xe8
"""
ASM = PROLOGUE + f"""
mov r15, rcx
mov r14, rdx
mov r13, r8
mov [rsp+0x30], r9d
mov dword ptr [rsp+0x34], 0
test rcx, rcx
jz done
test rdx, rdx
jz done
test r8, r8
jz done
test r9d, r9d
jz valid_mode
cmp r9d, 2
jne done
valid_mode:
lea r12, [r14+r9*8+0xd4]
mov eax, [r12]
test eax, eax
jle done
cmp eax, 0x1000000
ja done
mov edx, [r12+4]
test edx, edx
js done
cmp edx, eax
jge done
cmp dword ptr [r14+0xd8], 0
jle done
pxor xmm0, xmm0
movdqu [rsp+0x60], xmm0
movdqu [rsp+0x70], xmm0
movdqu [rsp+0x80], xmm0
movdqu [rsp+0x90], xmm0
movdqu [rsp+0xa0], xmm0
movdqu [rsp+0xb0], xmm0
movdqu [rsp+0xc0], xmm0
movdqu [rsp+0xd0], xmm0
mov dword ptr [rsp+0xd4], 0x3f800000
xor ebx, ebx
option_loop:
mov eax, [r12]
sub eax, [r12+4]
jle done
mov [rsp+0x38], eax
xor ebp, ebp
mov dword ptr [rsp+0x40], 0
mov edx, ebx
cmp dword ptr [rsp+0x30], 0
jne supply_option
mov dword ptr [rsp+0x44], 0x3fc00000
cmp ebx, 1
jne resolve
mov dword ptr [rsp+0x44], 0x40200000
jmp resolve
supply_option:
mov dword ptr [rsp+0x44], 0x3f800000
test ebx, ebx
jz resolve
add edx, 2
mov dword ptr [rsp+0x44], 0x40a00000
cmp ebx, 1
je resolve
mov dword ptr [rsp+0x44], 0x40000000
resolve:
mov rcx, r15
{call('resource')}
mov rsi, rax
test rax, rax
jz next_option
mov [rsp+0xa0], rax
cmp byte ptr [rax+0xb2], 0
je ordinary_budget
mov rcx, r15
mov rdx, rsi
{call('pending')}
jmp have_budget
ordinary_budget:
mov rcx, r15
mov rdx, r13
mov r8, rsi
mov r9d, 1
{call('budget')}
have_budget:
test eax, eax
js next_option
mov edi, eax
search:
cmp ebp, [rsp+0x38]
jge purchase
mov eax, [rsp+0x38]
sub eax, ebp
inc eax
shr eax, 1
add eax, ebp
mov [rsp+0x3c], eax
cvtsi2ss xmm0, eax
mulss xmm0, dword ptr [rsp+0x44]
cvttss2si eax, xmm0
neg eax
mov [rsp+0xa8], eax
lea rcx, [rsp+0x60]
mov rdx, r15
mov r8, r13
lea r9, [rsp+0xd0]
{call('price')}
test eax, eax
jg unaffordable
cmp eax, 0x80000000
je unaffordable
cmp eax, 0xc0000000
je unaffordable
neg eax
cmp eax, edi
ja unaffordable
mov ebp, [rsp+0x3c]
mov [rsp+0x40], eax
jmp search
unaffordable:
mov eax, [rsp+0x3c]
dec eax
mov [rsp+0x38], eax
jmp search
purchase:
test ebp, ebp
jz next_option
mov r9d, [rsp+0x40]
test r9d, r9d
jz apply_points
neg r9d
mov rcx, r15
mov rdx, r13
mov r8, rsi
{call('debit')}
test al, al
jz next_option
apply_points:
add [r12+4], ebp
add [rsp+0x34], ebp
next_option:
inc ebx
cmp ebx, 3
jl option_loop
done:
mov eax, [rsp+0x34]
add rsp, 0xe8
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
assert len(CODE) <= 0x400, len(CODE)
_pushes = [(1, 3), (2, 5), (3, 6), (4, 7), (6, 12), (8, 13), (10, 14), (12, 15)]
UNWIND_CODE = bytes([1, len(PROLOGUE_CODE), 10, 0, len(PROLOGUE_CODE), 1])
UNWIND_CODE += struct.pack('<H', 0xE8 // 8)
UNWIND_CODE += b''.join(bytes([offset, reg << 4]) for offset, reg in reversed(_pushes))
PATCHES = [make_patch('expedition_health_supply_paid_refill', CAVE, CODE),
           make_patch('expedition_health_supply_unwind', UNWIND, UNWIND_CODE)]
RUNTIME_FUNCTIONS = [(CAVE, CAVE + len(CODE), UNWIND)]

def verify(image):
    from expedition_refill_verify import verify_helper
    for p in PATCHES:
        expected = bytes.fromhex(p['after'])
        assert image[p['offset']:p['offset']+len(expected)] == expected
    return verify_helper(CODE)

if __name__ == '__main__':
    print('repair/supply helper:', len(CODE), 'bytes')
