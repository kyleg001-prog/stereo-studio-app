"""Local worker boundary for Stereo Studio. Only the desktop program uses this protocol."""
import sys,json,base64,traceback,io,re
from pathlib import Path
HOME=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(HOME))
from renderer.pipeline import Runner, SETUP_STAGES, BATCH_STAGES
from renderer.runtime_check import check
from renderer.engine.output_format import FORMATS,output_format,canvas,ENCODERS

def send(**data):
    print('@'+json.dumps(data),flush=True)

def schema():
    stages=json.loads((HOME/'Studio'/'settings.json').read_text(encoding='utf-8-sig'))
    if tuple(s['step'] for s in stages)!=SETUP_STAGES+BATCH_STAGES:
        raise ValueError('The settings file and renderer versions do not match.')
    return stages

def local_path(raw,kind):
    value=raw.strip().strip('"')
    p=Path(value)
    if not p.is_absolute() or value.startswith(('\\\\','//')) or ':' in value[2:]:
        raise ValueError('Choose an absolute local drive path.')
    p=p.resolve(strict=True)
    if kind=='file' and (not p.is_file() or p.suffix.lower() not in ('.mkv','.mov','.mp4','.avi','.webm','.m4v')):
        raise ValueError('Choose an MKV, MOV, MP4, M4V, WebM or AVI video.')
    if kind=='folder' and not p.is_dir():
        raise ValueError('Choose an existing output folder.')
    return p

class Pause(Exception):pass
class DesktopRunner(Runner):
    show_hair=False
    def update_batch(self,stats):
        send(batch=self.prefix,**stats)
    def launch(self,step,a,b):
        self.show_hair=step=='recover' and self.cfg.get('hair_assist') and not (self.job/'scratch'/'hair.done').is_file()
        self.show_surround=step=='paint' and self.ai_edges
        send(stage='hair' if self.show_hair else 'vr180' if self.show_surround else step,batch=self.prefix,log=str(self.job/'render.log'))
        super().launch(step,a,b)
    def tick(self,step,a,b,lines=(),finished=False):
        if getattr(self,'show_surround',False) and (finished or any(
                line.startswith(('VR180 READY','PAINT_WORK ')) or ' pairs ' in line for line in lines)):
            self.show_surround=False
            send(stage='paint',batch=self.prefix)
        if self.show_hair and (self.job/'scratch'/'hair.done').is_file():
            self.show_hair=False
            send(stage='recover',batch=self.prefix)
        super().tick(step,a,b,lines,finished)
    def published(self,part,a,b):
        send(sheet=str(self.job/'stages.png'))
        try:
            if self.fmt.separate:
                image=(self.job/'scratch'/'stereo.jpg').read_bytes()
                meta=f'Batch {self.prefix}    ·    Frame {a+(b-a)//2:,}    ·    {self.fmt.layout} input views'
                mode='left_right'
            else:image,meta,mode=batch_frame(part,self.prefix,self.cfg['start'])
            if self.fmt.anaglyph:
                (self.job/'scratch'/'stereo.jpg').replace(self.job/'last-eyes.jpg')
            path=self.job/'last-batch.jpg'
            tmp=path.with_suffix('.tmp')
            tmp.write_bytes(image)
            tmp.replace(path)
            send(batchFile=str(path),batchName=meta,batchMode=mode,reference=str(self.job/'reference.png'))
        except Exception as exc:
            send(previewError=str(exc))

def batch_frame(part,number,offset=0):
    import av,re
    from renderer.engine.media import batch_sample
    match=re.fullmatch(r'part-(\d+)-(\d+)\.mkv',part.name)
    if not match:raise ValueError('Expected a completed batch.')
    a,b=map(int,match.groups())
    with av.open(str(part)) as video:
        v=video.streams.video[0]
        mode=v.metadata.get('stereo_mode')
        fmt=next((p for p in FORMATS.values() if not p.separate and p.matches(v)),None)
        if fmt is None:
            raise ValueError('Invalid stereo batch format.')
        if fmt.anaglyph:mode='anaglyph'
        if fmt.vr180:mode='vr180'
        if fmt.vr360:mode='vr360'
        rate=v.average_rate
        frame=batch_sample(video,b-a)
        idx=a+round(frame.pts*frame.time_base*rate)
        sec=int(offset+idx/rate)
        meta=f'Batch {number}    ·    {v.width} × {v.height}    ·    Frame {idx:,}    ·    {sec//3600:02d}:{sec//60%60:02d}:{sec%60:02d}'
        buf=io.BytesIO()
        if frame.color_trc==16:
            from renderer.engine import media
            from PIL import Image
            image=Image.fromarray(media.rgb(frame,v.width,v.height,'PQ'))
            meta+='    ·    HDR10 (SDR preview)'
        else:image=frame.to_image()
        image.save(buf,format='JPEG',quality=96,subsampling=0)
        return buf.getvalue(),meta+'    ·    '+fmt.layout,mode

def convert_to_sdr(fmt,settings):
    if fmt.vr360:return 1
    if fmt.vr180:return settings.get('vr_hdr_to_sdr',1)
    return settings.get('hdr_to_sdr',0)

def plan(req):
    from renderer.engine import grading
    base=Path(req['runtime']).resolve(strict=True)
    src=local_path(req['source'],'file')
    dest=local_path(req['folder'],'folder')
    start,length=req['start'],req['length']
    if not (0<=start<=604800 and 0<=length<=86400):raise ValueError('Time selection outside the supported range.')
    fmt=output_format(req)
    if req['audio'] not in ('Auto','Mute','AAC stereo','Copy selected','Copy all tracks') and not (
            fmt.vr and req['audio']=='Dolby Digital 5.1'):
        raise ValueError('Invalid audio mode.')
    st=src.stat()
    settings=dict(path=str(src),sig=[st.st_size,st.st_mtime_ns],start=start,length=length,audio=req['audio'])
    encoder=req.get('encoder','nvenc')
    if fmt.vr360:
        if encoder!='nvenc' or req.get('native_4k_fast'):
            raise ValueError('SBS 360 uses native 4K with H.264 NVENC.')
        if req.get('subtitle_file') or req.get('subtitle_index',-1)!=-1:
            raise ValueError('Turn off subtitle burn-in for SBS 360.')
    if encoder not in ENCODERS or (fmt.separate and encoder!='nvenc'):
        raise ValueError('Choose a supported video encoder for this output.')
    if encoder!='nvenc':settings['encoder']=encoder
    if req.get('preserve_hdr'):
        if fmt.separate or fmt.anaglyph or convert_to_sdr(fmt,req['settings']):
            raise ValueError('HDR10 preservation requires SBS or Top and Bottom with SDR conversion off.')
        settings.update(preserve_hdr=True,encoder='x265')
    if req.get('subtitle_file'):
        if req.get('subtitle_index',-1)!=-1:raise ValueError('Choose a file or an embedded subtitle track.')
        sub=local_path(req['subtitle_file'],'subtitle')
        if not sub.is_file() or sub.suffix.lower() not in ('.srt','.ass','.ssa','.vtt'):
            raise ValueError('Choose an SRT, ASS, SSA or WebVTT subtitle file.')
        size=sub.stat()
        settings.update(subtitle_file=str(sub),subtitle_sig=[size.st_size,size.st_mtime_ns])
    for key,default,lo,hi in [('audio_index',0,0,65535),('subtitle_index',-1,-1,65535),('subtitle_depth',0,-12,12)]:
        n=req.get(key,default)
        if type(n)!=int or not lo<=n<=hi:raise ValueError('Invalid '+key)
        if n!=default and not (key=='audio_index' and req['audio'] in ('Mute','Copy all tracks') or
                               key=='subtitle_depth' and req.get('subtitle_index',-1)==-1 and 'subtitle_file' not in settings):
            settings[key]=n
    # Keep the original job key for all existing HD checkpoints.
    if output_format(req)!=FORMATS['1080p']:
        settings['resolution']=req['resolution']
    work=canvas(req)
    if work.scale==2:settings['native_4k']=True
    if work.fast:settings['native_4k_fast']=True
    if fmt.vr360:settings.update(target_mbps=24,quality=16)
    for stage in schema():
        if fmt.vr360 and stage['step']!='scan':continue
        for meta in stage['settings']:
            name=meta['key']
            if name in ('vr_edge','vr_fov') and not fmt.vr180:continue
            if name in ('hdr_to_sdr','vr_hdr_to_sdr'):continue  # Only the effective mode affects checkpoints.
            if settings.get('preserve_hdr') and (name=='tone_method' or name.startswith(('rh_','bt_'))):continue
            optional=name in ('v10_depth','hair_assist') or (stage['step']=='scan' and name!='cut_sensitivity')
            neutral={'bt_saturation':1,'bt_display':0,'bt_input_ev':0}.get(name,meta['value'])
            if name.startswith('rh_'):
                if settings.get('tone_method',0)!=0:continue
                neutral=1 if name=='rh_saturation' else int(name[4:])
            value=req['settings'].get(name,neutral) if optional or name in ('vr_edge','vr_fov') else req['settings'][name]
            if type(value) not in (int,float) or not meta['minimum']<=value<=meta['maximum']:
                raise ValueError('Out of range: '+name)
            if meta['integer'] and int(value)!=value:
                raise ValueError('Expected a whole number: '+name)
            if name.startswith('bt_') and settings.get('tone_method')!=2:continue
            if optional and value==neutral:continue
            settings[name]=int(value) if meta['integer'] else float(value)
    points=grading.outputs(settings)
    if points!=sorted(points):raise ValueError('Reinhard output levels must increase or stay level.')
    label=req.get('label','')
    filename=req.get('output_name')
    if filename is not None:
        if (not isinstance(filename,str) or not filename.strip() or len(filename.encode('utf-16-le'))>510
            or re.search(r'[<>:"/\\|?*\x00-\x1f]',filename) or filename!=filename.strip()
            or Path(filename).is_reserved() or Path(filename).suffix.lower()!='.'+fmt.container
            or not Path(filename).stem.strip(' .')):
            raise ValueError('Choose a valid Windows filename ending in .'+fmt.container)
        if (dest/filename).resolve()==src:raise ValueError('Choose a different name to protect the source video.')
    elif not re.fullmatch(r'[\w .()-]{1,48}',label) or not label.strip():
        raise ValueError('Use a short output label with letters, numbers, spaces or dashes.')
    def interrupt():
        if Path(req['pause']).exists():raise Pause()
    return DesktopRunner(base,settings,dest,label,interrupt,lambda n:send(progress=n),output_name=filename)

def inspect(req):
    from renderer.engine import media
    from PIL import Image
    from fractions import Fraction
    path=local_path(req['source'],'file')
    info=media.inspect(path)
    fps=float(Fraction(info['rate']))
    start=req['start']
    if info['duration'] and start>=info['duration']:raise ValueError('Preview start is beyond the end of this video.')
    info['offset']=round(start*Fraction(info['rate']))
    frame=next(media.decode(info,0,1),None)
    if frame is None:raise ValueError('No frame at the selected time.')
    w=max(1,min(768,round(432*info['aspect'])))
    h=max(1,min(432,round(768/info['aspect'])))
    buf=io.BytesIO()
    cfg=req.get('settings',{})
    fmt=output_format(req)
    if info['hdr10_compatible'] and not (convert_to_sdr(fmt,cfg) or fmt.separate or fmt.anaglyph):
        raw=media.hdr10.grade(media.color.wide_rgb(frame,w,h),cfg)
        preview=media.color.mapped(raw,frame,'PQ',{},info['hdr'])
    else:preview=media.rgb(frame,w,h,info['transfer'],cfg=cfg,hdr=info['hdr'])
    Image.fromarray(preview).save(buf,format='JPEG',quality=90)
    peak=media.bt2390.source_peak(req.get('settings',{}),info['hdr'],info['transfer'])
    for track in info['audio_tracks']:
        track['vrAuto']=media.vr_audio_label(track)
        track['vrDolby']=media.vr_audio_label(track,'Dolby Digital 5.1')
    send(peak=peak,mastering=info['hdr'].get('mastering',0),cll=info['hdr'].get('cll',0),
         thumb=base64.b64encode(buf.getvalue()).decode('ascii'),rate=round(fps,3),
         codec=info['codec'],transfer=info['transfer'],hdr10=info['hdr10_compatible'],mbps=round(info['bitrate']/1e6,2),
         panorama=info['panorama'],aspect=info['aspect'],combined=info['combined'],width=info['w'],height=info['h'],
         duration=info['duration'],audio=info['audio'] or 'Silent',
         audioTracks=info['audio_tracks'],subtitleTracks=info['subtitle_tracks'])

def main(req):
    action=req['action']
    if action=='check':
        valid,report=check(Path(req['runtime']).resolve())
        send(valid=valid,report=report)
    elif action=='inspect':inspect(req)
    elif action=='monitor':
        from renderer.progress import external
        send(**external(Path(req['runtime'])/'v9full'))
    elif action=='checkpoint':
        r=plan(req)
        send(resumable=not r.out.exists() and (r.job/'source.json').is_file() and
             (not (r.job/'join.json').exists() or (r.job/'scratch'/'state.json').is_file()
              or any(r.job.glob('part-*'+r.fmt.part_suffix))))
    elif action=='batch':
        parts=sorted((Path(req['runtime'])/'v9full').glob('part-*.mkv'))
        if not parts:raise ValueError('No completed batches yet.')
        image,meta,mode=batch_frame(parts[-1],len(parts))
        send(batchFrame=base64.b64encode(image).decode('ascii'),batchName=meta,batchMode=mode)
    elif action=='render':
        r=plan(req)
        # A UI estimate only. Use the exact frame count once scanning finishes.
        r.frame_hint=max(0,int(req.get('frame_hint',0)))
        send(output=str(r.out),log=str(r.job/'render.log'),stage='check')
        valid,report=check(r.base,r.fmt.layout)
        if not valid:raise RuntimeError(report)
        output,sheet=r.run()
        send(done=True,output=str(output),sheet=str(sheet))
    else:raise ValueError('Unknown request.')

if __name__=='__main__':
    try:main(json.loads(sys.stdin.readline()))
    except Pause:send(paused=True)
    except Exception as exc:
        traceback.print_exc()
        send(error=str(exc) or type(exc).__name__)
        sys.exit(1)
