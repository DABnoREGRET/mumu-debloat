# tests.py <kit dir> <empty work dir> : scenario tests on tiny fake installs. Run with Windows Python.
import sys,os,json,struct,hashlib,shutil,stat,subprocess,io,contextlib,time
KIT,W=map(os.path.abspath,sys.argv[1:3]); sys.dont_write_bytecode=True; sys.path.insert(0,KIT); import debloat as D
mk=os.path.join(W,'kit'); os.makedirs(os.path.join(mk,'profiles'),exist_ok=True)
for f in('debloat.py','debloat.bat','location.bat','location.py','sentry_stub.dll'): shutil.copy(os.path.join(KIT,f),mk)
real=json.load(open(os.path.join(KIT,'profiles','6.8.9.0.json'),encoding='utf-8'))
H=lambda b:hashlib.sha256(b).hexdigest(); PING=open(r'C:\Windows\System32\PING.EXE','rb').read()
def pe(seed,n):
    d=bytearray((seed*4099+i*i)%251 for i in range(n)); d[60:64]=struct.pack('<I',128); D.pe_checksum(d); return bytes(d)
STOCK={}
for ver,seed in(('6.8.9.0',1),('6.8.24.0',2)):
    p=json.loads(json.dumps(real)); p['version']=ver; p['tested']=ver=='6.8.9.0'; S={}
    for i,f in enumerate(p['files']):
        d=pe(seed*10+i,5000+seed*8+i*4) if f['pe'] else bytes([seed])*3000
        S[f['path']]=d; f.update(size=len(d),stock_sha256=H(d),edits=[dict(feature='x',note='n',offset=o,old=d[o:o+4].hex(),new=bytes(b^255 for b in d[o:o+4]).hex()) for o in(400,1000,2000)])
    if ver=='6.8.24.0':
        d12=pe(seed*10+99,5100+seed*8)
        p['files'].append(dict(path='nx_device/12.0/shell/MuMuNxDevice.exe',optional=True,size=len(d12),stock_sha256=H(d12),pe=True,edits=[dict(feature='x',note='n',offset=o,old=d12[o:o+4].hex(),new=bytes(b^255 for b in d12[o:o+4]).hex()) for o in(400,1000,2000)]))
        for g in p['remove']:
            if g['feature']=='device-browser': g['paths'].append('nx_device/12.0/shell/CefView')
            if g['feature']=='crash-reporter': g['paths'] += ['nx_device/12.0/shell/crashpad_handler.exe','nx_device/12.0/shell/MuMuNxCrashReporter.exe']
        p['deploy'] += [dict(src='location.bat',dst='nx_device/12.0/shell/location.bat',optional=True),dict(src='location.py',dst='nx_device/12.0/shell/location.py',optional=True),dict(src='sentry_stub.dll',dst='nx_device/12.0/shell/sentry.dll',backup=True,optional=True)]
        OPT12=d12
    for g in p['remove']:
        for r in g['paths']:
            if ver=='6.8.24.0' and '/12.0/' in r: continue
            S[r+'/a/b.pak' if r.endswith('CefView') else r]=b'removable %d '%seed+r.encode()
    names={k:'Mu'+k for k in p['config']['blank']}; names['player']='MuMuPlayer'
    c=('{\r\n\t"product": {"version": "%s"},\r\n\t"exe_name": %s\r\n}'%(ver,json.dumps(names,indent=2).replace('\n','\r\n'))).encode()
    for r in p['config']['paths']: S[r]=(b'\xef\xbb\xbf' if 'main' in r else b'')+c
    S['nx_main/keep.txt']=b'keep'; S['nx_main/tool.exe']=PING
    S['nx_main/sentry.dll']=b'stock sentry main %d'%seed
    S['nx_device/15.0/shell/sentry.dll']=b'stock sentry dev %d'%seed
    STOCK[ver]=S; json.dump(p,open(os.path.join(mk,'profiles',ver+'.json'),'w'))
D.HERE=mk; D.running=lambda *a:[]   # the subprocess tests below use the real check
A,B='6.8.9.0','6.8.24.0'
def put(root,rel,b):
    q=os.path.join(root,*rel.split('/')); os.makedirs(os.path.dirname(q),exist_ok=True)
    if os.path.exists(q): os.chmod(q,stat.S_IWRITE|stat.S_IREAD)
    open(q,'wb').write(b); return q
def tree(name,ver=A):
    r=os.path.join(W,name)
    for k,b in STOCK[ver].items(): put(r,k,b)
    os.chmod(os.path.join(r,'nx_main','MuMuNxMain.exe'),stat.S_IREAD); return r
def snap(r,bk=False):
    o={}
    for d,_,fs in os.walk(r):
        for f in fs:
            q=os.path.join(d,f); k=os.path.relpath(q,r).replace(os.sep,'/')
            if bk or not k.startswith('debloat_backup'): o[k]=(open(q,'rb').read(),bool(os.stat(q).st_mode&stat.S_IWRITE))
    return o
def run(mode,r,*x):
    sys.argv=['debloat.py',mode,'--root',r,*x]; o=io.StringIO()
    with contextlib.redirect_stdout(o):
        try: rc=D.main()
        except D.Stop as e: rc=1; print('STOPPED',e)
    return rc,o.getvalue()
def ok(c,m=''):
    if not c: raise AssertionError(m)
ONLY=sys.argv[3:]; T=[]; test=lambda f:(T.append(f) if not ONLY or f.__name__ in ONLY else 0) or f
@test
def cycle():
    r=tree('cycle'); a=snap(r); ok(run('status',r)[0]==0 and snap(r,True)==a); rc,o=run('apply',r); ok(rc==0,o); b=snap(r,True); ok(not any('Remote' in k or 'CefView' in k for k in snap(r)))
    ok(run('apply',r)[0]==0 and snap(r,True)==b,'second apply'); rc,o=run('restore',r); ok(rc==0 and snap(r)==a,o); ok(run('restore',r)[0]==0 and snap(r)==a); run('apply',r); ok(snap(r)=={k:v for k,v in b.items() if 'debloat_backup' not in k}); run('restore',r); ok(snap(r)==a)
def crash(mode):
    n=0; stock={k:v[0] for k,v in snap(tree('crash0-'+mode)).items()}
    while True:
        r=tree('crash%d-%s'%(n+1,mode)); 
        if mode=='restore': ok(run('apply',r)[0]==0)
        left=[n]; W0,R0=os.replace,os.remove
        def lim(f):
            def g(*a):
                if left[0]==0: raise KeyboardInterrupt
                left[0]-=1; return f(*a)
            return g
        os.replace,os.remove=lim(W0),lim(R0); hit=False
        try: run(mode,r)
        except KeyboardInterrupt: hit=True
        finally: os.replace,os.remove=W0,R0
        if n%2: rc,o=run('apply',r); ok(rc==0,'%d %s'%(n,o))
        rc,o=run('restore',r); ok(rc==0,'%d %s'%(n,o)); s={k:v[0] for k,v in snap(r).items() if not k.endswith('.debloat-tmp')}; ok(s==stock,'crash point %d'%n); n+=1
        if not hit: return n-1
@test
def crash_in_apply(): return '%d crash points'%crash('apply')
@test
def crash_in_restore(): return '%d crash points'%crash('restore')
@test
def update_to_other_version():
    r=tree('upd'); ok(run('apply',r)[0]==0)
    for k,b in STOCK[B].items(): put(r,k,b)
    rc,o=run('apply',r); ok(rc==1 and 'untested' in o,o); rc,o=run('apply',r,'--untested'); ok(rc==0,o); rc,o=run('restore',r); ok(rc==0,o); ok({k:v[0] for k,v in snap(r).items()}==STOCK[B],'old version came back')
@test
def stale_config_version():
    r=tree('stale'); run('apply',r); cfg=snap(r)['configs/install_config.json'][0]
    for k,b in STOCK[B].items():
        if not k.startswith('configs'): put(r,k,b)
    x=snap(r); rc,o=run('restore',r); ok(all(snap(r)[k][0]==STOCK[B][k] for k in STOCK[B] if not k.startswith('configs')),'downgraded')
@test
def mixed_versions_stop():
    r=tree('mix'); run('apply',r); put(r,'nx_main/MuMuNxMain.exe',b'other build'*900); x=snap(r,True)
    for m in('apply','restore'): rc,o=run(m,r); ok(rc==1 and snap(r,True)==x,m+o)
@test
def removed_file_returns():
    r=tree('ret'); run('apply',r); put(r,'nx_main/MuMuNxUpdater.exe',STOCK[A]['nx_main/MuMuNxUpdater.exe']); ok(run('apply',r)[0]==0 and 'nx_main/MuMuNxUpdater.exe' not in snap(r))
    put(r,'nx_main/MuMuNxUpdater.exe',b'different'); put(r,'nx_device/15.0/shell/MuMuNxDevice.exe',STOCK[A]['nx_device/15.0/shell/MuMuNxDevice.exe']); x=snap(r,True); rc,o=run('apply',r); ok(rc==1 and snap(r,True)==x,'changed before stopping: '+o)
    rc,o=run('restore',r); ok(rc==0 and 'WARNING' in o and snap(r)['nx_main/MuMuNxUpdater.exe'][0]==b'different',o)
@test
def missing_exe_restore():
    r=tree('miss'); a=snap(r); run('apply',r); q=os.path.join(r,'nx_main','MuMuNxMain.exe'); os.chmod(q,stat.S_IWRITE); os.remove(q); rc,o=run('restore',r); ok(rc==0 and {k:v[0] for k,v in snap(r).items()}=={k:v[0] for k,v in a.items()},o)
@test
def foreign_edits_kept():
    r=tree('hand'); q='nx_main/MuMuNxMain.exe'; d=bytearray(STOCK[A][q]); d[3000]^=1; put(r,q,bytes(d)); ok(run('apply',r)[0]==0); ok(snap(r)[q][0][3000]==d[3000]); rc,o=run('restore',r); ok(rc==0,o); ok(run('restore',r)[0]==0); g=bytearray(d); D.pe_checksum(g); ok(snap(r)[q][0]==bytes(g))
@test
def outdated_edit_removed():
    r=tree('undo'); p=os.path.join(mk,'profiles',A+'.json'); keep=open(p).read(); d=json.loads(keep); f=d['files'][0]; s=STOCK[A][f['path']]; q=os.path.join(r,*f['path'].split('/'))
    f['undo']=[dict(note='u',offset=3000,old=s[3000:3004].hex(),new='01020304')]; b=bytearray(s); b[3000:3004]=b'\1\2\3\4'; D.pe_checksum(b)
    try:
        json.dump(d,open(p,'w')); put(r,f['path'],bytes(b)); run('apply',r); ok(open(q,'rb').read()[3000:3004]==s[3000:3004],'apply')
        run('restore',r); ok(open(q,'rb').read()==s,'restore'); put(r,f['path'],bytes(b)); run('restore',r); ok(open(q,'rb').read()==s,'restore only')
    finally: open(p,'w').write(keep)
@test
def first_debloat_layout():
    r=tree('legacy'); a=snap(r); ok(run('apply',r)[0]==0); t=os.path.join(r,'debloat_backup'); v=os.path.join(t,A)
    for f in('nx_main/MuMuNxMain.exe','nx_device/15.0/shell/MuMuNxDevice.exe'): os.rename(os.path.join(v,f),os.path.join(t,os.path.basename(f)))
    os.rename(os.path.join(v,'nx_main'),os.path.join(t,'nx_main')); x=snap(r,True); ok(run('apply',r)[0]==0 and snap(r,True)==x); rc,o=run('restore',r); ok(rc==0 and snap(r)==a,o)
@test
def new_config_key_survives():
    r=tree('cfg'); run('apply',r); q='configs/install_config.json'; b=snap(r)[q][0].replace(b'"product"',b'"added": 1,\r\n\t"product"'); put(r,q,b); run('restore',r); ok(snap(r)[q][0]==STOCK[A][q].replace(b'"product"',b'"added": 1,\r\n\t"product"'))
@test
def running_programs():
    r=tree('Trò chơi 游戏'); py=[sys.executable,os.path.join(mk,'debloat.py')]
    P=lambda n:subprocess.Popen([os.path.join(r,'nx_main',n),'-n','60','127.0.0.1'],stdout=subprocess.DEVNULL)
    p=P('tool.exe'); c=lambda m:subprocess.run(py+[m,'--root',r],capture_output=True)
    try: x=c('apply'); ok(x.returncode==1 and b'tool.exe' in x.stderr,x)
    finally:
        if p.poll() is None: p.kill()
        p.wait()
    put(r,'nx_main/MuMuPlayerRemoteBackend.exe',PING); a={k:v[0] for k,v in snap(r).items()}; p=P('MuMuPlayerRemoteBackend.exe')
    try: x=c('apply'); ok(x.returncode==0 and 'nx_main/MuMuPlayerRemoteBackend.exe' not in snap(r),x); x=c('restore'); ok(x.returncode==0 and {k:v[0] for k,v in snap(r).items()}==a,x)
    finally:
        if p.poll() is None: p.kill()
        p.wait()
@test
def locked_file():
    r=tree('lock'); a={k:v[0] for k,v in snap(r).items()}; f=open(os.path.join(r,'nx_device','15.0','shell','MuMuNxDevice.exe'),'rb'); x=subprocess.run([sys.executable,os.path.join(mk,'debloat.py'),'apply','--root',r],capture_output=True,text=True); f.close(); ok(x.returncode==1 and 'STOPPED' in x.stderr and 'Traceback' not in x.stderr,x); ok(run('restore',r)[0]==0 and {k:v[0] for k,v in snap(r).items()}==a)
@test
def bat():
    d=os.path.join(W,'a & hostname & b'); shutil.copytree(mk,d); r=tree('bat & hostname ! 100%'); a=snap(r); e=dict(os.environ,NOPAUSE='1'); host=os.environ['COMPUTERNAME'].lower()
    for m in('apply','status','restore'):
        x=subprocess.run('"%s" %s --root "%s"'%(os.path.join(d,'debloat.bat'),m,r),shell=False,capture_output=True,text=True,env=e,errors='replace'); t=[l.strip().lower() for l in x.stdout.splitlines()]; ok(x.returncode==0 and host not in t,x)
    ok(snap(r)==a)
@test
def purge_mode():
    r=tree('purge_m'); ok(run('apply',r)[0]==0)
    bk=os.path.join(r,'debloat_backup'); ok(os.path.isdir(bk))
    rc,o=run('purge',r); ok(rc==1 and os.path.isdir(bk),'must refuse without --yes: '+o)
    rc,o=run('purge',r,'--yes'); ok(rc==0 and not os.path.exists(bk),o)
    ok(not any('Remote' in k or 'CefView' in k for k in snap(r)))
    ok(run('purge',r,'--yes')[0]==0,'second purge idempotent')
    ok(run('restore',r)[0]==0,'restore after purge must not crash')
@test
def vm_defaults():
    r=tree('vmdef'); rel='configs/main/customer_config.json'
    good={'customer':{'a':'\u00e9'},'setting':{'render':{'mode':'x'},'toolbar':{'topmost_items':'kHome'},'frame_setting':{'fps_limit_low':'15','desired_framerate':'60'},'resolution':{'current':'1600.0:900.0:240.0'}}}
    bad=json.loads(json.dumps(good)); bad['setting'].update(frame_setting={'fps_limit_low':'-1','desired_framerate':'0'},resolution={'current':'0.000000:0.000000:0.000000'})
    q=put(r,rel,json.dumps(bad).encode()); b=open(q,'rb').read()
    rc,o=run('status',r); ok('drop invalid frame_setting, resolution' in o and open(q,'rb').read()==b,o)
    rc,o=run('apply',r); ok(rc==0,o); c=json.load(open(q,encoding='utf-8')); ok(c=={'customer':good['customer'],'setting':{'render':{'mode':'x'},'toolbar':{'topmost_items':'kHome'}}},ascii(c))
    b=open(q,'rb').read(); ok(run('apply',r)[0]==0 and run('restore',r)[0]==0 and open(q,'rb').read()==b)
    for t in (json.dumps(good).encode(),b'{"setting":{"toolbar":{"topmost_items":"kHome"}}}',b'{broken'): put(r,rel,t); run('apply',r); ok(open(q,'rb').read()==t,t)
@test
def toolbar_template():
    r=tree('bar'); rel='configs/main/customer_config.json'; q=put(r,rel,b'{"setting":{"render":1}}'); b=open(q,'rb').read(); rc,o=run('status',r); ok('add toolbar buttons' in o and open(q,'rb').read()==b,o)
    rc,o=run('apply',r); ok(rc==0,o); ok(json.load(open(q))=={'setting':{'render':1,'toolbar':D.TOOLBAR}}); b=open(q,'rb').read(); run('apply',r); ok(open(q,'rb').read()==b)
    b=b'{"setting":{"toolbar":{"topmost_items":"kBack"}}}'; put(r,rel,b); run('apply',r); ok(open(q,'rb').read()==b,'own toolbar kept')
@test
def install_config_writable():
    r=tree('cfgw'); rc,o=run('apply',r); ok(rc==0,o)
    for rel in('configs/install_config.json','configs/main/install_config.json'):
        p=os.path.join(r,*rel.split('/'))
        ok(bool(os.stat(p).st_mode&stat.S_IWRITE),rel+' should stay writable')
        os.chmod(p,stat.S_IREAD)
    rc,o=run('status',r); ok(rc==0 and 'clear read-only flag' in o,o)
    rc,o=run('apply',r); ok(rc==0 and 'clear read-only flag' in o,o)
    for rel in('configs/install_config.json','configs/main/install_config.json'):
        p=os.path.join(r,*rel.split('/'))
        ok(bool(os.stat(p).st_mode&stat.S_IWRITE),rel+' read-only not cleared')
    rc,o=run('apply',r); ok(rc==0 and 'clear read-only flag' not in o,o)
@test
def optional_android12_engine():
    r=tree('opt12_no',ver=B)
    rc,o=run('status',r); ok(rc==0 and 'not installed (optional)' in o,o)
    rc,o=run('apply',r,'--untested'); ok(rc==0,o)
    ok(not os.path.exists(os.path.join(r,'nx_device','12.0')),'must not create 12.0 dir when absent')
    rc,o=run('restore',r); ok(rc==0,o)
    ok(not os.path.exists(os.path.join(r,'nx_device','12.0')),'restore must not create 12.0 dir when absent')
    r2=tree('opt12_yes',ver=B)
    p12=json.load(open(os.path.join(mk,'profiles',B+'.json'),encoding='utf-8'))
    f12=[f for f in p12['files'] if f['path']=='nx_device/12.0/shell/MuMuNxDevice.exe'][0]
    put(r2,f12['path'],OPT12)
    put(r2,'nx_device/12.0/shell/CefView/a/b.pak',b'cef12')
    put(r2,'nx_device/12.0/shell/crashpad_handler.exe',b'cp12')
    put(r2,'nx_device/12.0/shell/MuMuNxCrashReporter.exe',b'cr12')
    put(r2,'nx_device/12.0/shell/sentry.dll',b'stock sentry dev12')
    a=snap(r2)
    rc,o=run('apply',r2,'--untested'); ok(rc==0,o)
    s=snap(r2)
    ok('nx_device/12.0/shell/CefView/a/b.pak' not in s,'12.0 CefView not removed')
    ok('nx_device/12.0/shell/crashpad_handler.exe' not in s,'12.0 crashpad not removed')
    ok('nx_device/12.0/shell/MuMuNxCrashReporter.exe' not in s,'12.0 CrashReporter not removed')
    ok('nx_device/12.0/shell/location.bat' in s and 'nx_device/12.0/shell/location.py' in s,'12.0 location not deployed')
    ok(s['nx_device/12.0/shell/sentry.dll'][0]==open(os.path.join(mk,'sentry_stub.dll'),'rb').read(),'12.0 sentry not stubbed')
    ok(s[f12['path']][0]!=a[f12['path']][0],'12.0 MuMuNxDevice.exe not patched')
    rc,o=run('restore',r2); ok(rc==0 and snap(r2)==a,o)
@test
def apply_purge():
    r=tree('apply_p'); a=snap(r,True); bk=os.path.join(r,'debloat_backup')
    rc,o=run('apply',r,'--purge'); ok(rc==1 and snap(r,True)==a,'must refuse without --yes: '+o)
    rc,o=run('apply',r,'--purge','--yes'); ok(rc==0 and not os.path.exists(bk),o)
    s=snap(r,True)
    ok(not any('Remote' in k or 'CefView' in k or 'debloat_backup' in k for k in s))
    ok(run('status',r)[0]==0)
bad=0
for f in T:
    t=time.time()
    try: m=f() or ''; s='pass'
    except Exception as e: s='FAIL'; m='%s: %s'%(type(e).__name__,str(e)[:700]); bad+=1
    print('%s  %-26s %.1fs %s'%(s,f.__name__,time.time()-t,m),flush=True)
print('%d of %d passed'%(len(T)-bad,len(T))); sys.exit(bad>0)
