"""Output layout and working resolution are independent."""
from dataclasses import dataclass

TOOLS={'MVC':('x264-mvc.exe','tsMuxeR.exe','edge264mvc.2.dll'),'MV-HEVC':('x265-mv.exe',)}
ENCODERS={'nvenc':'h264_nvenc','x264':'libx264','x265':'libx265'}

@dataclass(frozen=True)
class Canvas:
    scale: int
    fast: bool = False
    spherical: bool = False

    @property
    def tiled(self):
        return self.scale==2 and not self.fast

    @property
    def size(self):
        return 1080*self.scale,1920*self.scale

    @property
    def crop(self):
        return 12*self.scale,22*self.scale

    @property
    def batch_limits(self):
        if self.spherical:return (320,400)
        return (640,800) if self.scale==2 else (2750,3500)

    def space(self,count):
        if self.spherical:return 3_200_000*count+2*2**30
        # RGB, matte, holes, avoidance, matched samples, depth and paint, plus headroom.
        return (90_000_000 if self.scale==2 else 19_000_000)*count+12*2**30

def canvas(cfg):
    enabled=cfg.get('native_4k',False)
    fast=cfg.get('native_4k_fast',False)
    key=cfg.get('resolution')
    if not isinstance(enabled,bool) or (enabled and (not isinstance(key,str) or key not in FORMATS or not key.startswith('4K'))):
        raise ValueError('Native 4K requires a 4K output profile.')
    if not isinstance(fast,bool) or (fast and not enabled):
        raise ValueError('Native 4K Fast requires native 4K projection.')
    if key=='4K-vr360':return Canvas(2,spherical=True)
    return Canvas(2 if enabled else 1,fast)

@dataclass(frozen=True)
class OutputFormat:
    width: int
    height: int
    level: str
    bitrate_scale: int
    peak_extra: int
    buffer_extra: int
    layout: str = 'Half-SBS'
    container: str = 'mkv'

    @property
    def separate(self):
        # SBS 180 is one packed stream even though it shares the MP4 container.
        return self.layout in ('MVC','MV-HEVC','SVAF 2ES')

    @property
    def part_suffix(self):
        return {'MVC':'.264','MV-HEVC':'.hevc'}.get(self.layout,'.mkv')

    def check_rate(self,rate):
        from fractions import Fraction
        if self.layout=='MVC' and Fraction(rate) not in (Fraction(24000,1001),24):
            raise ValueError('1080p Blu-ray MVC requires 23.976 or 24 fps. Choose another output type for this source.')

    @property
    def stacked(self):
        return self.layout.endswith('Top-and-Bottom')

    @property
    def anaglyph(self):
        return self.layout.startswith('Anaglyph ')

    @property
    def vr180(self):
        return self.layout=='SBS 180'

    @property
    def vr360(self):
        return self.layout=='SBS 360'

    @property
    def vr(self):
        return self.vr180 or self.vr360

    @property
    def stereo_mode(self):
        if self.anaglyph:return None
        return 'top_bottom' if self.stacked else 'left_right'

    @property
    def marker(self):
        return 'ANAGLYPH='+self.layout if self.anaglyph else 'stereo_mode='+self.stereo_mode

    def matches(self,stream,container_metadata=None):
        if (stream.width,stream.height)!=(self.width,self.height):return False
        mode=stream.metadata.get('stereo_mode')
        if self.vr and container_metadata is None:
            if self.vr360!=(stream.metadata.get('PROJECTION')=='360'):return False
        if self.vr and container_metadata is not None:
            mode=container_metadata.get('stereo_mode')
        if self.anaglyph:
            return mode in (None,'mono','0') and stream.metadata.get('ANAGLYPH')==self.layout
        return mode==self.stereo_mode

    @property
    def eye_size(self):
        # PyTorch interpolate expects (height, width).
        if self.anaglyph:return (self.height,self.width)
        return (self.height//2,self.width) if self.stacked else (self.height,self.width//2)

    def combine(self,eyes):
        import torch
        if not self.anaglyph:return torch.cat([eyes[0],eyes[1]],dim=1 if self.stacked else 2)
        # Derive both eyes from BT.709 luma so a saturated object is visible
        # behind either filter. Red always goes to the left lens.
        left,right=eyes[:,0]*.2126+eyes[:,1]*.7152+eyes[:,2]*.0722
        green=right if self.layout=='Anaglyph Red-Cyan' else torch.zeros_like(right)
        return torch.stack((left,green,right))

    def encode_args(self,cfg,fps,nv=None):
        if self.separate:raise ValueError('Use the multiview encoder for this output.')
        encoder=cfg.get('encoder','nvenc') if nv is None else ('nvenc' if nv else 'x264')
        target=cfg['target_mbps']*self.bitrate_scale
        args=['-y','-f','rawvideo','-pix_fmt','rgb24','-s',f'{self.width}x{self.height}',
              '-r',str(fps),'-i','pipe:0','-vf','scale=out_color_matrix=bt709,setsar=1,format=yuv420p,'
              'setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709',
              '-colorspace','bt709','-color_primaries','bt709','-color_trc','bt709',
              '-c:v',ENCODERS[encoder],
              '-bf','0','-g',str(round(fps)),'-maxrate',f'{target+self.peak_extra}M',
              '-bufsize',f'{target+self.buffer_extra}M']
        # The joiner rebuilds timestamps in packet order. Never allow B frames.
        if encoder!='x265':args+=['-profile:v','high','-level:v',self.level]
        if self.vr360:
            args+=['-preset','p5','-rc','vbr','-cq','16','-b:v','24M']
        elif encoder=='nvenc':
            args+=['-preset','p7','-tune','hq','-rc','vbr','-cq',str(cfg['quality']),
                   '-b:v',f'{target}M','-multipass','fullres','-rc-lookahead','24']
        else:
            args+=['-threads','6','-preset','fast','-crf',str(cfg['quality'])]
            if encoder=='x265':
                args+=['-x265-params','bframes=0:open-gop=0:pools=6:log-level=error']
            elif not self.anaglyph:args+=['-x264-params','frame-packing=4' if self.stacked else 'frame-packing=3']
        if self.vr360:args+=['-metadata:s:v:0','PROJECTION=360']
        return args+['-metadata:s:v:0',self.marker]

FORMATS={'1080p':OutputFormat(1920,1080,'4.1',1,1,2),
         '4K-vr360':OutputFormat(3840,1920,'5.1',1,11,26,'SBS 360','mp4'),
         'HD-vr180':OutputFormat(1920,960,'4.1',1,1,2,'SBS 180','mp4'),
         '4K-vr180':OutputFormat(3840,1920,'5.1',2,4,4,'SBS 180','mp4'),
         '1080p-full':OutputFormat(3840,1080,'5.1',2,4,4,'Full-SBS'),
         '1080p-tab':OutputFormat(1920,1080,'4.1',1,1,2,'Half Top-and-Bottom'),
         '1080p-full-tab':OutputFormat(1920,2160,'5.1',2,4,4,'Full Top-and-Bottom'),
         '4K':OutputFormat(3840,2160,'5.1',2,4,4),
         '4K-tab':OutputFormat(3840,2160,'5.1',2,4,4,'Top-and-Bottom'),
         '1080p-rb':OutputFormat(1920,1080,'4.1',1,1,2,'Anaglyph Red-Blue'),
         '4K-rb':OutputFormat(3840,2160,'5.1',2,4,4,'Anaglyph Red-Blue'),
         '1080p-rc':OutputFormat(1920,1080,'4.1',1,1,2,'Anaglyph Red-Cyan'),
         '4K-rc':OutputFormat(3840,2160,'5.1',2,4,4,'Anaglyph Red-Cyan'),
         # Multi-stream formats use a temporary full-width RGB pair before splitting views.
         '720p-svaf':OutputFormat(2560,720,'4.1',1,1,2,'SVAF 2ES','mp4'),
         '1080p-svaf':OutputFormat(3840,1080,'4.1',2,4,4,'SVAF 2ES','mp4'),
         '1080p-mvc':OutputFormat(3840,1080,'4.1',2,4,4,'MVC','m2ts'),
         '1080p-mvhevc':OutputFormat(3840,1080,'',2,4,4,'MV-HEVC','mp4'),
         '4K-mvhevc':OutputFormat(7680,2160,'',2,4,4,'MV-HEVC','mp4')}

def output_format(cfg):
    name=cfg.get('resolution','1080p')
    if not isinstance(name,str) or name not in FORMATS:
        raise ValueError('Choose a supported stereo output format.')
    return FORMATS[name]
