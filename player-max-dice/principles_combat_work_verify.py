"""Execute both new query helpers with real camp/source/native predicates.

World/UObject subsystem services are controlled; camp membership, source
availability, player predicates, decoration IsA/sums and weak lifetime run
the original x64 instructions. This is not in-game cache/UI acceptance.
"""
import hashlib
import json
import pathlib
import struct

import inspect_pe as pe
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn.x86_const import *

STACK, ARENA, STOP = 0x100000, 0x200000, 0x500000
NONVOLATILE = [UC_X86_REG_RBX,UC_X86_REG_RBP,UC_X86_REG_RSI,UC_X86_REG_RDI,
               UC_X86_REG_R12,UC_X86_REG_R13,UC_X86_REG_R14,UC_X86_REG_R15,
               *range(UC_X86_REG_XMM6,UC_X86_REG_XMM15+1)]


class Queries:
    def __init__(self, base=pe.base):
        import principles_combat_work_patch as patch
        self.p, self.base = patch, base
        self.uc=Uc(UC_ARCH_X86,UC_MODE_64)
        self.uc.mem_map(STACK,0x10000)
        self.uc.mem_map(ARENA,0x100000)
        self.uc.mem_map(STOP,0x1000)
        self.pages=set()
        for start,size in [(0x5B4F000,0x1000),(0x5B5C000,0x1000),
                           (0x5B52000,0x1000),(0x5B48000,0x1000),
                           (0x5C7B000,0x1000),(0x5C72000,0x2000),
                           (0x5C74000,0x1000),(0x5D49000,0x1000),
                           (0x5C83000,0x1000)]:
            self.map_native(start,size)
        self.uc.mem_map(base+(patch.GC_FLAG&~0xFFF),0x1000)
        self.pages.add(patch.GC_FLAG&~0xFFF)
        self.uc.mem_map(base+patch.AHOD,0x2000)
        self.uc.mem_write(base+patch.AHOD,patch.AHOD_CODE)
        self.uc.mem_write(base+patch.TOWER,patch.TOWER_CODE)
        self.stub_rvas={0x593A6F0,0x593D900,0x169D2A0,
                       patch.NATIVE['model'],patch.NATIVE['actor_world'],
                       patch.NATIVE['object_invalid'],patch.NATIVE['object_get'],
                       patch.NATIVE['gc_barrier'],patch.NATIVE['free_weak']}
        for rva in self.stub_rvas:
            page=rva&~0xFFF
            if page not in self.pages:
                self.uc.mem_map(base+page,0x1000);self.pages.add(page)
        self.uc.hook_add(UC_HOOK_CODE,self.hook)

    def map_native(self,rva,size):
        self.uc.mem_map(self.base+rva,size)
        self.uc.mem_write(self.base+rva,pe.data[pe.raw(rva):pe.raw(rva)+size])
        self.pages.update(range(rva,rva+size,0x1000))

    def alloc(self,size=0x100):
        at=self.cursor;self.cursor+=(size+15)&~15;return at

    def q(self,at,v=None):
        if v is not None:self.uc.mem_write(at,struct.pack('<Q',v))
        return struct.unpack('<Q',self.uc.mem_read(at,8))[0]

    def d(self,at,v=None):
        if v is not None:self.uc.mem_write(at,struct.pack('<i',v))
        return struct.unpack('<i',self.uc.mem_read(at,4))[0]

    def b(self,at,v=None):
        if v is not None:self.uc.mem_write(at,bytes([v]))
        return self.uc.mem_read(at,1)[0]

    def weak(self,at,obj,valid=True):
        ctrl=self.alloc(16)
        self.q(at,obj);self.q(at+8,ctrl)
        self.uc.mem_write(ctrl,bytes([int(valid),0,32,0]))
        return ctrl

    def weak_array(self,items,at):
        data=self.alloc(max(16,len(items)*16))
        for i,(obj,valid) in enumerate(items):self.weak(data+i*16,obj,valid)
        self.q(at,data);self.d(at+8,len(items));return data

    def building(self,player=True):
        obj=self.alloc(0x500)
        selfref=self.alloc(16);self.weak(selfref,obj);self.q(obj,selfref)
        owner=self.alloc();self.q(obj+0x2A8,owner);self.b(owner+0x59,int(player))
        conn=self.alloc();self.q(obj+0x2F8,conn);self.b(conn+0x32,1)
        hp=self.alloc();self.q(obj+0x1C8,hp)
        self.uc.mem_write(hp+0x14,struct.pack('<f',100.0))
        return obj

    def configure(self,rows,**opts):
        self.uc.mem_write(ARENA,bytes(0x100000))
        self.cursor=ARENA+0x10000
        self.model=ARENA;self.rows=rows;self.opts=opts;self.calls=[]
        self.ahod_class,self.tower_class,self.other_class=[self.alloc()for _ in range(3)]
        for cls in [self.ahod_class,self.tower_class,self.other_class]:
            arr=self.alloc(16);self.q(arr,cls+0x30);self.q(cls+0x30,arr);self.d(cls+0x38,0)
        self.camps=[self.building(),self.building()]
        for camp in self.camps:self.q(camp+0x2E8,self.alloc(0x300))
        self.target=self.building(opts.get('player',True))
        self.target_camp=opts.get('target_camp',0)
        for i,camp in enumerate(self.camps):
            members=[(self.target,True)] if i==self.target_camp else []
            self.weak_array(members,self.q(camp+0x2E8)+0x220)
        self.weak_array([(c,True)for c in self.camps],self.model+0x1898)
        if self.target_camp is not None:
            self.weak(self.q(self.target+0x2F8)+0x10,self.camps[self.target_camp])
        actor=self.alloc();self.q(self.target+0xA8,actor);self.actor=actor
        self.world=self.alloc();self.economy=self.alloc()
        self.default=self.alloc();self.boosted=self.alloc()
        self.q(self.economy+0xC0,self.default);self.q(self.economy+0xC8,self.boosted)
        self.output=self.alloc();self.world_slot=self.alloc();self.q(self.world_slot,self.world)
        self.closure=self.alloc();self.q(self.closure,self.world_slot)
        self.q(self.closure+8,self.target);self.q(self.closure+0x10,self.output)
        self.q(self.closure+0x18,self.economy)
        cfg=self.alloc();self.d(cfg+0x38,opts.get('base_damage',7))
        self.tower_comp=self.alloc();self.q(self.target+0x2B8,self.tower_comp)
        self.q(self.tower_comp+0x24,cfg)
        self.sources=[];local=[[],[]]
        for row in rows:
            src=self.building(row.get('player',True));self.sources.append(src)
            camp=row.get('camp',1)
            if camp is not None:self.weak(self.q(src+0x2F8)+0x10,self.camps[camp])
            if row.get('paused'):self.b(self.q(src+0x1C8)+0x20,1)
            if row.get('unavailable'):self.b(src+0x10,1)
            if row.get('deleted'):self.b(src+0x11,1)
            if row.get('unfinished'):self.q(src+0x1B8,self.alloc())
            if row.get('dead'):self.uc.mem_write(self.q(src+0x1C8)+0x14,struct.pack('<f',0.0))
            if row.get('disabled'):self.b(src+0xA0,1)
            decorations=[]
            if row.get('ahod'):
                dec=self.alloc();self.q(dec+0x10,self.ahod_class);decorations.append(dec)
            for bonus in row.get('bonuses',[]):
                dec=self.alloc();self.q(dec+0x10,self.tower_class);self.d(dec+0x28,bonus);decorations.append(dec)
            if row.get('other'):
                dec=self.alloc();self.q(dec+0x10,self.other_class);decorations.append(dec)
            if decorations:
                arr=self.alloc(len(decorations)*8)
                for i,dec in enumerate(decorations):self.q(arr+i*8,dec)
                comp=self.alloc();self.q(src+0x328,comp);self.q(comp,arr);self.d(comp+8,len(decorations))
            pair=(src,not row.get('expired',False))
            if camp is not None:local[camp].append(pair)
        glob=self.weak_array([(s,not r.get('expired',False))for s,r in zip(self.sources,rows)],self.model+0x1928)
        for i,camp in enumerate(self.camps):self.weak_array(local[i],self.q(camp+0x2E8)+0x240)
        if opts.get('null_control') and rows:self.q(glob+8,0)
        if opts.get('null_source') and rows:self.q(glob,0)
        if opts.get('corrupt_count'):self.d(self.model+0x1930,-1)
        if opts.get('missing_camp_component') and self.target_camp is not None:self.q(self.camps[self.target_camp]+0x2E8,0)
        if opts.get('missing_actor'):self.q(self.target+0xA8,0)
        if opts.get('missing_tower_config'):self.q(self.tower_comp+0x24,0)
        self.b(self.base+self.p.GC_FLAG,int(opts.get('gc',False)))
        return self

    def finish(self,v=0):
        u=self.uc;rsp=u.reg_read(UC_X86_REG_RSP)
        assert rsp%16==8
        u.reg_write(UC_X86_REG_RIP,self.q(rsp));u.reg_write(UC_X86_REG_RSP,rsp+8)
        for reg in [UC_X86_REG_RCX,UC_X86_REG_RDX,UC_X86_REG_R8,UC_X86_REG_R9,UC_X86_REG_R10,UC_X86_REG_R11]:u.reg_write(reg,0xEEEE0000+reg)
        u.reg_write(UC_X86_REG_RAX,v&0xFFFFFFFFFFFFFFFF)

    def hook(self,u,address,size,user):
        if address==STOP:u.emu_stop();return
        r=address-self.base
        if r not in self.stub_rvas:return
        c=u.reg_read(UC_X86_REG_RCX);self.calls.append((r,c))
        if r==0x593A6F0:self.finish(self.ahod_class)
        elif r==0x593D900:self.finish(self.tower_class)
        elif r==0x169D2A0:self.finish(bool(self.q(c)))
        elif r==self.p.NATIVE['object_get']:self.finish(self.q(c))
        elif r==self.p.NATIVE['object_invalid']:self.finish(not self.q(c))
        elif r==self.p.NATIVE['model']:
            assert c==self.world
            self.finish(0 if self.opts.get('missing_model') else self.model)
        elif r==self.p.NATIVE['actor_world']:
            assert c==self.actor
            self.finish(0 if self.opts.get('missing_world') else self.world)
        elif r==self.p.NATIVE['gc_barrier']:
            assert c in (self.default,self.boosted);self.finish()
        else:raise AssertionError('unexpected weak destruction')

    def run(self,kind,original=False):
        p=self.p;site=p.AHOD_SITE if kind=='ahod' else p.TOWER_SITE
        if original:self.uc.mem_write(self.base+site,pe.data[pe.raw(site):pe.raw(site)+9])
        else:
            patch=next(x for x in p.PATCHES if x.get('rva')==site)
            self.uc.mem_write(self.base+site,bytes.fromhex(patch['after']))
        before=bytes(self.uc.mem_read(ARENA,0x100000))
        rsp=STACK+0xF008;self.q(rsp,STOP)
        self.uc.reg_write(UC_X86_REG_RSP,rsp)
        saved={reg:0x1122334455660000+reg for reg in NONVOLATILE}
        for reg,value in saved.items():self.uc.reg_write(reg,value)
        self.uc.reg_write(UC_X86_REG_RCX,self.closure if kind=='ahod' else self.target)
        self.uc.emu_start(self.base+site,STOP,count=100000)
        assert self.uc.reg_read(UC_X86_REG_RIP)==STOP
        assert self.uc.reg_read(UC_X86_REG_RSP)==rsp+8
        assert all(self.uc.reg_read(reg)==value for reg,value in saved.items())
        after=bytearray(self.uc.mem_read(ARENA,0x100000))
        result=self.q(self.output) if kind=='ahod' else self.uc.reg_read(UC_X86_REG_EAX)
        if kind=='ahod':
            off=self.output-ARENA;after[off:off+8]=before[off:off+8]
            result=result==self.boosted
        assert after==before, 'unexpected data mutation / weak imbalance'
        return result


def verify_helpers(detailed=False):
    import principles_combat_work_patch as p
    scenarios=[
        ('none',[],{},False,7),
        ('remote',[{'ahod':True,'bonuses':[1]}],{},True,8),
        ('local',[{'ahod':True,'bonuses':[1],'camp':0}],{},True,8),
        ('two_camps',[{'ahod':True,'bonuses':[1],'camp':0},{'ahod':True,'bonuses':[2]}],{},True,10),
        ('multi_effect',[{'ahod':True,'bonuses':[2,3]}],{},True,12),
        ('other',[{'other':True}],{},False,7),
        ('target_second',[{'ahod':True,'bonuses':[4],'camp':0}],{'target_camp':1},True,11),
        ('outside',[{'ahod':True,'bonuses':[1]}],{'target_camp':None},False,7),
        ('enemy_target_remote',[{'ahod':True,'bonuses':[1]}],{'player':False},False,7),
        ('enemy_target_local',[{'ahod':True,'bonuses':[1],'camp':0}],{'player':False},True,8),
        ('source_outside',[{'ahod':True,'bonuses':[1],'camp':None}],{},False,7),
        ('gc_barrier',[{'ahod':True,'bonuses':[1]}],{'gc':True},True,8),
        ('missing_camp',[{'ahod':True,'bonuses':[1]}],{'missing_camp_component':True},False,7),
        ('missing_config',[{'ahod':True,'bonuses':[1]}],{'missing_tower_config':True},True,1),
        ('null_control',[{'ahod':True,'bonuses':[1]}],{'null_control':True},False,7),
        ('null_source',[{'ahod':True,'bonuses':[1]}],{'null_source':True},False,7),
        ('corrupt_count',[{'ahod':True,'bonuses':[1]}],{'corrupt_count':True},False,7),
    ]
    for condition in ['paused','unavailable','deleted','unfinished','disabled','expired']:
        scenarios.append((condition,[{'ahod':True,'bonuses':[1],condition:True}],{},False,7))
    scenarios.extend([
        ('enemy_source',[{'ahod':True,'bonuses':[1],'player':False}],{},False,7),
        # Native tower path has no zero-health gate; preserve that distinction.
        ('dead_source',[{'ahod':True,'bonuses':[1],'dead':True}],{},False,8),
        ('missing_actor',[{'ahod':True,'bonuses':[1]}],{'missing_actor':True},True,7),
        ('missing_world',[{'ahod':True,'bonuses':[1]}],{'missing_world':True},True,7),
        ('missing_model',[{'ahod':True,'bonuses':[1],'camp':0}],{'missing_model':True},False,8),
    ])
    cases=[]
    for base in [pe.base,0x180000000,0x7FF700000000]:
        fixture=Queries(base)
        for name,rows,opts,ahod,tower in scenarios:
            for kind,expected in [('ahod',ahod),('tower',tower)]:
                fixture.configure(rows,**opts)
                got=fixture.run(kind)
                assert got==expected,(hex(base),name,kind,got,expected)
                cases.append({'base':hex(base),'case':name,'query':kind,'result':got})
        # Read-only differential proof that enemy/local fallback retains the
        # old filters, including preexisting local AHOD enemy-source behavior.
        for rows in [[{'ahod':True,'bonuses':[2],'camp':0}],
                     [{'ahod':True,'bonuses':[2],'camp':0,'paused':True}],
                     [{'ahod':True,'bonuses':[2],'camp':0,'player':False}]]:
            for kind in ['ahod','tower']:
                fixture.configure(rows,player=False);original=fixture.run(kind,True)
                fixture.configure(rows,player=False);actual=fixture.run(kind)
                assert actual==original,(rows,kind,actual,original)
                cases.append({'base':hex(base),'case':'enemy_differential','query':kind,'result':actual})
        # Same fixture source lifecycle, each query re-evaluates live status.
        fixture.configure([{'ahod':True,'bonuses':[1]}])
        for paused,expected in [(False,8),(True,7),(False,8)]:
            fixture.b(fixture.q(fixture.sources[0]+0x1C8)+0x20,int(paused))
            assert fixture.run('tower')==expected
            cases.append({'base':hex(base),'case':'live_pause_restore','query':'tower','result':expected})
    report={'status':'passed','cases':len(cases),'helper_code_sha256':p.CODE_SHA256,
            'native_execution':['camp_lookup','building_camp_lookup','building_actor_resolver',
             'player_source_predicate','source_availability','decoration_type_matching',
             'tower_bonus_sum','weak_reference_lifetime'],
            'controlled_services':['UObject handles and StaticClass','Actor World','World model','GC barrier'],
            'production_cache_invalidation_verified_here':False,
            'runtime_gameplay_verified':False,'results':cases}
    return report if detailed else {k:v for k,v in report.items() if k!='results'}


if __name__=='__main__':
    print(json.dumps(verify_helpers(detailed=True),ensure_ascii=False,indent=2))
