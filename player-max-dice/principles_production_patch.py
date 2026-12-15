"""Player camp scope for Production Enhancement and the Gambling Den pool.

Only builds byte patches; never touches the installed executable or a save.
The native property-modifier virtual functions, prices, payment and expiry
controller are retained.  New code is version-locked to the verified image.
"""
import struct
import inspect_pe as pe
from keystone import Ks, KS_ARCH_X86, KS_MODE_64
from patch_storage import make_patch

BASE=0xBA44000
UNWIND=0xBA4E000
FIND=BASE
COUNT=BASE+0x200
REFRESH=BASE+0x400
SYNC=BASE+0x600
NORMALIZE=BASE+0x800
GET_MODEL=BASE+0xA00
SYNC_ENTRY=BASE+0xC00
PULL_ENTRY=BASE+0xE00
LIFECYCLE=BASE+0x1000
INIT=BASE+0x1200
EXPIRE_REFRESH=BASE+0x1400
SELECT_SCOPE=BASE+0x1600
APPLY_FILTER=BASE+0x1800

ks=Ks(KS_ARCH_X86,KS_MODE_64)
PATCHES=[]
RUNTIME_FUNCTIONS=[]
FUNCTIONS={}
_rip={}

def addr(rva):return pe.base+rva
def lea(reg,rva):
    marker=0x10000000+len(_rip)*16
    _rip[marker]=rva
    return f'lea {reg}, [rip + {marker}]'

PUSHES=('rbx','rsi','rdi','r12','r13','r14','r15')
PROLOG='\n'.join('push '+r for r in PUSHES)+'\nsub rsp, 0x40\n'
EPILOG='add rsp, 0x40\n'+'\n'.join('pop '+r for r in reversed(PUSHES))+'\nret'

def emit(name,rva,body,frame=True):
    asm=(PROLOG if frame else '')+body+('\nfinished:\n'+EPILOG if frame else '')
    code=bytearray(ks.asm(asm,addr=addr(rva))[0])
    for i in pe.md.disasm(bytes(code),addr(rva)):
        for o in i.operands:
            if o.type==pe.capstone.x86.X86_OP_MEM and o.mem.base==pe.capstone.x86.X86_REG_RIP and o.mem.disp in _rip:
                target=addr(_rip[o.mem.disp]); off=i.address-addr(rva)+i.disp_offset
                struct.pack_into('<i',code,off,target-i.address-i.size)
    code=bytes(code)
    assert len(code)<=0x200,(name,len(code))
    FUNCTIONS[name]={'rva':rva,'code':code,'assembly':asm}
    PATCHES.append(make_patch('principles_'+name,rva,code))
    if frame:
        u=UNWIND+0x20*len(RUNTIME_FUNCTIONS)
        # Seven nonvolatile pushes, then 64-byte local/shadow allocation.
        unwind=bytes([1,15,8,0,15,0x72,11,0xF0,9,0xE0,7,0xD0,5,0xC0,3,0x70,2,0x60,1,0x30])
        assert code[:15]==bytes.fromhex('53565741544155415641574883ec40')
        PATCHES.append(make_patch('principles_'+name+'_unwind',u,unwind))
        RUNTIME_FUNCTIONS.append((rva,rva+len(code),u))

def player(reg,fail):
    return f'''test {reg}, {reg}
jz {fail}
mov rax, qword ptr [{reg}+0x2a8]
test rax, rax
jz owner_{fail}_{reg}
cmp byte ptr [rax+0x59], 0
je {fail}
owner_{fail}_{reg}:
'''

# Leaf: RCX building -> RAX first Gambling Den decoration, or zero.
# Use native UClass ancestry rather than a vtable identity assumption.
emit('find_gambling',FIND,f'''
test rcx, rcx
jz absent
mov rax, qword ptr [rcx+0x328]
test rax, rax
jz absent
mov r8, qword ptr [rax]
movsxd r9, dword ptr [rax+8]
test r9, r9
jle absent
test r8, r8
jz absent
lea r9, [r8+r9*8]
{lea('r10',0xAF22228)}
mov r10, qword ptr [r10]
test r10, r10
jz absent
movsxd rdx, dword ptr [r10+0x38]
add r10, 0x30
next_effect:
mov rax, qword ptr [r8]
test rax, rax
jz next_pointer
mov r11, qword ptr [rax+0x10]
cmp edx, dword ptr [r11+0x38]
jg next_pointer
mov r11, qword ptr [r11+0x30]
cmp qword ptr [r11+rdx*8], r10
je found
next_pointer:
add r8, 8
cmp r8, r9
jb next_effect
absent:
xor eax, eax
found:
ret
''',False)

emit('global_dice_count',COUNT,f'''
mov rdi, rcx
mov rsi, rdx
xor ebx, ebx
{player('rsi','result')}
test rdi, rdi
jz result
mov r12, qword ptr [rdi+0x1928]
movsxd r13, dword ptr [rdi+0x1930]
test r13, r13
jle result
test r12, r12
jz result
shl r13, 4
add r13, r12
next_source:
mov rcx, qword ptr [r12]
test rcx, rcx
jz advance
mov rax, qword ptr [r12+8]
test rax, rax
jz advance
test byte ptr [rax], 1
jz advance
call {addr(0x5B48300)}
test al, al
jz advance
mov rcx, qword ptr [r12]
call {addr(FIND)}
test rax, rax
jz advance
movsxd rax, dword ptr [rax+0x38]
test rax, rax
jle advance
add rbx, rax
cmp rbx, 0x15555555
jbe advance
mov ebx, 0x15555555
jmp result
advance:
add r12, 16
cmp r12, r13
jb next_source
result:
mov eax, ebx
jmp finished
''')

# Queue all valid player-camp buildings through the game's deduplicating API.
# This does not toggle the unrelated persistent model+33D0 flag.
emit('refresh_player_camps',REFRESH,f'''
mov rdi, rcx
test rdi, rdi
jz finished
mov r12, qword ptr [rdi+0x1898]
movsxd r13, dword ptr [rdi+0x18a0]
test r13, r13
jle finished
test r12, r12
jz finished
shl r13, 4
add r13, r12
camp:
mov rsi, qword ptr [r12]
test rsi, rsi
jz next_camp
mov rax, qword ptr [r12+8]
test rax, rax
jz next_camp
test byte ptr [rax], 1
jz next_camp
{player('rsi','next_camp')}
mov rax, qword ptr [rsi+0x2e8]
test rax, rax
jz next_camp
mov r14, qword ptr [rax+0x220]
movsxd r15, dword ptr [rax+0x228]
test r15, r15
jle next_camp
test r14, r14
jz next_camp
shl r15, 4
add r15, r14
building:
mov rsi, qword ptr [r14]
test rsi, rsi
jz next_building
mov rax, qword ptr [r14+8]
test rax, rax
jz next_building
test byte ptr [rax], 1
jz next_building
{player('rsi','next_building')}
lea rcx, [rdi+0x2080]
mov rdx, r14
call {addr(0x5B04DE0)}
next_building:
add r14, 16
cmp r14, r15
jb building
next_camp:
add r12, 16
cmp r12, r13
jb camp
jmp finished
''')

# RCX=model, RDX=source building. Preserve the exact previously paid payload.
# Paused dens also receive the pool state, as in native local synchronization.
emit('synchronize_gambling_pool',SYNC,f'''
mov rdi, rcx
mov rsi, rdx
{player('rsi','finished')}
mov rcx, rsi
call {addr(FIND)}
test rax, rax
jz finished
mov rbx, qword ptr [rsi+0x328]
mov r12, qword ptr [rdi+0x1928]
movsxd r13, dword ptr [rdi+0x1930]
test r13, r13
jle refresh
test r12, r12
jz refresh
shl r13, 4
add r13, r12
source:
mov rsi, qword ptr [r12]
test rsi, rsi
jz advance
mov rax, qword ptr [r12+8]
test rax, rax
jz advance
test byte ptr [rax], 1
jz advance
{player('rsi','advance')}
mov rcx, rsi
call {addr(FIND)}
test rax, rax
jz advance
mov rdx, qword ptr [rsi+0x328]
movups xmm0, xmmword ptr [rbx+0x18]
movups xmmword ptr [rdx+0x18], xmm0
mov eax, dword ptr [rbx+0x28]
mov dword ptr [rdx+0x28], eax
advance:
add r12, 16
cmp r12, r13
jb source
refresh:
mov rcx, rdi
call {addr(REFRESH)}
jmp finished
''')

# Loading/new-den activation: keep the available active pool with the latest
# finite deadline, with stable model-array order for ties. Never reroll or pay.
emit('normalize_loaded_pool',NORMALIZE,f'''
mov rdi, rcx
xor ebx, ebx
mov r12, qword ptr [rdi+0x1928]
movsxd r13, dword ptr [rdi+0x1930]
test r13, r13
jle result
test r12, r12
jz result
shl r13, 4
add r13, r12
source:
mov rsi, qword ptr [r12]
test rsi, rsi
jz advance
mov rax, qword ptr [r12+8]
test rax, rax
jz advance
test byte ptr [rax], 1
jz advance
mov rcx, rsi
call {addr(0x5B48300)}
test al, al
jz advance
mov rcx, rsi
call {addr(FIND)}
test rax, rax
jz advance
mov rdx, qword ptr [rsi+0x328]
cmp word ptr [rdx+0x1c], 0x0101
jne advance
mov eax, dword ptr [rdx+0x18]
and eax, 0x7f800000
cmp eax, 0x7f800000
je advance
movss xmm0, dword ptr [rdx+0x18]
ucomiss xmm0, dword ptr [rdi+0x4c1c]
jb advance
jp advance
test rbx, rbx
jz select
ucomiss xmm0, dword ptr [rsp+0x20]
jbe advance
select:
mov rbx, rsi
movss dword ptr [rsp+0x20], xmm0
advance:
add r12, 16
cmp r12, r13
jb source
result:
test rbx, rbx
jz finished
mov rcx, rdi
mov rdx, rbx
call {addr(SYNC)}
jmp finished
''')

emit('building_model',GET_MODEL,f'''
{player('rcx','none')}
call {addr(0x5C74960)}
test rax, rax
jz finished
mov rcx, rax
call {addr(0x396AD90)}
test rax, rax
jz finished
mov rcx, rax
call {addr(0x5E3FD60)}
jmp finished
none:
xor eax, eax
jmp finished
''')

emit('sync_entry',SYNC_ENTRY,f'''
test rcx, rcx
jz finished
mov rsi, qword ptr [rcx]
test rsi, rsi
jz finished
mov rax, qword ptr [rcx+8]
test rax, rax
jz finished
test byte ptr [rax], 1
jz finished
mov rcx, rsi
call {addr(GET_MODEL)}
test rax, rax
jz finished
mov rcx, rax
mov rdx, rsi
call {addr(SYNC)}
jmp finished
''')

emit('pull_entry',PULL_ENTRY,f'''
call {addr(GET_MODEL)}
test rax, rax
jz finished
mov rcx, rax
call {addr(NORMALIZE)}
jmp finished
''')

emit('principle_lifecycle_refresh',LIFECYCLE,f'''
mov rdi, rcx
call {addr(0x5B6FC80)}
mov ebx, eax
test al, al
jz result
mov rcx, rdi
call {addr(REFRESH)}
result:
mov eax, ebx
jmp finished
''')

emit('load_init',INIT,f'''
mov rdi, rcx
call {addr(0x5B59CD0)}
mov rbx, rax
cmp byte ptr [rdi+0x24], 0
je result
mov rcx, rdi
call {addr(NORMALIZE)}
mov rcx, rdi
call {addr(0xBA49400)}
mov rcx, rdi
call {addr(REFRESH)}
result:
mov rax, rbx
jmp finished
''')

# Native expiry continues doing its local queue/notifications; add global dirty
# also when renewal failed, retaining native live R9 weak-reference bitmask.
emit('expiry_refresh',EXPIRE_REFRESH,f'''
mov rbx, rdx
mov qword ptr [rsp+0x20], r9
mov rcx, r15
call {addr(REFRESH)}
mov rax, qword ptr [rbx+0x2e8]
mov r9, qword ptr [rsp+0x20]
jmp finished
''')

# Called instead of mov rax,[rcx+2e8] in native property aggregation.
# Model was saved in the original caller's entry home slot (+78 after call).
emit('property_scope',SELECT_SCOPE,f'''
mov rax, qword ptr [rcx+0x2e8]
test rax, rax
jz done
mov r10, qword ptr [rcx+0x2a8]
test r10, r10
jz camp_owned
cmp byte ptr [r10+0x59], 0
je done
camp_owned:
mov r10, qword ptr [r9+0x2a8]
test r10, r10
jz target_owned
cmp byte ptr [r10+0x59], 0
je done
target_owned:
mov r10, qword ptr [rsp+0x78]
lea rax, [r10+0x16e8]
done:
ret
''',False)

# Native call's fifth parameter stays at the same stack offset through a tail
# jump. Other decoration types retain their original same-camp scope.
emit('property_virtual_filter',APPLY_FILTER,f'''
{lea('r10',0x953E0F8)}
cmp rax, r10
je invoke
{lea('r10',0x9545E60)}
cmp rax, r10
je invoke
mov r10, qword ptr [r8+0x2f8]
mov r11, qword ptr [r9+0x2f8]
test r10, r10
jz skip
test r11, r11
jz skip
mov r10, qword ptr [r10+0x10]
cmp r10, qword ptr [r11+0x10]
jne skip
invoke:
jmp qword ptr [rax+0x2b8]
skip:
ret
''',False)

def branch(name,site,target,size,call=False):
    assert size>=5
    PATCHES.append(make_patch('principles_'+name,site,(b'\xe8' if call else b'\xe9')+struct.pack('<i',target-site-5)+b'\x90'*(size-5)))

branch('global_count_entry',0x5B511B0,COUNT,6)
branch('global_sync_entry',0x5B46810,SYNC_ENTRY,5)
branch('global_pull_entry',0x5B46B70,PULL_ENTRY,6)
branch('property_scope_call',0x5B5F83A,SELECT_SCOPE,7,True)
branch('property_virtual_call',0x5B5F945,APPLY_FILTER,6,True)
# Full native availability includes player, paused/destroyed and camp-link gates.
branch('property_available_source',0x5B5F8BB,0x5B48300,5,True)
for site in (0x5B56F6E,0x5B58949,0x5B58A2E,0x5B58C2C):
    assert pe.data[pe.raw(site)]==0xE8
    branch(f'lifecycle_{site:x}',site,LIFECYCLE,5,True)
branch('expiry_global_dirty',0x5B57785,EXPIRE_REFRESH,7,True)
init_site=0x108A145
PATCHES.append(make_patch('principles_load_callback',init_site,b'\x48\x8d\x05'+struct.pack('<i',INIT-init_site-7)))

assert max(v['rva']+len(v['code']) for v in FUNCTIONS.values())<BASE+0x3000
assert max(u+0x20 for _,_,u in RUNTIME_FUNCTIONS)<UNWIND+0x400

def verify(image):
    from principles_production_verify import verify as run
    return run(image)

if __name__=='__main__':
    import json,hashlib
    print(json.dumps({k:{'rva':hex(v['rva']),'size':len(v['code']),'sha256':hashlib.sha256(v['code']).hexdigest()} for k,v in FUNCTIONS.items()},indent=2))
