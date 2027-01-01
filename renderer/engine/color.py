"""Convert tagged BT.2020 PQ/HLG footage to the renderer's SDR RGB canvas."""
from functools import lru_cache
import cv2
import numpy as np
if __package__:from . import bt2390,bt2446
else:import bt2390,bt2446

def transfer(frame):
    tags={t.name for t in frame.side_data.keys()}
    if 'DOVI_RPU_BUFFER' in tags or 'DOVI_METADATA' in tags:
        raise ValueError('Dolby Vision metadata detected. Choose a separate HDR10 or SDR version.')
    mode={16:'PQ',18:'HLG'}.get(frame.color_trc)
    if mode:
        if frame.color_primaries!=9 or frame.colorspace!=9:
            raise ValueError('HDR needs BT.2020 primaries and non-constant luminance matrix tags.')
        return mode
    if frame.color_primaries==9 or frame.colorspace in (9,10):
        raise ValueError('Wide-gamut input requires PQ or HLG transfer tags. Check the source color metadata.')
    return 'SDR'

@lru_cache(maxsize=2)
def tables(mode):
    # Inverse ST 2084 or BT.2100 HLG. Use a fixed curve throughout the shot
    # so the brightness does not pump as subjects move into the frame.
    x=np.linspace(0,1,65536)
    if mode=='PQ':
        p=x**(32/2523)
        light=10000*(np.maximum(p-3424/4096,0)/(2413/128-2392/128*p))**(16384/2610)
    else:
        light=np.where(x<=.5,x*x/3,(np.exp((x-.55991073)/.17883277)+.28466892)/12)
    encoded=np.where(x<.018,4.5*x,1.099*x**.45-.099)
    return light.astype(np.float32),np.rint(encoded*255).astype(np.uint8)

TO_709=np.array([[1.660491,-.587641,-.072850],[-.124550,1.132900,-.008350],
                 [-.018151,-.100579,1.118730]],np.float32)

def rgb(frame,w,h,mode,scaler='LANCZOS',cfg=None,hdr=None):
    if __package__:from .grading import grade
    else:from grading import grade
    cfg=cfg or {}
    return grade(convert(frame,w,h,mode,scaler,cfg,hdr),cfg,hdr=mode!='SDR')

def wide_rgb(frame,w,h,scaler='LANCZOS'):
    return frame.reformat(width=w,height=h,format='rgb48le',interpolation=scaler,
                       src_colorspace='BT2020',src_color_range='JPEG' if frame.color_range==2 else 'MPEG',
                       dst_color_range='JPEG').to_ndarray()

def convert(frame,w,h,mode,scaler,cfg,hdr):
    if mode=='SDR':
        return frame.reformat(width=w,height=h,format='rgb24',interpolation=scaler).to_ndarray()
    return mapped(wide_rgb(frame,w,h,scaler),frame,mode,cfg,hdr)

def mapped(raw,frame,mode,cfg,hdr):
    method=cfg.get('tone_method',0)
    inverse,encode=tables(mode)
    light=inverse[raw]
    if mode=='HLG':
        # Reference HLG display, 1000 cd/m² and system gamma 1.2.
        y=.2627*light[:,:,0]+.6780*light[:,:,1]+.0593*light[:,:,2]
        light*=(1000*y**.2)[:,:,None]
    if method in (3,4):
        return bt2446.apply(light,TO_709,brighter=method==4)
    linear=cv2.transform(light,TO_709)
    np.maximum(linear,0,out=linear)
    # Maximum-channel Reinhard shoulder in nits. One multiplier per pixel
    # keeps highlight channel ratios stable after gamut conversion.
    peak=np.maximum(np.maximum(linear[:,:,0],linear[:,:,1]),linear[:,:,2])
    if method==2:
        tags=bt2390.metadata(frame) if hdr is None else hdr
        return bt2390.apply(linear,peak,cfg,bt2390.source_peak(cfg,tags,mode),encode)
    if method==1:
        linear*=(65535/np.hypot(peak,100))[:,:,None]
    else:
        linear*=(65535/(peak+100))[:,:,None]
    return encode[np.rint(linear).astype(np.uint16)]
