"""Embedded or external captions composited onto both views before packing."""
from fractions import Fraction
from pathlib import Path
import os
import re

import av
import numpy as np
from PIL import Image, ImageDraw, ImageFont

TEXT = {'srt', 'subrip', 'ass', 'ssa', 'mov_text', 'webvtt', 'text'}
BITMAP = {'pgssub', 'hdmv_pgs_subtitle'}

class Palette:
    """PyAV supplies PGS index planes. Read the matching palette from the display set."""
    def __init__(self):
        self.tables = {}
        self.selected = self.size = None

    def read(self, data):
        pos = 0
        while pos < len(data):
            kind = data[pos]
            end = pos + 3 + int.from_bytes(data[pos+1:pos+3], 'big')
            part = data[pos+3:end]
            pos = end
            if kind == 0x16:
                self.size = (int.from_bytes(part[:2], 'big'), int.from_bytes(part[2:4], 'big'))
                if part[7] & 128:
                    self.tables.clear()
                self.selected = part[9]
            elif kind == 0x14:
                table = self.tables.setdefault(part[0], np.zeros((256,4), np.uint8))
                values = np.frombuffer(part[2:], np.uint8).reshape(-1,5)
                idx, y, cr, cb, alpha = values.astype(float).T
                y, cr, cb = (y-16)*255/219, cr-128, cb-128
                rgba = np.stack([y+1.793*cr, y-.213*cb-.533*cr, y+2.112*cb, alpha], 1)
                table[idx.astype(int)] = np.clip(rgba.round(), 0, 255).astype(np.uint8)

    def image(self, rect):
        index = np.frombuffer(rect.planes[0], np.uint8).reshape(rect.height,-1)[:,:rect.width]
        return Image.fromarray(self.tables[self.selected][index])

def extract(info, job):
    """Use source PTS and half-open frame intervals, including cues spanning preview start."""
    fps = Fraction(info['rate'])
    cfg = info['cfg']
    external = cfg.get('subtitle_file')
    start = (0 if external else info['origin']) + float(info['offset']/fps)
    count = info['edges'][-1]
    stop = start + float(count/fps)
    k = 0 if external else cfg['subtitle_index']
    cues = []
    def frame(t):
        import math
        return max(0, min(count, math.ceil((t-start)*float(fps)-1e-6)))
    options = {}
    if external:
        p=Path(external)
        st=p.stat()
        if [st.st_size,st.st_mtime_ns]!=cfg['subtitle_sig']:
            raise ValueError('Subtitle file changed. Select it again.')
        options['format']={'.srt':'srt','.ass':'ass','.ssa':'ass','.vtt':'webvtt'}[p.suffix.lower()]
    with av.open(external or info['path'],**options) as c:
        if not 0 <= k < len(c.streams.subtitles):
            raise ValueError('The selected subtitle track is unavailable.')
        stream = c.streams.subtitles[k]
        codec = stream.codec_context.name
        if codec not in TEXT | BITMAP:
            raise ValueError('Unsupported subtitle codec: '+codec)
        palette = Palette()
        active = []
        def finish(end):
            for cue, image in active:
                if cue['begin'] < end:
                    name = f'caption-{len(cues)}.png'
                    image.save(job/name, compress_level=1)
                    cues.append(dict(cue, end=end, image=name))
            active.clear()

        seen=False
        for pkt in c.demux(stream):
            if pkt.pts is None:
                continue
            seen=True
            t = float(pkt.pts*pkt.time_base)
            if t >= stop:
                break
            a = frame(t)
            if codec in BITMAP:
                data = bytes(pkt)
                palette.read(data)
                rects = pkt.decode()
                if rects or data[:1] == b'\x16':
                    finish(a)
                for rect in rects:
                    w,h = palette.size
                    cue = dict(begin=a, box=[rect.x/w, rect.y/h, rect.width/w, rect.height/h])
                    active.append((cue, palette.image(rect)))
            else:
                b = frame(t+float(pkt.duration*pkt.time_base))
                if b <= a:
                    continue
                lines = []
                for rect in pkt.decode():
                    line = rect.dialogue.decode('utf8', errors='replace')
                    line = re.sub(r'\{\\[^}]*\}', '', line).replace(r'\N','\n').replace(r'\n','\n').replace(r'\h',' ')
                    if line.strip():
                        lines.append(line.strip())
                if lines:
                    cues.append(dict(begin=a, end=b, text='\n'.join(lines)))
        finish(count)
        if external and not seen:raise ValueError('No timed captions found in the subtitle file.')
    return cues

def lettering(text):
    font = Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'/'segoeuib.ttf'
    face = ImageFont.truetype(str(font) if font.exists() else 'DejaVuSans.ttf', 56)
    lines = []
    for line in text.splitlines():
        current = ''
        for word in line.split():
            joined = (current+' '+word).strip()
            if current and face.getlength(joined)>1640:
                lines.append(current)
                current = word
            else:
                current = joined
        if current:
            lines.append(current)
    text = '\n'.join(lines)
    style = dict(font=face, align='center', spacing=8, stroke_width=4)
    l,t,r,b = ImageDraw.Draw(Image.new('L',(1,1))).multiline_textbbox((0,0),text,**style)
    im = Image.new('RGBA',(r-l+4,b-t+4))
    ImageDraw.Draw(im).multiline_text((2-l,2-t),text,fill='white',stroke_fill='black',**style)
    im.thumbnail((1664,810),Image.Resampling.LANCZOS)
    return im, (.5-im.width/3840, .925-im.height/1080, im.width/1920, im.height/1080)

class Layer:
    def __init__(self, info, job, first, stop):
        self.job = job
        self.depth = info['cfg'].get('subtitle_depth',0)
        self.hdr = info['cfg'].get('preserve_hdr',False)
        self.cues = [c for c in info.get('captions',[]) if c['begin']<stop and c['end']>first]
        self.current = None

    def draw(self, eyes, frame):
        import torch
        active = [c for c in self.cues if c['begin']<=frame<c['end']]
        h,w = eyes.shape[-2:]
        # Positive crossed disparity places the text in front. Round the total
        # disparity just once at the stored eye width, even for half-SBS.
        delta = round(self.depth*w/1920)
        if active != self.current:
            self.tiles = []
            text = '\n'.join(c['text'] for c in active if 'text' in c)
            tiles = [lettering(text)] if text else []
            for cue in active:
                if 'image' in cue:
                    with Image.open(self.job/cue['image']) as im:
                        tiles.append((im.copy(),cue['box']))
            for im,(x,y,r,s) in tiles:
                width = min(w-abs(delta), max(1,round(w*r)))
                height = min(h, max(1,round(h*s)))
                tile = im.resize((width,height),Image.Resampling.LANCZOS)
                rgba = torch.as_tensor(np.array(tile),device=eyes.device).permute(2,0,1).float()
                if self.hdr:
                    # Map sRGB caption artwork to BT.2020 PQ with 203-nit white.
                    v=rgba[:3]/255
                    lin=torch.where(v<=.04045,v/12.92,((v+.055)/1.055)**2.4)
                    matrix=lin.new_tensor([[.6274,.3293,.0433],[.0691,.9195,.0114],[.0164,.088,.8956]])
                    p=(torch.einsum('ij,jhw->ihw',matrix,lin)*.0203)**(2610/16384)
                    rgba[:3]=255*((3424/4096+2413/128*p)/(1+2392/128*p))**(2523/32)
                left = max(0,delta,min(w-width,w-width+delta,round(x*w+delta/2)))
                top = max(0,min(h-height,round(y*h)))
                self.tiles.append((left,top,rgba))
            self.current = active
        for x,y,tile in self.tiles:
            for eye,px in zip(eyes,(x,x-delta)):
                patch = eye[:,y:y+tile.shape[1],px:px+tile.shape[2]]
                patch.lerp_(tile[:3],tile[3:]/255)
