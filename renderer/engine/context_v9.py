"""Shared V9 worker timeline. One process per processing stage."""
from pathlib import Path
import os,sys,time,math,subprocess,json,itertools
from fractions import Fraction
BASE=Path(os.environ['V9_ROOT'])
root=Path(os.environ['V9_JOB'])
temp=root/'scratch'
info=json.loads((root/'source.json').read_text())
CFG=info['cfg']
SRC=Path(info['path'])
FPS=Fraction(info['rate'])
edges=info['edges']
A,B=map(int,os.environ['V9_RANGE'].split(','))
N=B-A
assert A in edges and B in edges and N>=8
os.environ.update(HF_HUB_OFFLINE='1',HF_HOME=str(BASE/'hf'),MPLCONFIGDIR=str(BASE/'mpl'),DA3_LOG_LEVEL='WARN')
import av,cv2,numpy as np,media
FF=media.FF
OUTPUT=media.output_format(CFG)
CANVAS=media.canvas(CFG)
HEIGHT,WIDTH=CANVAS.size
CROP_Y,CROP_X=CANVAS.crop
PIXEL_SCALE=CANVAS.scale
def frames(start,stop,w,h):return media.frames(info,start,stop,w,h)
def log(line):print(line,flush=True)
def retry_busy(fn,*args):
    for i in range(30):
        try:return fn(*args)
        except PermissionError:
            if i==29:raise
            time.sleep(.25)
