# tests_ksu.py <kit> <work dir> : kernelsu.py on tiny fake images, with a simulated crash at every disk operation (Windows Python)
import sys,os,json,lzma,hashlib,struct,shutil,io,contextlib,stat,random,time
from unittest import mock
sys.dont_write_bytecode=True; KIT,W=map(os.path.abspath,sys.argv[1:3]); sys.path.insert(0,KIT); import kernelsu as K
MB=1<<20; H=lambda b:hashlib.sha256(b).hexdigest(); rnd=random.Random(1)
def vdi(blocks,n,uid=b'\1'*16):      # blocks: {logical index: bytes}
    h=bytearray(MB*2); h[0x40:0x44]=b'\x7f\x10\xda\xbe'; struct.pack_into('<II',h,0x154,MB,2*MB); struct.pack_into('<QI',h,0x170,n*MB,MB); struct.pack_into('<II',h,0x180,n,len(blocks)); h[K.IMAGE_ID]=uid
    m=[0xffffffff]*n; d=b''
    for k,(i,b) in enumerate(blocks.items()): m[i]=k; d+=b
    struct.pack_into('<%dI'%n,h,MB,*m); return bytes(h)+d
blank=lambda b:b[:0x188]+bytes(16)+b[0x198:]
mk=os.path.join(W,'kit'); os.makedirs(os.path.join(mk,'kernelsu'),exist_ok=True); IMG={}
for v,tested,n in(('A',True,6),('B',False,7)):
    bl={0:rnd.randbytes(MB),2:rnd.randbytes(MB),5:rnd.randbytes(MB)}; s=vdi(bl,n); R=[[512*3,1024],[2*MB-512,2048],[3*MB+4096,512]]; new=rnd.randbytes(sum(r[1] for r in R))
    p=os.path.join(W,'t.vdi'); open(p,'wb').write(s); x=K.Vdi(p,'r+b'); old=b''.join(x.read(*r) for r in R); k=0
    for at,c in R: x.write(at,new[k:k+c]); k+=c
    x.finish(); x.f.close(); q=open(p,'rb').read(); IMG[v]=(s,q); os.remove(p)
    info=dict(name=v,kernelsu='new',tested=tested,disk=n*MB,ranges=R,stock=H(old),patched=H(new),stock_file=H(blank(s)),patched_file=H(blank(q)))
    open(os.path.join(mk,'kernelsu',v+'.xz'),'wb').write(lzma.compress(json.dumps(info).encode()+b'\n'+new))
K.HERE=mk; K.running=lambda *a:[]
def tree(name,img): 
    r=os.path.join(W,name); d=os.path.join(r,'nx_device','15.0','vms','X-15.0-base'); os.makedirs(d); os.makedirs(os.path.join(r,'nx_main')); open(os.path.join(d,'system.vdi'),'wb').write(img); return r,os.path.join(d,'system.vdi')
def run(m,r,*x):
    sys.argv=['k',m,'--root',r,*x]; o=io.StringIO()
    with contextlib.redirect_stdout(o):
        try: K.main(); rc=0
        except K.Stop as e: rc=1; print('STOPPED',e)
    return rc,o.getvalue()
rd=lambda p:open(p,'rb').read(); ls=lambda p:sorted(os.listdir(os.path.dirname(p)))
def ok(c,m=''):
    if not c: raise AssertionError(m)
def cycle():
    r,p=tree('c',IMG['A'][0]); ok(run('status',r)[0]==0 and rd(p)==IMG['A'][0]); ok(run('apply',r)[0]==0 and rd(p)==IMG['A'][1] and rd(p+K.BACKUP)==IMG['A'][0]); t=os.stat(p).st_mtime_ns
    ok(run('apply',r)[0]==0 and os.stat(p).st_mtime_ns==t); ok(run('restore',r)[0]==0 and rd(p)==IMG['A'][0] and ls(p)==['system.vdi']); ok(run('restore',r)[0]==0); os.chmod(p,stat.S_IREAD); ok(run('apply',r)[0]==0 and rd(p)==IMG['A'][1])
def untested():
    r,p=tree('u',IMG['B'][0]); rc,o=run('apply',r); ok(rc==1 and rd(p)==IMG['B'][0] and ls(p)==['system.vdi'],o); ok(run('apply',r,'--untested')[0]==0 and rd(p)==IMG['B'][1])
def refuse():
    b=bytearray(IMG['A'][0]); b[-5]^=1; r,p=tree('other',bytes(b)); rc,o=run('apply',r); ok(rc==1 and rd(p)==bytes(b) and ls(p)==['system.vdi'],o)      # touched places fine, rest is not
    b=bytearray(IMG['A'][0]); b[2*MB+512*3]^=1; r,p=tree('other2',bytes(b)); rc,o=run('apply',r); ok(rc==1 and 'unknown' in o and rd(p)==bytes(b),o)
def reinstall():      # new image id over an old stock copy
    r,p=tree('re',IMG['A'][0]); run('apply',r); n=blank(IMG['A'][0]); n=n[:0x188]+b'\7'*16+n[0x198:]; open(p,'wb').write(n); ok(run('apply',r)[0]==0 and rd(p+K.BACKUP)==n); ok(run('restore',r)[0]==0 and rd(p)==n)
    run('apply',r); open(p+K.BACKUP,'wb').write(IMG['A'][0]); ok(run('restore',r)[0]==0 and rd(p)==n,'id not kept')
def update():         # MuMu update: new stock B while the copy of A is still there
    r,p=tree('up',IMG['A'][0]); run('apply',r); open(p,'wb').write(IMG['B'][0]); rc,o=run('restore',r); ok(rd(p)==IMG['B'][0],'went back to A '+o); ok(run('apply',r,'--untested')[0]==0 and rd(p+K.BACKUP)==IMG['B'][0]); ok(run('restore',r)[0]==0 and rd(p)==IMG['B'][0])
def wrong_backup():
    r,p=tree('wb',IMG['A'][0]); run('apply',r); open(p+K.BACKUP,'wb').write(IMG['B'][0]); rc,o=run('restore',r); ok(rc==1 and rd(p)==IMG['A'][1],o); os.remove(p+K.BACKUP); rc,o=run('restore',r); ok(rc==1 and rd(p)==IMG['A'][1],o)
def overlay():
    r,p=tree('ov',IMG['A'][0]); d=os.path.join(r,'vms','V-0'); os.makedirs(d); open(os.path.join(d,'system-diff.vdi'),'wb').write(vdi({2:bytes(MB)},6)); rc,o=run('apply',r); ok(rc==1 and 'V-0' in o and rd(p)==IMG['A'][0]); open(os.path.join(d,'system-diff.vdi'),'wb').write(vdi({5:bytes(MB)},6)); ok(run('apply',r)[0]==0)
def crash():
    c=0
    for m in 'apply','restore':
        n=0
        while True:
            r,p=tree('%s%d'%(m,n),IMG['A'][0]); m=='restore' and run('apply',r); left=[n]; S=os.replace,os.remove,os.fsync,K.Vdi.write
            def lim(f):
                def g(*a):
                    if left[0]==0: raise KeyboardInterrupt
                    left[0]-=1; return f(*a)
                return g
            os.replace,os.remove,os.fsync,K.Vdi.write=map(lim,S); hit=False
            try: run(m,r)
            except KeyboardInterrupt: hit=True
            finally: os.replace,os.remove,os.fsync,K.Vdi.write=S
            if n%2: rc,o=run('apply',r); ok(rc==0 and rd(p)==IMG['A'][1],o)
            rc,o=run('restore',r); ok(rc==0 and rd(p)==IMG['A'][0],'%s %d %s'%(m,n,o)); shutil.rmtree(r); n+=1
            if not hit: break
        c+=n-1
    return '%d crash points'%c
def purge_backup():
    r,p=tree('pu',IMG['A'][0]); ok(run('apply',r)[0]==0 and os.path.exists(p+K.BACKUP))
    rc,o=run('purge',r); ok(rc==1 and os.path.exists(p+K.BACKUP),'must refuse without --yes: '+o)
    rc,o=run('purge',r,'--yes'); ok(rc==0 and not os.path.exists(p+K.BACKUP) and rd(p)==IMG['A'][1],o)
    ok(run('restore',r)[0]==1 and rd(p)==IMG['A'][1],'restore after purge must fail safely')
    r2,p2=tree('pu2',IMG['A'][0])
    rc,o=run('apply',r2,'--purge'); ok(rc==1 and rd(p2)==IMG['A'][0] and not os.path.exists(p2+K.BACKUP),'must refuse without --yes: '+o)
    rc,o=run('apply',r2,'--purge','--yes'); ok(rc==0 and rd(p2)==IMG['A'][1] and not os.path.exists(p2+K.BACKUP),o)
    rc,o=run('status',r2); ok(rc==0 and 'patched' in o and 'none' in o,o)
def upgrade_outdated():
    # Build a fake v2 patch that supersedes IMG['A'][1] (simulating old 3.3.2 -> UID 1000 / base hook fix)
    R=[[512*3,1024],[2*MB-512,2048],[3*MB+4096,512]]
    def apply_r(img, payload):
        p=os.path.join(W,'up_t.vdi'); open(p,'wb').write(img); x=K.Vdi(p,'r+b'); k=0
        for at,c in R: x.write(at,payload[k:k+c]); k+=c
        x.finish(); x.f.close(); q=open(p,'rb').read(); os.remove(p); return q
    def rhash(img):
        p=os.path.join(W,'up_r.vdi'); open(p,'wb').write(img); x=K.Vdi(p,'r+b'); d=b''.join(x.read(*r) for r in R); x.f.close(); os.remove(p); return H(d)
    new2=rnd.randbytes(sum(r[1] for r in R)); img2=apply_r(IMG['A'][0],new2)
    old_r=rhash(IMG['A'][1]); old_f=H(blank(IMG['A'][1]))
    info=dict(name='A',kernelsu='3.3.2',tested=True,disk=6*MB,ranges=R,
              stock=rhash(IMG['A'][0]),patched=H(new2),stock_file=H(blank(IMG['A'][0])),
              patched_file=None,prev_patched=[old_r],prev_patched_file={old_r:old_f},base_hook=True)
    orig_xz=rd(os.path.join(mk,'kernelsu','A.xz'))
    open(os.path.join(mk,'kernelsu','A.xz'),'wb').write(lzma.compress(json.dumps(info).encode()+b'\n'+new2))
    try:
        r,p=tree('upg',IMG['A'][1]); open(p+K.BACKUP,'wb').write(IMG['A'][0])
        rc,o=run('status',r); ok(rc==0 and 'outdated' in o,o)
        rc,o=run('apply',r); ok(rc==0 and rd(p)==img2 and rd(p+K.BACKUP)==IMG['A'][0],o)
        rc,o=run('status',r); ok(rc==0 and 'patched' in o and 'outdated' not in o,o)
        # Also works when stock backup was purged
        r2,p2=tree('upg2',IMG['A'][1])
        rc,o=run('apply',r2); ok(rc==0 and rd(p2)==img2 and not os.path.exists(p2+K.BACKUP),o)
        # Also works when outdated image already carries a MUMUBASE1 payload in partition 8
        r3,p3=tree('upg3',IMG['A'][1])
        with mock.patch.object(K,'has_base_payload',return_value=True):
            rc,o=run('apply',r3); ok(rc==0 and rd(p3)==img2,o)
    finally:
        open(os.path.join(mk,'kernelsu','A.xz'),'wb').write(orig_xz)
bad=0
for f in cycle,untested,refuse,reinstall,update,wrong_backup,overlay,crash,purge_backup,upgrade_outdated:
    t=time.time()
    try: m=f() or ''; s='pass'
    except Exception as e: s='FAIL'; m='%s: %s'%(type(e).__name__,str(e)[:500]); bad+=1
    print('%s  %-13s %.1fs %s'%(s,f.__name__,time.time()-t,m),flush=True)
sys.exit(bad>0)
