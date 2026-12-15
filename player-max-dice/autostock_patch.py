"""Paid restocking to two inventory stacks for the five original shop menus.

No persistent cache or save writes. Flow FNames identify the original menus;
loaded resource MaximumAmount determines the target. Full original batches,
native expense modifiers, shared pending Coin budget and storage capacity apply.
"""
import hashlib
import struct
import inspect_pe as pe
from keystone import Ks, KS_ARCH_X86, KS_MODE_64
from patch_storage import make_patch

MAIN=0xBA4B000
BUY=0xBA4B800
CAPACITY=0xBA4BC00
RESOLVE=0xBA4C000
STRINGS=0xBA4D000
OFFERS=0xBA4DC00
SITE=0x1088B19
NAMES=[
 'DA_Resource_Raid_Tobacco','DA_Resource_Raid_Wine','DA_Resource_Raid_Lens',
 'DA_Resource_Raid_Grain','DA_Resource_Raid_Silver','DA_Resource_Raid_WhaleBlubber',
 'DA_Resource_Crew_Stew','DA_Resource_Crew_RoastBird','DA_Resource_Crew_CassavaBread',
 'DA_Resource_Crew_Booze','DA_Resource_Crew_Rum','DA_Resource_Crew_Boots',
 'DA_Resource_Crew_Slops','DA_Resource_Crew_FancyClothing',
 'FG_BountyHunterHallHireRookieMercenaryFlow','FG_BountyHunterHallHireSkilledMercenaryFlow',
 'FG_GrandMarketFoodFlow','FG_GrandMarketDrinksFlow','FG_GrandMarketClothingFlow']
# Three consecutive original choices per menu. All base prices are 50 Coin.
GOODS=[(0,200),(1,200),(2,200),(3,200),(4,75),(5,200),
       (6,400),(7,250),(8,250),(9,400),(10,400),(1,200),
       (11,300),(12,400),(13,40)]
STRING_DATA=b''.join((n+'\0').encode('utf-16-le').ljust(128,b'\0') for n in NAMES)
OFFER_DATA=b''.join(struct.pack('<II',*x) for x in GOODS)
assert len(STRING_DATA)==19*128 and STRINGS+len(STRING_DATA)<=OFFERS
ks=Ks(KS_ARCH_X86, KS_MODE_64)
def call(r):return f'call {pe.base+r:#x}'
PUSH='push rbx;push rbp;push rsi;push rdi;push r12;push r13;push r14;push r15;'
POP='pop r15;pop r14;pop r13;pop r12;pop rdi;pop rsi;pop rbp;pop rbx;ret;'
MAIN_PROLOGUE=PUSH+'sub rsp,0xa8;'
MAIN_ASM=MAIN_PROLOGUE+f'''
mov r15,rcx
{call(0xBA40000)}
cmp qword ptr [r15+0x18],0
je done
mov rcx,r15
{call(0x5C04F60)}
test al,al
jz done
mov rcx,r15
{call(0x5B8BAB0)}
test al,al
jnz done
{call(0x593E330)}
mov [rsp+0x30],rax
xor esi,esi
names_loop:
lea rdx,[rip+names]
mov eax,esi
add eax,14
shl eax,7
add rdx,rax
lea rcx,[rsp+rsi*8+0x40]
xor r8d,r8d
{call(0x143C6A0)}
inc esi
cmp esi,5
jb names_loop
mov r12,[r15+0x1928]
mov r13d,[r15+0x1930]
test r12,r12
jz done
cmp r13d,0x10000
ja done
shl r13,4
add r13,r12
building_loop:
cmp r12,r13
jae done
mov rcx,[r12]
test rcx,rcx
jz building_next
mov rax,[r12+8]
test rax,rax
jz building_next
test byte ptr [rax],1
jz building_next
mov rax,[rcx+0x2a8]
test rax,rax
jz owner_ok
cmp byte ptr [rax+0x59],0
je building_next
owner_ok:
{call(0x5B48300)}
test al,al
jz building_next
mov rax,[r12]
mov rax,[rax+0x328]
test rax,rax
jz building_next
mov rbx,[rax]
mov ebp,[rax+8]
test rbx,rbx
jz building_next
cmp ebp,0x100
ja building_next
lea rbp,[rbx+rbp*8]
effect_loop:
cmp rbx,rbp
jae building_next
mov rax,[rbx]
test rax,rax
jz effect_next
mov rcx,[rax+0x10]
cmp rcx,[rsp+0x30]
jne effect_next
mov rdi,[rax+0x28]
mov r14d,[rax+0x30]
test rdi,rdi
jz effect_next
cmp r14d,0x100
ja effect_next
imul r14,r14,0x90
add r14,rdi
flow_loop:
cmp rdi,r14
jae effect_next
cmp byte ptr [rdi],0
jne flow_next
cmp dword ptr [rdi+4],0
jne flow_next
mov eax,[rdi+0x10]
sub eax,[rdi+0x3c]
jnz flow_next
mov rsi,[rdi+0x88]
test rsi,rsi
jz flow_next
cmp byte ptr [rip+gc],0
je flow_name
mov rcx,rsi
{call(0x156A490)}
flow_name:
mov rax,[rsi+0x18]
xor esi,esi
match_loop:
cmp dword ptr [rsp+rsi*8+0x40],0
je match_next
cmp rax,[rsp+rsi*8+0x40]
je match_found
match_next:
inc esi
cmp esi,5
jb match_loop
jmp flow_next
match_found:
imul esi,esi,3
lea eax,[rsi+3]
mov [rsp+0x38],eax
offer_loop:
mov rcx,r15
mov edx,esi
{call(BUY)}
inc esi
cmp esi,[rsp+0x38]
jb offer_loop
flow_next:
add rdi,0x90
jmp flow_loop
effect_next:
add rbx,8
jmp effect_loop
building_next:
add r12,16
jmp building_loop
done:
add rsp,0xa8
'''+POP

# RCX=model, EDX=original offer index. The native price helper gets a zeroed
# CActionChangeItems with the audited empty provider/operator and config x1.
BUY_PROLOGUE=PUSH+'sub rsp,0xf8;'
BUY_ASM=BUY_PROLOGUE+f'''
mov r15,rcx
cmp edx,15
jae done
lea rax,[rip+offers]
mov ebx,[rax+rdx*8+4]
mov edx,[rax+rdx*8]
{call(RESOLVE)}
mov r14,rax
test rax,rax
jz done
cmp byte ptr [rax+0xb2],0
jne done
cvttss2si r13d,dword ptr [rax+0xbc]
test r13d,r13d
jle done
cmp r13d,0x1000000
ja done
shl r13d,1
mov rcx,r15
xor edx,edx
{call(0xBA3F200)}
mov r12,rax
test rax,rax
jz done
cmp byte ptr [rax+0xb2],0
je done
pxor xmm0,xmm0
movdqu [rsp+0x60],xmm0
movdqu [rsp+0x70],xmm0
movdqu [rsp+0x80],xmm0
movdqu [rsp+0x90],xmm0
movdqu [rsp+0xa0],xmm0
movdqu [rsp+0xb0],xmm0
movdqu [rsp+0xc0],xmm0
movdqu [rsp+0xd0],xmm0
movdqu [rsp+0xe0],xmm0
mov [rsp+0xa0],r12
mov dword ptr [rsp+0xa8],-50
mov dword ptr [rsp+0xd4],0x3f800000
mov dword ptr [rsp+0x38],256
purchase_loop:
mov rcx,r15
mov rdx,r14
mov r8d,1
{call(0x5B4EB60)}
test eax,eax
js done
cmp eax,r13d
jge done
mov [rsp+0x34],eax
lea rcx,[rsp+0x60]
mov rdx,r15
lea r8,[rsp+0xe0]
lea r9,[rsp+0xd0]
{call(0x5DF5FE0)}
test eax,eax
jg done
cmp eax,0xc0000000
je done
cmp eax,0x80000000
je done
neg eax
mov ebp,eax
mov rcx,r15
mov rdx,r12
{call(0xBA3F800)}
cmp eax,ebp
jl done
mov rcx,r15
mov rdx,r14
mov r8d,ebx
{call(CAPACITY)}
test al,al
jz done
test ebp,ebp
jz paid
mov rcx,r15
mov rdx,r12
mov r8d,ebp
xor r9d,r9d
mov byte ptr [rsp+0x20],1
{call(0x5B62350)}
test eax,eax
jnz done
paid:
mov rcx,r15
mov rdx,r14
mov r8d,ebx
xor r9d,r9d
{call(0x5B456F0)}
test eax,eax
jnz done
mov rcx,r15
mov rdx,r14
mov r8d,1
{call(0x5B4EB60)}
cmp eax,[rsp+0x34]
jle done
dec dword ptr [rsp+0x38]
jnz purchase_loop
done:
add rsp,0xf8
'''+POP

# Read-only room preflight over exactly the native reward destination classes.
# Original deposit traverses mask1 both dock flags, then mask2/4 flagfalse.
CAPACITY_PROLOGUE=PUSH+'sub rsp,0x28;'
CAPACITY_ASM=CAPACITY_PROLOGUE+f'''
mov r15,rcx
mov r14,rdx
mov ebp,r8d
mov r12d,r8d
mov rbx,[rcx+0x1858]
mov esi,[rcx+0x1860]
test rbx,rbx
jz no
cmp esi,0x100000
ja no
shl rsi,4
add rsi,rbx
next:
cmp rbx,rsi
jae scanned
mov rcx,[rbx]
test rcx,rcx
jz advance
mov rax,[rbx+8]
test rax,rax
jz advance
test byte ptr [rax],1
jz advance
cmp qword ptr [rcx+0x208],0
je advance
{call(0x5C7B420)}
test al,al
jz advance
mov rcx,rbx
mov edx,1
xor r8d,r8d
{call(0x5B5C600)}
test al,al
jnz eligible
mov rcx,[rbx]
{call(0x5C7B620)}
test al,al
jnz advance
mov rcx,rbx
mov edx,6
xor r8d,r8d
{call(0x5B5C600)}
test al,al
jz advance
eligible:
mov rcx,[rbx]
mov rcx,[rcx+0x208]
mov rdx,r14
mov r8d,r12d
mov r9d,1
{call(0x5D83680)}
test eax,eax
jle advance
mov edi,eax
mov rcx,[rbx]
mov rax,[rcx+0x2f8]
test rax,rax
jz no
cmp qword ptr [rax+0x10],0
je no
mov rax,[rax+0x18]
test rax,rax
jz no
test byte ptr [rax],1
jz no
{call(0x5C7B400)}
test al,al
jnz no
sub ebp,edi
xor eax,eax
test ebp,ebp
cmovs ebp,eax
advance:
add rbx,16
jmp next
scanned:
test ebp,ebp
jnz no
yes:
mov eax,1
jmp done
no:
xor eax,eax
done:
add rsp,0x28
'''+POP

# Same loaded ItemTradeDataList lookup as the proven expedition resolver.
RESOLVE_PROLOGUE='push rbx;push rsi;push rdi;sub rsp,0x30;'
RESOLVE_ASM=RESOLVE_PROLOGUE+f'''
mov [rsp+0x28],edx
cmp edx,14
jae none
mov rcx,[rcx+0x18]
test rcx,rcx
jz none
{call(0x5E880F0)}
test rax,rax
jz none
lea rsi,[rax+0x108]
mov eax,[rsi+8]
test eax,eax
jle none
cmp eax,4096
ja none
cmp eax,[rsi+0x28]
jne none
cmp qword ptr [rsi],0
je none
cmp qword ptr [rsi+0x20],0
jne bits_ok
cmp eax,128
ja none
bits_ok:
mov eax,[rsp+0x28]
shl eax,7
lea rdx,[rip+names]
add rdx,rax
lea rcx,[rsp+0x20]
xor r8d,r8d
{call(0x143C6A0)}
cmp dword ptr [rsp+0x20],0
je none
xor edi,edi
next:
cmp edi,[rsi+0x28]
jae none
mov rax,[rsi+0x20]
lea rcx,[rsi+0x10]
test rax,rax
cmovz rax,rcx
bt dword ptr [rax],edi
jnc advance
imul eax,edi,96
add rax,[rsi]
mov rbx,[rax]
test rbx,rbx
jz advance
cmp byte ptr [rip+gc],0
je compare
mov rcx,rbx
{call(0x156A490)}
compare:
mov rax,[rsp+0x20]
cmp [rbx+0x18],rax
je found
advance:
inc edi
jmp next
found:
mov rax,rbx
jmp done
none:
xor eax,eax
done:
add rsp,0x30
pop rdi
pop rsi
pop rbx
ret
'''

def assemble(asm,rva):
    targets={'names':STRINGS,'offers':OFFERS,'gc':0xAD29438}
    for i,k in enumerate(targets):asm=asm.replace('[rip+'+k+']',f'[rip+{0x11223340+i:#x}]')
    code=bytearray(ks.asm(asm,pe.base+rva)[0])
    for ins in pe.md.disasm(bytes(code),pe.base+rva):
        for i,target in enumerate(targets.values()):
            if any(op.type==3 and op.mem.disp==0x11223340+i for op in ins.operands):
                struct.pack_into('<i',code,ins.address-pe.base-rva+ins.disp_offset,
                                 pe.base+target-ins.address-ins.size)
    return bytes(code)

def unwind(prologue,frame):
    n=len(ks.asm(prologue)[0]);pushes=[(1,3),(2,5),(3,6),(4,7),(6,12),(8,13),(10,14),(12,15)]
    if frame>128:out=bytes([1,n,10,0,n,1])+struct.pack('<H',frame//8)
    else:out=bytes([1,n,9,0,n,((frame-8)//8)<<4|2])
    out+=b''.join(bytes([o,r<<4]) for o,r in reversed(pushes))
    return out.ljust((len(out)+3)&~3,b'\0')

CODE=assemble(MAIN_ASM,MAIN)
BUY_CODE=assemble(BUY_ASM,BUY)
CAPACITY_CODE=assemble(CAPACITY_ASM,CAPACITY)
RESOLVE_CODE=assemble(RESOLVE_ASM,RESOLVE)
assert len(CODE)<=BUY-MAIN
assert len(BUY_CODE)<=CAPACITY-BUY
assert len(CAPACITY_CODE)<=RESOLVE-CAPACITY
assert len(RESOLVE_CODE)<0x400
HELPERS=[('controller',MAIN,CODE,0xBA4EC00,unwind(MAIN_PROLOGUE,0xA8)),
 ('purchase',BUY,BUY_CODE,0xBA4EC40,unwind(BUY_PROLOGUE,0xF8)),
 ('capacity',CAPACITY,CAPACITY_CODE,0xBA4EC80,unwind(CAPACITY_PROLOGUE,0x28)),
 ('resource',RESOLVE,RESOLVE_CODE,0xBA4ECC0,bytes([1,7,4,0,7,0x52,3,0x70,2,0x60,1,0x30]))]
PATCHES=[make_patch('sea_shrine_auto_repurchase_controller_registration',SITE,
 bytes(ks.asm(f'lea rax,[rip+{MAIN-SITE-7:#x}]',pe.base+SITE)[0]))]
RUNTIME_FUNCTIONS=[]
for name,rva,code,uw,info in HELPERS:
    PATCHES.extend([make_patch('autostock_'+name,rva,code),make_patch('autostock_'+name+'_unwind',uw,info)])
    RUNTIME_FUNCTIONS.append((rva,rva+len(code),uw))
PATCHES.extend([make_patch('autostock_names',STRINGS,STRING_DATA),make_patch('autostock_offers',OFFERS,OFFER_DATA)])
CODE_SHA256={'autostock_'+n:hashlib.sha256(c).hexdigest() for n,r,c,u,w in HELPERS}

def verify(image):
    for p in PATCHES:
        assert image[p['offset']:p['offset']+len(bytes.fromhex(p['after']))]==bytes.fromhex(p['after'])
    from autostock_verify import verify_helpers
    return verify_helpers()

if __name__=='__main__':print([(n,len(c)) for n,r,c,u,w in HELPERS])
