"""Joint native load-init, Range restoration and global production dirty tests.

Executes original 5B59CD0, real load wrapper/normalization/refresh, real Range
activation/removal/owned weak arrays. Engine allocator, TSet and final range
notification remain the narrowly documented RangeMachine fixtures.
"""
import hashlib
import json
from pathlib import Path
import struct
import inspect_pe as pe
import principles_production_patch as prod
import principles_range_patch as rng
from principles_range_verify import RangeMachine


class JointMachine(RangeMachine):
    def __init__(self,base):
        super().__init__(base)
        for rva in (0x5B59CD0,0x126CBE0,0x953E000,0x9545000,0x9546000):
            self.native_page(rva)
        self.map_page(0xAF22000)
        for page in (prod.BASE,prod.BASE+0x1000):self.map_page(page)
        for f in prod.FUNCTIONS.values():self.uc.mem_write(base+f['rva'],f['code'])
        for vt in (rng.VTABLE,0x953E0F8,0x9545E60):
            # These three original vtables use the same no-op init method.
            original=struct.unpack_from('<Q',pe.data,pe.raw(vt+0x2B0))[0]-pe.base
            assert original==0x126CBE0
            self.q(base+vt+0x2B0,base+original)
        self.setup_classes()

    def setup_classes(self):
        self.gambling_class=self.alloc(0x100)
        self.other_class=self.alloc(0x100)
        for cls in (self.gambling_class,self.other_class):
            self.q(cls+0x30,cls+0x80);self.d(cls+0x38,0);self.q(cls+0x80,cls+0x30)
        self.q(self.base+0xAF22228,self.gambling_class)

    def reset(self):
        super().reset()
        if hasattr(self,'gambling_class'):self.setup_classes()

    def source_kind(self,kind='range',**kw):
        obj,effect=self.source(**kw)
        self.q(effect+0x10,self.gambling_class if kind=='gambling' else self.other_class)
        if kind!='range':
            self.q(effect,self.base+(0x953E0F8 if kind=='gambling' else 0x9545E60))
        return obj,effect

    def payload(self,obj,expiry=1200,points=12,counter=2):
        rt=self.q(obj+0x328)
        self.uc.mem_write(rt+0x18,struct.pack('<fBBHiii',expiry,1,1,0,points,counter,0))

    def payload_bytes(self,obj):return bytes(self.uc.mem_read(self.q(obj+0x328)+0x18,20))

    def dirty(self):
        at=self.model+0x2080
        return [self.q(self.q(at)+i*16) for i in range(self.d(at+8))]


def verify_helpers():
    cases=0
    for base in (pe.base,0x180000000,0x7ff600000000):
        m=JointMachine(base)
        for mode in ('load','no_load','inactive','paused','unfinished','enemy_source','enemy_camp','two_sources'):
            m.reset()
            s,e=m.source_kind(active=mode!='inactive',player=mode!='enemy_source',
                              paused=mode=='paused',unfinished=mode=='unfinished')
            rows=[(s,True)]
            if mode=='two_sources':
                s2,_=m.source_kind();rows.append((s2,True))
            c1=m.camp();c2=m.camp(mode!='enemy_camp')
            b1=m.building();b2=m.building(mode!='enemy_camp')
            m.array(m.q(c1+0x2E8)+0x220,[(b1,True)])
            m.array(m.q(c2+0x2E8)+0x220,[(b2,True)])
            m.array(m.model+0x1898,[(c1,True),(c2,True)])
            m.array(m.model+0x1928,rows)
            m.b(m.model+0x24,int(mode!='no_load'))
            m.f(m.model+0x4C1C,1000)
            m.seed(c1,s)
            for repeat in range(2):
                m.run(prod.INIT,m.model)
                active=mode in ('load','enemy_camp','two_sources')
                retained=mode in ('no_load','enemy_source')
                assert m.f(m.q(c1+0x2E8)+0x32C)==(15000 if active or retained else 10000),mode
                assert m.f(m.q(c2+0x2E8)+0x32C)==(15000 if active and mode!='enemy_camp' else 10000),mode
                assert m.dirty()==([] if mode=='no_load' else ([b1] if mode=='enemy_camp' else [b1,b2])),mode
                cases+=1
            # Dirty ownership is real and retained once, not once per reload.
            if mode!='no_load':assert len(m.dirty())==len(set(m.dirty()))
        # A mixed old save: two formerly local den states, Range, production,
        # remote buildings and an enemy camp all pass through the same wrapper.
        for best_paused in (False,True):
            m.reset()
            sr,_=m.source_kind()
            d1,_=m.source_kind('gambling');d2,_=m.source_kind('gambling',paused=best_paused)
            food,_=m.source_kind('production')
            m.payload(d1,1100,7);m.payload(d2,1300,19)
            wanted=m.payload_bytes(d1 if best_paused else d2)
            camps=[m.camp(),m.camp(),m.camp(False)]
            targets=[m.building(),m.building(),m.building(False)]
            for c,t in zip(camps,targets):m.array(m.q(c+0x2E8)+0x220,[(t,True)])
            m.array(m.model+0x1898,[(c,True) for c in camps])
            m.array(m.model+0x1928,[(o,True) for o in (sr,d1,d2,food)])
            m.b(m.model+0x24,1);m.f(m.model+0x4C1C,1000)
            m.run(prod.INIT,m.model)
            assert m.payload_bytes(d1)==m.payload_bytes(d2)==wanted
            assert [m.f(m.q(c+0x2E8)+0x32C) for c in camps]==[15000,15000,10000]
            assert m.dirty()==targets[:2]
            # Range removal after load retains production dirty state.
            m.b(m.q(sr+0x328)+0x80,0)
            m.run(prod.INIT,m.model)
            assert [m.f(m.q(c+0x2E8)+0x32C) for c in camps]==[10000,10000,10000]
            assert m.dirty()==targets[:2]
            cases+=2
    hashes={**rng.CODE_SHA256,**{'principles_'+n:hashlib.sha256(f['code']).hexdigest() for n,f in prod.FUNCTIONS.items()}}
    report={'joint_load_cases':cases,'aslr_bases':3,'helper_sha256':hashes,
            'native':'Original 5B59CD0 load loop and runtime state write; real production INIT/NORMALIZE/SYNC/REFRESH; real Range restore/activate/remove/owned weak-array instructions',
            'fixtures':'Allocator, TSet primitives and final range-change notification as in principles_range_verify. No game/save mutation; no runtime gameplay acceptance.'}
    (Path(__file__).parent/'principles_joint_results.json').write_text(json.dumps(report,indent=2)+'\n','utf-8')
    return report


if __name__=='__main__':print(json.dumps(verify_helpers(),indent=2))
