"""Opt-in worker setup, launched only inside Studio's private Python 3.11 environment."""
from pathlib import Path
import hashlib
import os
import subprocess
import sys
import time
import urllib.request
import zipfile

HERE = Path(__file__).resolve().parent
ENCODERS = HERE/'multiview-encoders.zip'
ENCODER_HASH = '3db50ea39404f9d279033594dfd9c03ecbb23feb5c9d9ff99584ace07fce3a77'
EDGE = 'libedge264mvc-v2026.12.22-windows-x86_64'
MVC_DOWNLOADS = {
    'muxer.zip': ('https://github.com/justdan96/tsMuxer/releases/download/2.7.0/tsMuxer-2.7.0-win64.zip',
                  'e3cf117d2c6f01332188123641c63fe38ab9731ae7aa23645f6f9a261a7a301c'),
    'edge.zip': ('https://github.com/jens-duttke/edge264-mvc/releases/download/v2026.12.22/'+EDGE+'.zip',
                 'a0c6216ccb1019f69051eae708c8e071c419d438419dcf0a036e89fd8292cf0d')
}
TOOL_FILES = {
    'x264-mvc.exe': (None, 'x264-mvc.exe', 'f2fdd9d257aecc4cfed2da8ba6b15ef8afe57e96210c7ac1f4cc67aa6cf9b12b'),
    'x265-mv.exe': (None, 'x265-mv.exe', '48294e3b788b0031a2224c6c03cf00b00423c42fd12ea2bcbdd0aebd452793fe'),
    'tsMuxeR.exe': ('muxer.zip', 'tsMuxeR.exe', '12434db81e879927d78fad932bf37b5be5dca911b4bf741b1d8e0d98609cc2ab'),
    'edge264mvc-LICENSE.txt': ('edge.zip', EDGE+'/LICENSE_BSD.txt', '06b80267f1d0d7c6d0a491f5f3e86f302c11895c047ef0781f7b58448ae1c004'),
    'edge264mvc.2.dll': ('edge.zip', EDGE+'/bin/edge264mvc.2.dll', 'fd71ff8f230a0f627f3f926b553baafca0cfcce13a315571864118c0e832d3a8'),
}
DA3 = 'https://huggingface.co/depth-anything/DA3-LARGE/resolve/c54c26b16ec04d218e8d584ecf4bce082a9fcc20/'
PAINT = 'https://github.com/sczhou/ProPainter/releases/download/v0.1.0/'
ARCHIVES = {
    'StereoGraft': ('https://codeload.github.com/IsraelBenDavid/StereoGraft/zip/197dd025b4060bee76f87a99ec5d739fc3c3d65b',
                    '43bce8a405298058fdf2a2b66bf538acc21faf051de753598d24e54d065c2a5c'),
    'ProPainter': ('https://codeload.github.com/sczhou/ProPainter/zip/326782529a63d997cab80ab21439b92ed422b3d3',
                   'b04a9bb338f527a986629f65020ff581719b34ab9807a07d9d4440cf7bf625e4')
}
WEIGHTS = {
    'da3/config.json': (DA3+'config.json', '744dcaf53859490ed92fc6cb98d68d3daf624b8c54533aaf604bdb53f06321f5'),
    'da3/model.safetensors': (DA3+'model.safetensors', 'eaf2ae06df55889ad23eb245c82e2dd2a30c0cbf7e3d873a118fa5ed27a3e421'),
    'rvm_resnet50_fp32.torchscript': ('https://github.com/PeterL1n/RobustVideoMatting/releases/download/v1.0.0/rvm_resnet50_fp32.torchscript',
                                       '072adec3c75a1af773ec35d8b595612f8e3472b7a4b8a210684432b493376852'),
    'propainter/ProPainter.pth': (PAINT+'ProPainter.pth','12c070c4b48f374c91d8a2a17851140b85c159621080989f9e191bbc18bd6591'),
    'propainter/raft-things.pth': (PAINT+'raft-things.pth','fcfa4125d6418f4de95d84aec20a3c5f4e205101715a79f193243c186ac9a7e1'),
    'propainter/recurrent_flow_completion.pth': (PAINT+'recurrent_flow_completion.pth','22939a1a7900da878dbe1ccd011d646b1bfb30b8290039d8ff0e0c2fefbfd283')
}

def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

def stop():
    flag = os.environ.get('STUDIO_STOP')
    if flag and Path(flag).exists():
        raise InterruptedError('Setup stopped. Click Auto-install dependencies to continue.')

def download(path, url, sha):
    stop()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if digest(path) != sha:
            raise ValueError(f'Unexpected file at {path}. Move it aside and retry.')
        print('Verified',path.name)
        return
    part = path.with_name(path.name+'.partial')
    for attempt in range(3):
        stop()
        offset = part.stat().st_size if part.exists() else 0
        if offset and digest(part)==sha:
            part.rename(path)
            return
        try:
            print('Downloading',path.name)
            headers = {'Range':f'bytes={offset}-'} if offset else {}
            with urllib.request.urlopen(urllib.request.Request(url,headers=headers),timeout=75) as response:
                if not response.geturl().startswith('https://'):
                    raise ValueError('Expected HTTPS for '+path.name)
                if response.status==206:
                    if not response.headers.get('Content-Range','').startswith(f'bytes {offset}-'):
                        raise ValueError('Incorrect download position for '+path.name)
                else:
                    offset=0
                count=offset
                total=int(response.headers.get('Content-Length',0))+offset
                then=time.monotonic()
                with part.open('ab' if offset else 'wb') as out:
                    while chunk:=response.read(1024*1024):
                        stop()
                        out.write(chunk)
                        count+=len(chunk)
                        if time.monotonic()-then>=3:
                            pct=f'  {100*count/total:.0f}%' if total>offset else ''
                            print(f'{path.name}   {count//1048576} MiB{pct}')
                            then=time.monotonic()
            if digest(part)!=sha:
                if total>count:raise OSError('Incomplete download')
                part.rename(part.with_name(part.name+'.rejected-'+str(time.time_ns())))
                raise ValueError('Checksum mismatch for '+path.name+'. The file was not installed.')
            part.rename(path)
            return
        except InterruptedError:
            raise
        except OSError as exc:
            if getattr(exc,'code',0)==416 and offset:
                part.rename(part.with_name(part.name+'.rejected-'+str(time.time_ns())))
            if attempt==2:raise
            print('Retrying',path.name)
            time.sleep(2**attempt)

def source(base,name):
    archive=base/'.studio-setup'/(name+'.zip')
    download(archive,*ARCHIVES[name])
    folder=base/name
    with zipfile.ZipFile(archive) as z:
        for member in z.infolist():
            stop()
            parts=member.filename.split('/')[1:]
            if not parts or member.is_dir():continue
            if any(x in ('','.','..') or '\\' in x or ':' in x for x in parts):
                raise ValueError('Invalid archive path')
            if name=='ProPainter' and parts[0] not in ('core','model','RAFT','utils','LICENSE','README.md','inference_propainter.py'):
                continue
            dest=folder.joinpath(*parts)
            if not dest.resolve().is_relative_to(base):raise ValueError('Invalid setup directory')
            data=z.read(member)
            if dest.exists():
                if dest.read_bytes()!=data:raise ValueError(f'Modified source at {dest}. Move it aside before retrying.')
                continue
            dest.parent.mkdir(exist_ok=True,parents=True)
            tmp=dest.with_name(dest.name+'.partial')
            tmp.write_bytes(data)
            tmp.rename(dest)

def multiview(base):
    import tempfile
    folder=base/'stereo_tools'
    cache=base/'.studio-setup'/'multiview'
    for path in (folder,cache):
        if not path.resolve().is_relative_to(base):
            raise ValueError('Choose an engine with local tool and cache folders.')
    folder.mkdir(exist_ok=True)
    for filename,(archive,member,expected) in TOOL_FILES.items():
        stop()
        dest=folder/filename
        if dest.exists():
            if not dest.is_file():raise ValueError(f'Expected a file at {dest}')
            print('Keeping existing',filename)
            continue
        if archive:
            source_zip=cache/archive
            download(source_zip,*MVC_DOWNLOADS[archive])
        else:
            source_zip=ENCODERS
            if not source_zip.is_file() or digest(source_zip)!=ENCODER_HASH:
                raise ValueError('Copy renderer/multiview-encoders.zip from the matching Windows release or disable optional tools.')
        with zipfile.ZipFile(source_zip) as z:
            data=z.read(member)
        if hashlib.sha256(data).hexdigest()!=expected:
            raise ValueError('Checksum mismatch for '+filename)
        stop()
        # On Windows rename fails if another installer creates dest first.
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            tmp=Path(temp)/filename
            tmp.write_bytes(data)
            tmp.rename(dest)
        print('Installed',filename)

def install(base):
    if (Path(sys.prefix).resolve()!=base/'venv' or sys.prefix==sys.base_prefix
            or sys.version_info[:2]!=(3,11) or sys.maxsize<=2**32
            or not (base/'.studio-setup/managed').is_file()):
        raise ValueError('Use Auto-install dependencies inside Stereo Studio.')
    uv=base/'.studio-setup/uv.exe'
    def packages(*args):
        stop()
        subprocess.run([uv,'pip','install','--no-config','--no-progress','--python',sys.executable,*args],check=True)
    print('Installing PyTorch and torchvision for CUDA 12.8')
    packages('--no-deps','--index-url','https://download.pytorch.org/whl/cu128',
             'torch==2.9.1+cu128','torchvision==0.24.1+cu128')
    print('Installing video, image and depth packages')
    packages('-r',HERE/'worker-requirements.txt','filelock','fsspec','jinja2','networkx',
             'sympy==1.14.0','typing-extensions>=4.10','easydict','setuptools==78.1.0')
    packages('--no-deps','depth-anything-3==0.1.1')
    subprocess.run([sys.executable,'-I',HERE/'engine/lazy_export.py'],check=True)
    print('Preparing StereoGraft and ProPainter')
    for name in ARCHIVES:source(base,name)
    # A relative path keeps the pinned StereoGraft source in the private environment.
    path=base/'venv/Lib/site-packages/studio-stereograft.pth'
    path.write_text('../../../StereoGraft\n',encoding='ascii')
    print('Checking the model files')
    for name,asset in WEIGHTS.items():
        download(base/'models'/name,*asset)
    stop()
    print('Worker setup complete. Checking dependencies.')

if __name__=='__main__':
    try:
        base=Path.cwd().resolve()
        if sys.argv[1:]==['--multiview']:
            if Path(sys.prefix).resolve()!=base/'venv' or sys.prefix==sys.base_prefix:
                raise ValueError('Select a trusted Studio engine first.')
            multiview(base)
        else:
            install(base)
    except Exception as error:
        print('Setup failed:',error,file=sys.stderr)
        sys.exit(1)
