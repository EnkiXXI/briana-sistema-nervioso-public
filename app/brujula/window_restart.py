"""Restart only the cabin to change its pinned transport; never starts a game."""
import json,os,subprocess,sys,time
from pathlib import Path

def launch_after_exit(target):
    import psutil
    from .window_target import validate
    root=Path(__file__).resolve().parents[1];target=validate(target)
    # Per-request file; no credentials, account IDs, or automatic future attachment.
    request=root/'data/window-switch-request.json';request.write_text(json.dumps(target),encoding='utf-8')
    interpreter=root.parent/'runtime/Scripts/python.exe'
    with (root/'data/window-restart.log').open('ab') as log:
        subprocess.Popen([str(interpreter if interpreter.exists() else sys.executable),'-B','-m','brujula.window_restart',str(os.getpid()),str(psutil.Process().create_time()),str(request)],
            cwd=root,stdout=log,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))

def run(parent,birth,request):
    import psutil
    from .window_target import ENV,validate,remember
    root=Path(__file__).resolve().parents[1];main=root/'main.py'
    target=validate(json.loads(Path(request).read_text(encoding='utf-8')))
    try:
        p=psutil.Process(parent)
        if p.create_time()!=birth or main.as_posix().casefold() not in [str(a).replace('\\','/').casefold() for a in p.cmdline()]:raise RuntimeError('La cabina cambió de identidad')
        p.wait(timeout=45)
    except psutil.NoSuchProcess:pass
    from . import native
    native.verify_target(target)
    mode='vrchat-local' if target['kind']=='vrchat' else 'gfn'
    env=os.environ.copy();env[ENV]=json.dumps(target);env['BRIANA_GAME_TARGET']=mode
    if mode=='vrchat-local':env['BRIANA_CAPTURE_BACKEND']='wgc'
    else:env.pop('BRIANA_CAPTURE_BACKEND',None)
    remember(root,target['kind'])
    pythonw=root.parent/'runtime/Scripts/pythonw.exe'
    with (root/'data/window-launch.log').open('ab') as log:
        subprocess.Popen([str(pythonw if pythonw.exists() else sys.executable),str(main),'--selected-window'],
            cwd=root,env=env,stdout=log,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))

if __name__=='__main__':
    try:run(int(sys.argv[1]),float(sys.argv[2]),sys.argv[3])
    except Exception as exc:
        import psutil
        root=Path(__file__).resolve().parents[1]
        (root/'data/window-switch-error.json').write_text(json.dumps({'error':str(exc),'time':time.time()}),encoding='utf-8')
        # If the target closed while restarting, reopen the cabin unbound/paused.
        # Never open a second cabin while the previous one is still alive.
        if not psutil.pid_exists(int(sys.argv[1])):
            env=os.environ.copy();env.pop('BRIANA_SELECTED_WINDOW',None)
            pythonw=root.parent/'runtime/Scripts/pythonw.exe'
            with (root/'data/window-launch.log').open('ab') as log:
                subprocess.Popen([str(pythonw),str(root/'main.py')],cwd=root,env=env,stdout=log,stderr=log,
                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
