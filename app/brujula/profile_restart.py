"""Change one pinned game only after the old cabin has exited and released audio."""
import json,os,re,subprocess,sys,time
from pathlib import Path
from .audio_profiles import validate,save,load,profile_path

def allowlist_plan(before,target,other,hid):
    apps=re.findall(r'--app-reg "([^"]+)"',before)
    known={str(p).casefold() for p in (target,other,hid)}
    if '--cloak-on' not in before or '--inv-off' not in before or any(a.casefold() not in known for a in apps):
        raise RuntimeError('La configuración del mando cambió; no se amplió su acceso')
    return apps

def switch_controller(mode,run,local,gfn,hid):
    if mode not in ('vrchat-local','gfn'):raise ValueError('Destino desconocido')
    target,other=(local,gfn) if mode=='vrchat-local' else (gfn,local)
    before=run('--cloak-state','--inv-state','--app-list','--dev-list')
    apps=allowlist_plan(before,target,other,hid)
    try:
        if str(other).casefold() in {a.casefold() for a in apps}:run('--app-unreg',str(other))
        if str(target).casefold() not in {a.casefold() for a in apps}:run('--app-reg',str(target))
        after=run('--cloak-state','--inv-state','--app-list','--dev-list')
        allowed={a.casefold() for a in re.findall(r'--app-reg "([^"]+)"',after)}
        if allowed!={str(target).casefold(),str(hid).casefold()} or set(re.findall(r'--dev-hide "([^"]+)"',before))!=set(re.findall(r'--dev-hide "([^"]+)"',after)) or '--cloak-on' not in after or '--inv-off' not in after:
            raise RuntimeError('No se confirmó el aislamiento del mando')
        return {'before':before,'after':after}
    except Exception:
        current=re.findall(r'--app-reg "([^"]+)"',run('--app-list'))
        for a in current:
            if a.casefold() not in {p.casefold() for p in apps} and a.casefold() in {str(target).casefold(),str(other).casefold()}:run('--app-unreg',a)
        for a in apps:
            if a.casefold() not in {p.casefold() for p in current}:run('--app-reg',a)
        raise

def commit_switch(profile,headset,root,switch,start,resume):
    """Roll back controller/profile if the new cabin cannot be launched."""
    path=profile_path(root);prior=path.read_bytes() if path.exists() else None
    previous=load(root);receipt=None
    mode=validate(profile,headset)['mode']
    try:
        receipt=switch(mode)
        save(profile,headset,root)
        pid=start(mode,['--apply-audio-profile']+(['--listen-after-profile'] if resume else []))
        return dict(receipt,profile=profile,headset=headset,pid=pid,time=time.time(),movement='paused')
    except Exception:
        if receipt is not None:
            # Receipt is the verified old allowlist, not a guess from current settings.
            old_mode='vrchat-local' if 'vrchat.exe' in receipt['before'].casefold() else 'gfn'
            switch(old_mode)
            if prior is None:path.unlink(missing_ok=True)
            else:
                tmp=path.with_suffix('.rollback');tmp.write_bytes(prior);os.replace(tmp,path)
        raise

def launch_after_exit(request):
    import psutil
    root=Path(__file__).resolve().parents[1]
    args=[sys.executable,'-B','-m','brujula.profile_restart',str(os.getpid()),str(psutil.Process().create_time()),request['profile'],request['headset'],'1' if request.get('resume') else '0']
    log=root/'data/profile-restart.log';log.parent.mkdir(exist_ok=True)
    with log.open('ab') as out:
        subprocess.Popen(args,cwd=root,stdout=out,stderr=out,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))

def run(parent,birth,profile,headset,resume):
    import psutil
    root=Path(__file__).resolve().parents[1];main=root/'main.py'
    spec=validate(profile,headset);old_mode=os.environ.get('BRIANA_GAME_TARGET','gfn')
    hid=Path('C:/Program Files/Nefarius Software Solutions/HidHide/x64/HidHideCLI.exe')
    local=Path('C:/CONFIGURE/SteamLibrary/steamapps/common/VRChat/VRChat.exe')
    gfn=Path(os.environ['LOCALAPPDATA'])/'NVIDIA Corporation/GeForceNOW/CEF/GeForceNOW.exe'
    def app_processes():
        return [p for p in psutil.process_iter(['cmdline']) if any(str(a).replace('\\','/').casefold()==str(main).replace('\\','/').casefold() for a in p.info['cmdline'] or [])]
    def start(mode,args):
        env=os.environ.copy();env['BRIANA_GAME_TARGET']=mode
        from .window_target import ENV,remember
        env.pop(ENV,None);remember(root,'vrchat' if mode=='vrchat-local' else 'gfn')
        if mode=='vrchat-local':env['BRIANA_CAPTURE_BACKEND']='wgc'
        with (root/'data/profile-launch.log').open('ab') as out:
            return subprocess.Popen([sys.executable,str(main),'--conversation',*args],cwd=root,env=env,stdout=out,stderr=out,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)).pid
    try:
        try:
            p=psutil.Process(parent)
            if p.create_time()!=birth or not any(str(a).replace('\\','/').casefold()==str(main).replace('\\','/').casefold() for a in p.cmdline()):raise RuntimeError('El proceso anterior cambió de identidad')
            p.wait(timeout=45)
        except psutil.NoSuchProcess:pass
        deadline=time.monotonic()+5
        while app_processes() and time.monotonic()<deadline:time.sleep(.1)
        if app_processes():raise RuntimeError('La cabina anterior sigue abierta; no se abrió otra')
        if not (local if spec['mode']=='vrchat-local' else gfn).is_file():raise RuntimeError('No aparece el juego seleccionado')
        def cli(*args):return subprocess.check_output([str(hid),*args],text=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        receipt=commit_switch(profile,headset,root,lambda mode:switch_controller(mode,cli,local,gfn,hid),start,resume)
        (root/'data/profile-switch.json').write_text(json.dumps(receipt,indent=2),encoding='utf8')
    except Exception as e:
        (root/'data/audio-profile-switch-error.json').write_text(json.dumps({'detail':str(e),'time':time.time()},ensure_ascii=False),encoding='utf8')
        if not app_processes():start(old_mode,['--profile-error'])

if __name__=='__main__':run(int(sys.argv[1]),float(sys.argv[2]),sys.argv[3],sys.argv[4],sys.argv[5]=='1')
