"""Completion refill and paid Freeport action sharing one unwindable dispatcher.

This wrapper does not change event states or save fields. It intercepts both
native Ended cleanup calls, plus the precise upstream group-detach branch,
and forwards each original callee exactly once.
The original Ended callback remains registered. Its
StateChanges dependency becomes DamageCommands, which itself depends on
StateChanges; all other original dependencies remain unchanged. A call returning
inside the dedicated Freeport UI helper uses RCX=model, RDX=active event instead.
That branch updates event preview HP/supplies and invokes the original event
crew increment after actual hiring; it never calls Ended or exits the menu.
"""
import struct

import inspect_pe as pe
from keystone import Ks, KS_ARCH_X86, KS_MODE_64
from patch_storage import make_patch

CAVE, LIMIT, UNWIND = 0xBA40600, 0xBA40C00, 0xBA41D40
REGISTRATION, DEPENDENCY = 0x106BA1D, 0x106B949
ORIGINAL, PLAYER, NOTIFY = 0x5AA8990, 0x5C4B960, 0x5C36D50
CLEANUP, REPEAT, GROUP = 0x5AE20C0, 0x5ACAC70, 0x5AFAA10
AUTO_SITES = ((0x5AA91D8, CLEANUP), (0x5AA92EA, REPEAT), (0x5AA8DB6, GROUP))
REPAIR, CREW = 0xBA40C00, 0xBA41000
UI_START, UI_END = 0xBA3F900, 0xBA40000
ADD_EVENT_VALUE, CREW_PLAYER_TAG = 0x5C9CA20, 0xAF3BBF0
assert pe.data[pe.raw(REGISTRATION):pe.raw(REGISTRATION)+7] == bytes.fromhex('488d056ccfa304')
assert pe.data[pe.raw(DEPENDENCY):pe.raw(DEPENDENCY)+7] == bytes.fromhex('488d1528a9ec09')


def call(rva):
    return f'call {pe.base+rva:#x}'


def weak(source, offset, target, skip='next_event'):
    """Borrow a genuine weak pair; never manufacture a control block."""
    return f'''
mov {target}, [{source}+{offset:#x}]
test {target}, {target}
je {skip}
mov rax, [{source}+{offset+8:#x}]
test rax, rax
je {skip}
test byte ptr [rax], 1
je {skip}
'''


PROLOGUE = '''
push rbx
push rbp
push rsi
push rdi
push r12
push r13
push r14
push r15
sub rsp, 0x128
'''
# Windows x64: 8 pushes + allocation 0x128 align RSP before all calls.
# [rsp+0x30, rsp+0x110) is a fully zeroed 0xE0 CScriptContext. The resource
# weak reference at +0x20 borrows ShipData+0x78/+0x80, matching 5C254F0.
# Parent event/captain/ship objects remain alive until the original cleanup call.
ASM = PROLOGUE + f'''
mov r15, rcx
mov r14, rdx
mov r12, rdx
mov [rsp+0x118], r8
mov [rsp+0x120], r9
mov dword ptr [rsp+0x110], 0
mov rax, [rsp+0x168]
lea rcx, [rip+ui_start]
sub rax, rcx
cmp rax, {UI_END-UI_START}
jb manual_begin
mov rax, [rsp+0x168]
lea rcx, [rip+cleanup_return]
cmp rax, rcx
je cleanup_begin
lea rcx, [rip+repeat_return]
cmp rax, rcx
je repeat_begin
lea rcx, [rip+group_return]
cmp rax, rcx
jne finish
lea r13, [rip+group_original]
mov r14, r8
test r15, r15
je automatic_done
test r12, r12
je automatic_done
test r14, r14
je automatic_done
{weak('r12', 0, 'rbx', 'automatic_done')}
{weak('r14', 0, 'rsi', 'automatic_done')}
{weak('rbx', 0, 'rdx', 'automatic_done')}
{weak('rsi', 0x40, 'rcx', 'automatic_done')}
cmp rdx, rcx
jne automatic_done
jmp automatic_begin
repeat_begin:
lea r13, [rip+repeat_original]
jmp automatic_begin
cleanup_begin:
lea r13, [rip+cleanup_original]
automatic_begin:
test r15, r15
je automatic_done
test r14, r14
je automatic_done
{weak('r14', 0, 'rsi')}
cmp byte ptr [rsi+0x128], 5
jne automatic_done
jmp process_event
manual_begin:
mov dword ptr [rsp+0x110], 1
test r15, r15
je finish
test rdx, rdx
je finish
mov rsi, rdx
cmp byte ptr [rsi+0x128], 4
jne finish
cmp dword ptr [rsi+0x180], 0
jle finish
mov eax, [rsi+0x17c]
cmp eax, [rsi+0x180]
jl finish
process_event:
{weak('rsi', 0x40, 'rbx')}
{weak('rbx', 8, 'rbp')}
add rbp, 0x38
{weak('rbp', 0, 'rdi')}
cmp dword ptr [rdi+0xd4], 0
jle next_event
cmp dword ptr [rdi+0xd8], 0
jle next_event
{weak('rdi', 0x20, 'rcx')}
{weak('rdi', 0x60, 'rcx')}
mov rcx, rdi
{call(PLAYER)}
test al, al
je next_event
lea rdi, [rsp+0x30]
xor eax, eax
mov ecx, 28
rep stosq
mov rdi, [rbp]
mov rbx, [rdi+0x78]
test rbx, rbx
je context_ready
mov rax, [rdi+0x80]
test rax, rax
je context_ready
test byte ptr [rax], 1
je context_ready
mov [rsp+0x50], rbx
mov [rsp+0x58], rax
context_ready:
mov rcx, r15
mov rdx, rdi
cmp dword ptr [rsp+0x110], 0
je health_target_ready
lea rdx, [rsi+0xa8]
health_target_ready:
lea r8, [rsp+0x30]
xor r9d, r9d
{call(REPAIR)}
test eax, eax
jle hire_crew
mov rcx, r15
mov rdx, rbp
xor r8d, r8d
{call(NOTIFY)}
hire_crew:
cmp dword ptr [rsp+0x110], 0
je crew_target_ready
mov rax, qword ptr [rip+crew_player_tag]
test rax, rax
je supplies
mov [rsp+0x118], rax
crew_target_ready:
mov rcx, r15
mov rdx, rdi
lea r8, [rsp+0x30]
{call(CREW)}
test eax, eax
jle supplies
cmp dword ptr [rsp+0x110], 0
je crew_event_ready
mov r8d, eax
lea rdx, [rsp+0x118]
lea rcx, [rsi+0x150]
{call(ADD_EVENT_VALUE)}
crew_event_ready:
mov rcx, r15
mov rdx, rbp
mov r8d, 1
{call(NOTIFY)}
supplies:
mov rcx, r15
mov rdx, rdi
cmp dword ptr [rsp+0x110], 0
je supplies_target_ready
lea rdx, [rsi+0xa8]
supplies_target_ready:
lea r8, [rsp+0x30]
mov r9d, 2
{call(REPAIR)}
test eax, eax
jle next_event
mov rcx, r15
mov rdx, rbp
mov r8d, 2
{call(NOTIFY)}
next_event:
cmp dword ptr [rsp+0x110], 0
jne finish
automatic_done:
mov rcx, r15
mov rdx, r12
mov r8, [rsp+0x118]
mov r9, [rsp+0x120]
call r13
jmp epilogue
finish:
xor eax, eax
epilogue:
add rsp, 0x128
pop r15
pop r14
pop r13
pop r12
pop rdi
pop rsi
pop rbp
pop rbx
ret
ui_start = {pe.base+UI_START}
crew_player_tag = {pe.base+CREW_PLAYER_TAG}
cleanup_return = {pe.base+AUTO_SITES[0][0]+5}
repeat_return = {pe.base+AUTO_SITES[1][0]+5}
group_return = {pe.base+AUTO_SITES[2][0]+5}
cleanup_original = {pe.base+CLEANUP}
repeat_original = {pe.base+REPEAT}
group_original = {pe.base+GROUP}
'''
ks = Ks(KS_ARCH_X86, KS_MODE_64)
CODE = bytes(ks.asm(ASM, pe.base+CAVE)[0])
PROLOGUE_CODE = bytes(ks.asm(PROLOGUE, pe.base+CAVE)[0])
assert CAVE+len(CODE) <= LIMIT, len(CODE)
_pushes = [(1,3),(2,5),(3,6),(4,7),(6,12),(8,13),(10,14),(12,15)]
UNWIND_CODE = bytes([1,len(PROLOGUE_CODE),10,0,len(PROLOGUE_CODE),1])
UNWIND_CODE += struct.pack('<H', 0x128//8)
UNWIND_CODE += b''.join(bytes([offset, reg<<4]) for offset,reg in reversed(_pushes))
assert len(UNWIND_CODE) == 24
PATCHES = [
    make_patch('expedition_end_after_damage_dependency', DEPENDENCY,
        bytes(ks.asm(f'lea rdx, [rip+{0xAF37460-(DEPENDENCY+7):#x}]', pe.base+DEPENDENCY)[0])),
    *[make_patch('expedition_end_refill_'+label, site,
        bytes(ks.asm(f'call {pe.base+CAVE:#x}', pe.base+site)[0]))
        for label,(site,original) in zip(('cleanup_call','repeat_call','group_detach_call'), AUTO_SITES)],
    make_patch('expedition_end_refill_controller', CAVE, CODE),
    make_patch('expedition_end_refill_unwind', UNWIND, UNWIND_CODE),
]
RUNTIME_FUNCTIONS = [(CAVE,CAVE+len(CODE),UNWIND)]


def verify(image):
    from expedition_end_verify import verify_helper
    for patch in PATCHES:
        a = patch['offset']
        after = bytes.fromhex(patch['after'])
        assert bytes(image[a:a+len(after)]) == after
    return verify_helper(CODE)


if __name__ == '__main__':
    import json
    from expedition_end_verify import verify_helper
    print(json.dumps({'code_size':len(CODE), **verify_helper(CODE)}, ensure_ascii=False, indent=2))
