"""Isolated x64 regression tests of global camp aggregation and paid renewal.

Native availability, dice count replacement, pool selection/copy, original
expiry/renewal/price/debit code and native property-aggregation loops execute.
Allocator/engine/notification and final property virtual calls use fixtures.
This is not gameplay acceptance.
"""
import hashlib,json,math,struct
from pathlib import Path
import inspect_pe as pe
import principles_production_patch as p
import buff_renew_patch as renewal
from buff_renew_verify import *
from patch_storage import raw,extended_baseline

class Principles(Lifecycle):
    def __init__(self,image,base=pe.base):
        super().__init__(image,base)
        self.image=image
        self.mapped=set()
        for rva in (0x5B59000,0x5B5F000,0x5B04000,0x5C74000,0x396A000,0x5E3F000,
                    0x126C000,0x5CDA000,0x5B6F000,0x953E000,0x9545000,0x9546000,0xAF22000,
                    0xBA49000,*range(p.BASE,p.BASE+0x2000,0x1000)):
            try:self.uc.mem_map(base+rva,0x1000)
            except Exception:pass
            if rva<0xA000000:
                self.uc.mem_write(base+rva,bytes(image[raw(rva):raw(rva)+0x1000]))
            elif p.BASE<=rva<p.BASE+0x2000:
                self.uc.mem_write(base+rva,bytes(image[raw(rva):raw(rva)+0x1000]))
        self.uc.mem_write(base+0xBA49400,b'\xc3')
        self.queue=[];self.virtual=[];self.lifecycle_change=True;self.range_calls=0
        for vt in (0x953E0F8,0x9545E60):
            self.pack(base+vt+0x2B0,'Q',base+0x126CBE0)
            self.pack(base+vt+0x2B8,'Q',base+(0x5CDA420 if vt==0x953E0F8 else 0x5CDA4E0))

    def pack(self,address,fmt,*values):self.uc.mem_write(address,struct.pack('<'+fmt,*values))

    def configure(self,buildings=None,**kw):
        super().configure(buildings=buildings,**kw)
        self.queue=[];self.virtual=[];self.range_calls=0
        self.pack(self.base+0xAF22228,'Q',CLASS)
        groups={}
        for index,options in enumerate(self.buildings):
            b=BUILDINGS+index*0x1000;r=RUNTIMES+index*0x1000;a=ASSETS+index*0x100
            self.pack(b+0xA0,'B',options.get('paused',False))
            self.pack(b+0x11,'B',options.get('removed',False))
            self.pack(b+0x1B8,'Q',0 if options.get('constructed',True) else b+0xC00)
            self.pack(b+0x1C8,'Q',b+0x900)
            self.pack(b+0x920,'B',options.get('demolished',False))
            self.pack(r+0x80,'B',options.get('enabled',True))
            vt=0x9545E60 if options.get('production') else 0x953E0F8
            self.pack(a,'Q',self.base+vt)
            if options.get('production') or options.get('other'):
                otherclass=CLASS+0x300
                self.pack(otherclass+0x30,'Qi',otherclass+0x100,0)
                self.pack(otherclass+0x100,'Q',otherclass+0x30)
                self.pack(a+0x10,'Q',otherclass)
            groups.setdefault(options.get('group',index),[]).append(index)
        self.pack(MODEL+0x1898,'Qii',MISC+0xC000,len(groups),len(groups))
        for slot,(group,indices) in enumerate(groups.items()):
            camp=DISTRICTS+group*0x1000
            self.pack(MISC+0xC000+slot*16,'QQ',camp,WEAK+0x200+group*4)
            self.pack(camp+0x2E8+0,'Q',camp+0x400)
            self.pack(camp+0x400+0x220,'Qii',MISC+0xA000+group*0x100,len(indices),len(indices))
        self.pack(MODEL+0x2080,'Qii',MISC+0xD000,0,128)

    def hook(self,uc,address,size,user):
        rva=address-self.base
        if rva in (0x5C7B420,0x5C7B620,0x5C7B3B0):return # Execute actual native gates.
        if rva==0x5B04DE0:
            assert uc.reg_read(UC_X86_REG_RCX)==MODEL+0x2080
            weak=uc.reg_read(UC_X86_REG_RDX);pair=bytes(uc.mem_read(weak,16))
            if pair not in self.queue:self.queue.append(pair)
            for n,pair in enumerate(self.queue):uc.mem_write(MISC+0xD000+n*16,pair)
            self.pack(MODEL+0x2088,'i',len(self.queue))
            self.return_from_fixture();return
        if rva in (0x5C74960,0x396AD90,0x5E3FD60):
            argument=uc.reg_read(UC_X86_REG_RCX)
            if rva==0x5C74960:
                assert argument in self.building_options
                value=0 if self.building_options[argument].get('no_actor') else WORLD
            elif rva==0x396AD90:
                assert argument==WORLD;value=WORLD
            else:
                assert argument==WORLD;value=MODEL
            for reg in (UC_X86_REG_RCX,UC_X86_REG_RDX,UC_X86_REG_R8,UC_X86_REG_R9,UC_X86_REG_R10,UC_X86_REG_R11):uc.reg_write(reg,0x55555555)
            uc.reg_write(UC_X86_REG_RAX,value)
            self.return_from_fixture();return
        if rva in (0x5CDA420,0x5CDA4E0):
            sp=uc.reg_read(UC_X86_REG_RSP)
            assert sp%16==8
            self.virtual.append(dict(kind='gambling' if rva==0x5CDA420 else 'production',
                asset=uc.reg_read(UC_X86_REG_RCX),model=uc.reg_read(UC_X86_REG_RDX),
                target=uc.reg_read(UC_X86_REG_R8),source=uc.reg_read(UC_X86_REG_R9),
                output=self.qword(sp+0x28)))
            self.return_from_fixture();return
        if rva==0x5B6FC80:
            uc.reg_write(UC_X86_REG_EAX,int(self.lifecycle_change));self.return_from_fixture();return
        if rva==0xBA49400:
            assert uc.reg_read(UC_X86_REG_RCX)==MODEL
            self.range_calls+=1
            self.return_from_fixture();return
        super().hook(uc,address,size,user)

    def execute_helper(self,rva,args):return self.execute(rva,list(zip((UC_X86_REG_RCX,UC_X86_REG_RDX,UC_X86_REG_R8,UC_X86_REG_R9),args)))
    def payload(self,index):return bytes(self.uc.mem_read(RUNTIMES+index*0x1000+0x18,20))
    def count(self,index=0):return self.execute_helper(0x5B511B0,[MODEL,BUILDINGS+index*0x1000])

class NumericModifier(Principles):
    """Actual percentage accumulation, with only property-map lookup stubbed."""
    def __init__(self,image,base):
        super().__init__(image,base)
        for rva in (0x5853000,0x5EDE000,0x5CC6000,0x5C2D000,0x9697000):
            self.uc.mem_map(base+rva,0x1000)
            self.uc.mem_write(base+rva,bytes(image[raw(rva):raw(rva)+0x1000]))
        self.pack(base+0x9697708+0x2F8,'Q',base+0x58531A0)
    def hook(self,uc,address,size,user):
        if address==self.base+0x5C2DE70:
            assert uc.reg_read(UC_X86_REG_EDX)==5
            uc.reg_write(UC_X86_REG_RAX,MISC+0xE100)
            self.return_from_fixture();return
        super().hook(uc,address,size,user)
    def add(self,percent,multiplier):
        self.pack(ASSETS+0x2000,'Q',self.base+0x9697708)
        self.pack(ASSETS+0x2028,'BB2xf',5,1,percent)
        self.pack(STACK+0x8008+0x28,'f',multiplier)
        self.execute_helper(0x5EDE5F0,[ASSETS+0x2000,MISC+0xE000,MISC+0xE200,0])
        return self.float32(MISC+0xE140)

def verify(image):
    tests=0;details=[]
    def check(value,label):
        nonlocal tests
        assert value,label
        tests+=1
    for base in (pe.base,0x180000000,0x7FF600000000):
        e=Principles(image,base)
        # The actual native availability path excludes remote paused/enemy,
        # unfinished, demolished, dead-weak and non-gambling sources.
        for bad in ('paused','removed','demolished','deleting','production','other'):
            e.configure([{'dice':2,'group':0},{'dice':3,'group':1,bad:True}])
            check(e.count()==2,('count excludes',bad,base))
        for key,value in (('valid',False),('player',False),('constructed',False),('has_runtime',False)):
            e.configure([{'dice':2},{'dice':3, key:value}])
            check(e.count()==2,('count excludes',key,base))
        for values in ((1,2),(0,4),(-3,2),(0x7FFFFFFF,1)):
            e.configure([{'dice':v} for v in values])
            check(e.count()==min(sum(max(0,v) for v in values),0x15555555),('count',values,base))
        e.configure([{'dice':2},{'dice':3},{'dice':4,'player':False}])
        check(e.count()==5,'cross camp sum')
        check(e.count(2)==0,'enemy query rejected')
        e.configure([{'dice':2,'owner_component':False},{'dice':3}])
        check(e.count()==5,'native absent owner component accepted')

        # Synchronization copies exact paid state, including price reset,
        # without changing a paused peer's availability or any enemy state.
        e.configure([{'expiry':1200,'sum':12,'counter':4,'price_expiry':1300},
                     {'paused':True,'expiry':900},{'player':False,'expiry':800}])
        source=e.payload(0);enemy=e.payload(2)
        e.execute_helper(0x5B46810,[LIST])
        check(e.payload(1)==source,'sync remote paused payload')
        check(e.payload(2)==enemy,'sync preserves enemy')
        check(len(e.queue)==2,'all player camps dirty, enemy target excluded')
        check(e.payment_requests==[],'sync never pays')
        for bad in ({'valid':False},{'no_actor':True},{'player':False}):
            e.configure([bad,{}]);before=e.payload(1)
            e.execute_helper(0x5B46810,[LIST])
            check(e.payload(1)==before and not e.queue,('invalid sync source',bad))

        # Old saves select latest valid/available finite deadline; equal
        # deadlines use stable model order and do not add any extra dice.
        configurations=[
            ([{'expiry':1100,'sum':7},{'expiry':1300,'sum':11}],1),
            ([{'expiry':1300,'sum':7},{'expiry':1300,'sum':11}],0),
            ([{'expiry':1300,'sum':7,'paused':True},{'expiry':1100,'sum':11}],1),
            ([{'expiry':float('inf'),'sum':7},{'expiry':1100,'sum':11}],1),
            ([{'expiry':float('nan'),'sum':7},{'expiry':1100,'sum':11}],1),
            ([{'expiry':999,'sum':7},{'expiry':1000,'sum':11}],1),
        ]
        for buildings,winner in configurations:
            e.configure(buildings);wanted=e.payload(winner)
            e.execute_helper(p.NORMALIZE,[MODEL])
            check(all(e.payload(i)==wanted for i in range(2)),('normalize exact state',buildings))
            check(not e.payment_requests,'normalize never pays')
        e.configure([{'expiry':999},{'expiry':998}]);before=[e.payload(i) for i in range(2)]
        e.execute_helper(p.NORMALIZE,[MODEL])
        check([e.payload(i) for i in range(2)]==before,'expired state not made active')
        for initial in (False,True):
            e.configure([{'expiry':1100},{'expiry':1300}]);e.pack(MODEL+0x24,'B',initial)
            e.execute_helper(p.INIT,[MODEL])
            check(e.range_calls==int(initial),'RangeInit only during model load')
            check((len(e.queue)>0)==initial,'load refresh gate')

        # Native property aggregator: two camps' sources, original virtual ABI
        # and exactly one Gambling call. Output pointer must survive tail jump.
        e.configure([{'group':0},{'group':1,'production':True},{'group':2,'production':True},
                     {'group':3,'production':True,'player':False}])
        out=MISC+0xE000
        e.execute_helper(0x5B5F7B0,[MODEL,LIST,out])
        check([v['kind'] for v in e.virtual]==['gambling','production','production'],'native property global traversal')
        check(all(v['model']==MODEL and v['target']==BUILDINGS and v['output']==out for v in e.virtual),'virtual ABI and fifth argument')
        e.configure([{'group':0},{'group':1},{'group':2,'production':True,'paused':True}])
        e.execute_helper(0x5B5F7B0,[MODEL,LIST,out])
        check([v['kind'] for v in e.virtual]==['gambling'],'globally shared den still applied once')
        e.configure([{'group':0,'player':False},{'group':1,'production':True}])
        e.execute_helper(0x5B5F7B0,[MODEL,LIST,out])
        check(e.virtual==[],'enemy target never receives remote player bonuses')
        e.configure([{'group':0},{'group':1,'production':True}])
        e.pack(BUILDINGS+0x810,'Q',0)
        e.execute_helper(0x5B5F7B0,[MODEL,LIST,out])
        check(e.virtual==[],'disconnected target retains native no-camp gate')
        for change in (False,True):
            e.configure([{},{}]);e.lifecycle_change=change
            result=e.execute_helper(p.LIFECYCLE,[MODEL,BUILDINGS])
            check(result==int(change),'native lifecycle boolean retained')
            check((len(e.queue)>0)==change,'only changes trigger full dirty')

        # Execute original expiry, existing 1.4 payment helper, original native
        # price, ledger debit, and newly global count+sync in one simulation.
        for balance,paid in ((599,False),(600,True),(1000,True)):
            e.configure([{'dice':2,'group':0},{'dice':3,'group':1}],entries=[(balance,balance,0)])
            e.tick()
            check(e.payment_requests==([600] if paid else []),('one pool payment',balance,e.payment_requests))
            # Category-1 removal reserves the ledger decrement in Remaining;
            # its normal later consumer commits Actual. Shared auto-payment
            # budget already uses the pending-safe prefix in the real helper.
            check(e.int32(STORAGE+0x28)==balance-(600 if paid else 0),('native pending ledger balance',balance))
            check((e.float32(RUNTIMES+0x18)>1000)==paid,'renewal expiry')
            if paid:
                check(e.payload(0)==e.payload(1),'paid peer synchronization')
                check(e.int32(RUNTIMES+0x20)==30,'paid global six per die')
                e.tick();check(e.payment_requests==[600],'second tick does not repay')
            check(len(e.queue)==2,'expiry success/failure globally dirty')
        # Several prior partial removals must not become a second auto debit.
        for entries in ([(1000,500,0)],[(1000,0,0),(1000,1000,0)],[(300,300,0),(300,300,0)]):
            e.configure([{'dice':2},{'dice':3}],entries=entries)
            e.tick()
            expected=[600] if entries==[(300,300,0),(300,300,0)] else []
            check(e.payment_requests==expected,('global pool pending-safe native removal',entries))
        numeric=NumericModifier(image,base);numeric.configure([{}])
        check(math.isclose(numeric.add(0.3,1),0.3,abs_tol=1e-6),'native restaurant +30 percent')
        check(math.isclose(numeric.add(0.3,1),0.6,abs_tol=1e-6),'native additive restaurant stacking')
        check(math.isclose(numeric.add(0.025,30),1.35,abs_tol=1e-6),'native gambling dice multiplier combines unchanged')
        details.append({'base':hex(base),'checks_to_date':tests})
    return {'passed':True,'checks':tests,'aslr_bases':3,'details':details,
            'helper_hashes':{'principles_'+k:hashlib.sha256(v['code']).hexdigest() for k,v in p.FUNCTIONS.items()},
            'boundary':'Isolated native-instruction fixtures; engine pointers, final modifier calls and dirty-queue allocation are controlled; no game/process/save access.'}

def candidate():
    image=extended_baseline()
    for mod in (renewal,p):
        for change in mod.PATCHES:
            off=change['offset'];new=bytes.fromhex(change['after']);image[off:off+len(new)]=new
    return image

if __name__=='__main__':
    report=verify(candidate())
    path=Path(__file__).with_name('principles_production_results.json')
    path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))
