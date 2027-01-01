import sys,os,subprocess,json,importlib
from pathlib import Path
base=Path(os.environ['V9_ROOT'])
sys.path.insert(0,str(base/'ProPainter'))
ok=[];missing=[]
if sys.version_info[:2]!=(3,11):missing.append('Use the Python 3.11 worker environment.')
for module in ['av','cv2','numpy','scipy.ndimage','PIL','torch','torchvision','imageio_ffmpeg',
               'stereograft.core.depth','depth_anything_3.api','depth_anything_3.model.dualdpt','model.propainter',
               'model.recurrent_flow_completion','model.modules.flow_comp_raft']:
    try:importlib.import_module(module)
    except Exception as exc:missing.append(module+' — '+str(exc)[:150])
if not missing:ok.append('Python 3.11 and worker imports OK')
try:
    import torch
    if not torch.cuda.is_available():missing.append('CUDA unavailable. Check NVIDIA driver and PyTorch CUDA build.')
    else:ok.append('CUDA available via PyTorch '+torch.__version__)
    if not hasattr(torch.nn.functional,'grid_sample'):missing.append('Incomplete PyTorch install')
except Exception as e:missing.append(str(e))
try:
    import imageio_ffmpeg
    enc=subprocess.check_output([imageio_ffmpeg.get_ffmpeg_exe(),'-hide_banner','-encoders'],creationflags=subprocess.CREATE_NO_WINDOW)
    from output_format import ENCODERS
    found=[name for name,codec in ENCODERS.items() if b' '+codec.encode()+b' ' in enc]
    if not found:missing.append('FFmpeg needs h264_nvenc, libx264 or libx265')
    else:ok.append('FFmpeg video encoders: '+', '.join(found))
except Exception as e:missing.append(str(e))
print(json.dumps(dict(ok=ok,missing=missing)))
