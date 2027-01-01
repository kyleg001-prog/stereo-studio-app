"""Run dependency checks against the selected standalone Python worker."""
from pathlib import Path
import os,sys,json,shutil,subprocess
HOME=Path(__file__).resolve().parent
def py(base):return base/'venv/Scripts/python.exe'
def environment(base):
    env={k:v for k,v in os.environ.items() if k.upper() not in ('PYTHONHOME','PYTHONPATH','PYTHONEXECUTABLE','PYTHONOPTIMIZE','VIRTUAL_ENV','__PYVENV_LAUNCHER__')}
    env.update(PYTHONUTF8='1',PYTHONNOUSERSITE='1',V9_ROOT=str(base),HF_HUB_OFFLINE='1',MPLCONFIGDIR=str(base/'mpl'),DA3_LOG_LEVEL='WARN')
    return env
def command(base,script,*args):
    return [str(py(base)),'-X','utf8','-u',str(HOME/'engine'/script),*args]
def capture(base,script,*args):
    r=subprocess.run(command(base,script,*args),cwd=base,env=environment(base),capture_output=True,
        text=True,encoding='utf8',errors='replace',creationflags=subprocess.CREATE_NO_WINDOW)
    if r.returncode:raise RuntimeError((r.stderr or r.stdout)[-1100:])
    return r.stdout.strip()

FILES={'models/da3/config.json':0,'models/da3/model.safetensors':1643843860,
       'models/rvm_resnet50_fp32.torchscript':108063684,
       'models/propainter/ProPainter.pth':157780510,'models/propainter/raft-things.pth':21108000,
       'models/propainter/recurrent_flow_completion.pth':20348681,
       'ProPainter/model/propainter.py':0,'ProPainter/RAFT/raft.py':0}
def optional_codecs(base,selected=None):
    from .engine.output_format import TOOLS
    errors=[];lines=[]
    for layout,names in TOOLS.items():
        folder=base/'stereo_tools'
        absent=[name for name in names if not (folder/name).is_file()]
        reason='missing '+', '.join(absent) if absent else ''
        if not reason and layout==selected:
            flag=b'--mvc-layout' if layout=='MVC' else b'--multiview-config'
            try:
                version=subprocess.run([folder/names[0],'--fullhelp'],cwd=folder,
                    capture_output=True,timeout=10,creationflags=subprocess.CREATE_NO_WINDOW)
                if flag not in version.stdout+version.stderr:reason='requires a multiview encoder build'
                if layout=='MVC':
                    import ctypes
                    if ctypes.CDLL(str(folder/names[2])).edge264mvc_api_version()>>16!=2:
                        reason='requires edge264mvc API 2'
            except (OSError,AttributeError,subprocess.TimeoutExpired) as exc:reason=str(exc)
        if reason and layout==selected:errors.append(layout+' — '+reason+'. See Setup.txt.')
        else:lines.append('Optional '+layout+' — '+(reason or 'tools present'))
    return errors,lines

def check(base,selected=None):
    missing=[];ok=[]
    if sys.platform!='win32':missing.append('Requires 64-bit Windows.')
    if not py(base).is_file():missing.append('Python 3.11 + venv + worker packages (setup step 3)')
    for p,size in FILES.items():
        f=base/p
        if not f.is_file() or not f.stat().st_size or (size and f.stat().st_size!=size):
            missing.append('Missing or unexpected size: '+p)
    if not any('size:' in x for x in missing):ok.append('DA3, RVM and ProPainter files present')
    if py(base).is_file() and sys.platform=='win32':
        try:
            res=json.loads(capture(base,'probe.py').splitlines()[-1])
            ok.extend(res['ok']);missing.extend(res['missing'])
        except Exception as e:missing.append(str(e))
    if base.exists():ok.append(f'{shutil.disk_usage(base).free/2**30:.0f} GiB free on runtime drive')
    issues,extras=optional_codecs(base,selected)
    missing.extend(issues);ok.extend(extras)
    head='NEEDS SETUP' if missing else 'CHECKS PASSED'
    report='\n'.join([head,*missing,*ok,'Runtime: '+str(base),'Instructions: '+str(HOME.parent/'Studio'/'Setup.txt')])
    return not missing,report
