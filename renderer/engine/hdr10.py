"""Keep BT.2020 PQ samples separate from the SDR analysis images."""
import struct
import numpy as np


def metadata(frame):
    tags={}
    for kind,side in frame.side_data.items():
        if kind.name=='MASTERING_DISPLAY_METADATA' and side.buffer_size>=88:
            data=bytes(side)
            if not all(struct.unpack_from('=ii',data,80)):continue
            pairs=struct.iter_unpack('=ii',data[:80])
            values=[round(num*scale/den) if den>0 else -1
                    for (num,den),scale in zip(pairs,[50000]*8+[10000]*2)]
            r,s,g,h,b,c,x,y,low,high=values
            if all(0<=v<=50000 for v in values[:8]) and 0<=low<high<=100000000:
                tags['master']=f'G({g},{h})B({b},{c})R({r},{s})WP({x},{y})L({high},{low})'
        if kind.name=='CONTENT_LIGHT_LEVEL' and side.buffer_size>=8:
            cll,fall=struct.unpack_from('=II',bytes(side))
            if 0<cll<=65535 and fall<=65535:tags['light']=f'{cll},{fall}'
    return tags


def compatible(frame):
    return ((frame.color_trc,frame.color_primaries,frame.colorspace)==(16,9,9)
            and frame.format.components[0].bits>=10)


def grade(raw,cfg):
    """Apply only shared controls in high precision. Neutral is an exact bypass."""
    import cv2
    if __package__:from .grading import curve
    else:from grading import curve
    controls={k:cfg[k] for k in ('exposure_ev','contrast','gamma','saturation','highlight_compression') if k in cfg}
    sat=controls.get('saturation',1)
    if not (controls.get('exposure_ev') or controls.get('highlight_compression') or sat!=1
            or controls.get('contrast',1)!=1 or controls.get('gamma',1)!=1):
        return raw
    levels=np.arange(65536)/65535
    # Exposure in stops of light, then shared curve controls in PQ code space.
    ev=controls.pop('exposure_ev',0)
    adjusted=levels
    if ev:
        if __package__:from . import bt2390,color
        else:import bt2390,color
        adjusted=bt2390.pq(color.tables('PQ')[0]*2**ev)
    shift=np.float32(65535*(curve(adjusted,controls)-sat*levels))
    y=cv2.transform(raw,np.float32([[.2627,.6780,.0593]]))
    delta=shift[y]
    return cv2.merge([cv2.addWeighted(channel,sat,delta,1,0,dtype=cv2.CV_16U) for channel in cv2.split(raw)])


def proxy(raw):
    # Only the network's temporary repair inputs have byte precision.
    import cv2
    return cv2.convertScaleAbs(raw,alpha=1/257)


class ProxyFrames:
    def __init__(self,raw):
        self.raw=raw
        self.shape=raw.shape
    def __getitem__(self,i):
        return proxy(self.raw[i])


def plate(folder,i,image):
    # Restore measured HDR samples after neural repair and any proxy upscaling.
    out=image.astype(np.uint16)*257
    with np.load(folder/f'found-{i}.npz') as match:
        out.reshape(-1,3)[match['idx']]=match['hdr']
    return out


def encode_args(fmt,cfg,fps,tags):
    if fmt.anaglyph or fmt.separate or cfg.get('encoder')!='x265':
        raise ValueError('HDR10 requires a packed SBS or Top and Bottom HEVC output.')
    options=['bframes=0','open-gop=0','repeat-headers=1','pools=6','log-level=error','hdr10=1',
             'hdr10-opt=1','colorprim=bt2020','transfer=smpte2084','colormatrix=bt2020nc','range=limited']
    if 'master' in tags:options.append('master-display='+tags['master'])
    if 'light' in tags:options.append('max-cll='+tags['light'])
    target=cfg['target_mbps']*fmt.bitrate_scale
    return ['-y','-f','rawvideo','-pix_fmt','rgb48le','-s',f'{fmt.width}x{fmt.height}',
            '-r',str(fps),'-i','pipe:0','-vf',
            'scale=out_color_matrix=bt2020:in_range=full:out_range=limited:flags=lanczos+accurate_rnd,'
            'setsar=1,format=yuv420p10le,setparams=range=limited:color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc',
            '-c:v','libx265','-profile:v','main10','-preset','veryfast','-crf',str(cfg['quality']),
            '-maxrate',f'{target+fmt.peak_extra}M','-bufsize',f'{target+fmt.buffer_extra}M',
            '-bf','0','-g',str(round(fps)),'-x265-params',':'.join(options),'-metadata:s:v:0',fmt.marker]
