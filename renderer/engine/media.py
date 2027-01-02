"""Input timing, V9 cut detection, and frame-accurate output checks."""
from pathlib import Path
from fractions import Fraction
import subprocess, tempfile
import av, cv2, numpy as np, imageio_ffmpeg
if __package__:
    from . import color,hdr10
    from .output_format import output_format,canvas,ENCODERS
    from .color import transfer,rgb,bt2390
else:
    import color,hdr10
    from output_format import output_format,canvas,ENCODERS
    from color import transfer,rgb,bt2390

FF=[imageio_ffmpeg.get_ffmpeg_exe(),'-hide_banner','-loglevel','error','-nostdin']
RATES=[Fraction(n, d) for n,d in [(24000,1001),(24,1),(25,1),(30000,1001),(30,1)]]

def signature(p):
    stat=Path(p).stat()
    return [stat.st_size,stat.st_mtime_ns]

def tracks(streams):
    if __package__:from .subtitles import TEXT,BITMAP
    else:from subtitles import TEXT,BITMAP
    result=[]
    for i,s in enumerate(streams):
        codec=s.codec_context.name if s.codec_context else "unknown"
        label=[str(i+1),s.metadata.get('language','').upper(),{'dca':'DTS','pgssub':'PGS'}.get(codec,codec.upper())]
        if s.type=='audio' and s.codec_context:
            if codec in ('dca','dts') and s.codec_context.profile:label[-1]=s.codec_context.profile
            label.append(str(s.codec_context.channels)+' ch')
        label.append(s.metadata.get('title','').strip())
        result.append(dict(index=i,codec=codec,channels=s.codec_context.channels if s.type=='audio' and s.codec_context else None,
                           profile=s.codec_context.profile if s.type=='audio' and s.codec_context else None,
                           layout=s.codec_context.layout.name if s.type=='audio' and s.codec_context else None,
                           sample_rate=s.codec_context.sample_rate if s.type=='audio' and s.codec_context else None,
                           language=s.metadata.get('language',''),title=s.metadata.get('title',''),
                           supported=s.type=='audio' or codec in TEXT|BITMAP,label='  ·  '.join(x for x in label if x)))
    return result

def select_audio(info,cfg):
    audio=info['audio_tracks']
    i=cfg.get('audio_index',0)
    if cfg['audio']=='Mute' or (not audio and not i):info['audio']=None
    elif 0<=i<len(audio):info['audio']=audio[i]['codec']
    else:raise ValueError('Selected audio track is unavailable. Inspect the source again.')

def vr_audio_options(track,mode='Auto'):
    """Preserve the selected mix and avoid synthesizing extra channels."""
    codec=track['codec']
    channels=track.get('channels') or 0
    rate=track.get('sample_rate')
    profile=track.get('profile')
    dolby=mode=='Dolby Digital 5.1'
    if (not dolby or codec=='ac3') and rate in (32000,44100,48000) and 1<=channels<=6 and (
            codec=='ac3' or (codec=='aac' and profile in (None,'LC','AAC LC')) or
            (codec in ('mp3','mp3float') and channels<=2)):
        yield dict(copy=True,codec=codec,channels=channels,rate=rate)
    if channels>2 or dolby:
        count=min(channels or 2,6)
        layouts={1:('mono',),2:('stereo',),3:('3.0','2.1','3.0(back)'),4:('4.0','quad','quad(side)','3.1'),
                 5:('5.0','5.0(side)','4.1'),6:('5.1','5.1(side)')}[count]
        layout=track.get('layout')
        yield dict(copy=False,codec='ac3',channels=count,rate=48000,
                   layout=layout if layout in layouts else layouts[0],bitrate={1:'192k',2:'256k'}.get(count,'640k'))
    if dolby:return
    mono=channels==1
    yield dict(copy=False,codec='aac',channels=1 if mono else 2,rate=48000,
               layout='mono' if mono else 'stereo',bitrate='128k' if mono else '192k')

def vr_audio_label(track,mode='Auto'):
    plan=next(vr_audio_options(track,mode))
    codec={'ac3':'Dolby Digital','aac':'AAC','mp3float':'MP3'}.get(plan['codec'],plan['codec'].upper())
    n=plan['channels']
    size={1:'mono',2:'stereo',6:'5.1'}.get(n,f'{n} ch')
    return ('Copy ' if plan['copy'] else 'Convert to ')+codec+' '+size

def vr_audio_plan(info):
    cfg=info['cfg']
    if not info['audio'] or cfg['audio'] not in ('Auto','Dolby Digital 5.1') or not output_format(cfg).vr:return None
    # Older resumable jobs predate the audio probe. Derive the same first choice.
    return info.get('vr_audio') or next(vr_audio_options(selected_audio(info)[0],cfg['audio']))

def copying(info):
    cfg=info['cfg']
    if cfg['audio'] in ('Copy selected','Copy all tracks'):return True
    plan=vr_audio_plan(info)
    return bool(plan and plan['copy'])

MVC_AUDIO={'aac':('A_AAC','aac'),'ac3':('A_AC3','ac3'),'dca':('A_DTS','dts'),'dts':('A_DTS','dts')}

def selected_audio(info):
    tracks=info['audio_tracks']
    return tracks if info['cfg']['audio']=='Copy all tracks' else [tracks[info['cfg'].get('audio_index',0)]]

def vr_mux_flags(info):
    # Carry stereo side data into st3d. TrueHD additionally requires FFmpeg's
    # experimental MP4 muxer support. Apply the same policy to the audio probe.
    truehd=info['audio'] and copying(info) and any(t['codec']=='truehd' for t in selected_audio(info))
    return ['-strict','experimental' if truehd else 'unofficial']

def audio_input(info):
    if copying(info):
        # Seek relative to the first displayed picture, even when a priming
        # packet has a negative PTS or the container starts well above zero.
        t=info['origin']+float(info['offset']/Fraction(info['rate']))
        return ['-seek_timestamp','1','-ss',f'{t:.8f}','-i',info['path']]
    t=info['delay']+float(info['offset']/Fraction(info['rate']))
    return (['-ss',f'{t:.8f}'] if t>0 else [])+['-i',info['path']]

def audio_args(info,index=1):
    cfg=info['cfg']
    selection=f'{index}:a'
    if cfg['audio']!='Copy all tracks':selection+=':'+str(cfg.get('audio_index',0))
    args=['-map',selection]
    if copying(info):
        for i,track in enumerate(selected_audio(info)):
            for tag in ('language','title'):
                if track.get(tag):
                    args += [f'-metadata:s:a:{i}',tag+'='+track[tag]]
            if track.get('title') and output_format(cfg).container=='mp4':
                args += [f'-metadata:s:a:{i}','handler_name='+track['title']]
        # Discard packets from before a preview seek without decoding the track.
        return args+['-c:a','copy','-copypriorss:a','0']
    plan=vr_audio_plan(info)
    if plan:
        track=selected_audio(info)[0]
        if track.get('language'):args+=['-metadata:s:a:0','language='+track['language']]
        return args+['-c:a',plan['codec'],'-channel_layout:a',plan['layout'],
                     '-ar',str(plan['rate']),'-b:a',plan['bitrate']]
    if (cfg['audio']=='Auto' and info['audio']=='aac' and not output_format(cfg).separate
            and not info['offset'] and abs(info['delay'])<.001):
        return args+['-c:a','copy']
    return args+['-c:a','aac','-ac','2','-ar','48000','-b:a','192k']

def check_export(info):
    cfg=info['cfg']
    fmt=output_format(cfg)
    if fmt.vr360 and (abs(info['aspect']-2)>.02 or info.get('panorama')=='other'):
        raise ValueError('SBS 360 requires a 2:1 monoscopic equirectangular panorama. Use SBS 180 for flat video.')
    if cfg.get('preserve_hdr'):
        if not info.get('hdr10_compatible') or fmt.separate or fmt.anaglyph or cfg.get('encoder')!='x265':
            raise ValueError('HDR preservation requires BT.2020 PQ 10-bit input and packed HEVC stereo output.')
    if not fmt.separate:
        codec=ENCODERS[cfg.get('encoder','nvenc')]
        enc=subprocess.check_output(FF+['-encoders'],creationflags=subprocess.CREATE_NO_WINDOW)
        if b' '+codec.encode()+b' ' not in enc:raise ValueError('FFmpeg is missing '+codec+'. Choose another encoder.')
    if not info['audio']:return
    auto=fmt.vr and cfg['audio'] in ('Auto','Dolby Digital 5.1')
    if not auto and not copying(info):return
    if fmt.layout=='MVC':
        for track in selected_audio(info):
            if track['codec'] not in MVC_AUDIO or track['sample_rate']!=48000:
                raise ValueError('MVC copying supports 48 kHz AAC, AC-3 or DTS. Choose MKV or AAC stereo instead.')
        return
    # Probe the actual muxer before depth inference. Explicit copy stays strict.
    with tempfile.TemporaryDirectory() as tmp:
        options=vr_audio_options(selected_audio(info)[0],cfg['audio']) if auto else [None]
        for i,plan in enumerate(options):
            if auto:info['vr_audio']=plan
            flags=vr_mux_flags(info) if fmt.vr else []
            probe=Path(tmp)/f'probe-{i}.{fmt.container}'
            cmd=FF+audio_input(info)+audio_args(info,0)+flags+['-t','1','-map_metadata','-1',
                 '-map_chapters','-1',str(probe)]
            result=subprocess.run(cmd,capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode:
                reason=result.stderr.decode(errors='replace')[-350:]
                continue
            if auto:
                try:verify_audio(probe,info)
                except (ValueError,av.error.FFmpegError) as exc:
                    reason=str(exc)
                    continue
            return
        if auto:raise ValueError('Cannot export the selected audio. Choose another track or Mute. '+reason)
        raise ValueError('Cannot copy this audio to '+fmt.container.upper()+
            '. Choose another track, MKV or AAC stereo. '+reason)

def verify_audio(path,info):
    with av.open(str(path)) as c:
        tracks=list(c.streams.audio)
        if not info['audio']:
            if tracks:raise ValueError('Unexpected audio.')
            return
        cfg=info['cfg']
        if copying(info):
            source=selected_audio(info)
            if len(tracks)!=len(source):raise ValueError('Missing copied audio tracks.')
            for a,ref in zip(tracks,source):
                if (a.codec_context.name!=ref['codec'] or
                    ref.get('sample_rate') and a.codec_context.sample_rate!=ref['sample_rate'] or
                    ref.get('channels') and a.codec_context.channels!=ref['channels']):
                    raise ValueError('Copied audio codec, sample rate or channel count changed.')
        elif len(tracks)!=1:raise ValueError('Expected one audio track.')
        elif vr_audio_plan(info):
            plan=vr_audio_plan(info)
            audio=tracks[0].codec_context
            if (audio.name,audio.channels,audio.sample_rate)!=(plan['codec'],plan['channels'],plan['rate']):
                raise ValueError('The exported audio does not match the planned codec, channel count or rate.')
        last={}
        for p in c.demux(*tracks):
            if p.pts is None or not p.size:continue
            i=p.stream.index
            if p.is_corrupt or p.pts<last.get(i,p.pts):raise ValueError('Audio packet check failed.')
            last[i]=p.pts
        if len(last)!=len(tracks):raise ValueError('An audio track is empty.')

def panorama(frame,aspect):
    # FFmpeg exposes both V1 and V2 projection tags as AVSphericalMapping.
    # The first int32 is the projection enum. Zero is full equirectangular.
    side={k.name:bytes(v)[:4] for k,v in frame.side_data.items() if k.name in ('SPHERICAL','STEREO3D')}
    if side.get('STEREO3D',bytes(4))!=bytes(4):
        raise ValueError('Choose a monoscopic video. The source already contains stereo views.')
    if 'SPHERICAL' not in side:return 'unknown'
    if side['SPHERICAL']==bytes(4) and abs(aspect-2)<=.02:return '360'
    return 'other'

def inspect(path,start=0,seconds=0):
    p=Path(path).resolve(strict=True)
    if not p.is_file() or p.suffix.lower() not in ('.mkv','.mp4','.mov','.m4v','.avi','.webm'):
        raise ValueError('Select an MKV, MP4, MOV, M4V, AVI or WebM video.')
    if min(start,seconds)<0:raise ValueError('Times must be positive or zero.')
    with av.open(str(p)) as c:
        if not c.streams.video:raise ValueError('No video track found.')
        v=c.streams.video[0]
        f=next(c.decode(v),None)
        if f is None or f.pts is None:raise ValueError('No timestamped video frames.')
        fps=next((x for y in (v.average_rate,v.guessed_rate,v.base_rate) if y
                  for x in RATES if abs(float(x-y))<0.005),None)
        if not fps:raise ValueError('Use constant 23.976, 24, 25, 29.97 or 30 fps video.')
        if f.rotation or f.interlaced_frame:
            raise ValueError('Convert rotated or interlaced footage to upright progressive video first.')
        mode=transfer(f)
        if v.metadata.get('stereo_mode',c.metadata.get('stereo_mode','mono')) not in ('mono','0'):
            raise ValueError('Please choose a 2D source.')
        sar=v.sample_aspect_ratio or 1
        bitrate=v.bit_rate or c.bit_rate or (round(p.stat().st_size*8e6/c.duration) if c.duration else 0)
        return dict(path=str(p),sig=signature(p),rate=str(fps),offset=round(fps*start),
                    transfer=mode,hdr=bt2390.metadata(f) if mode!='SDR' else {},codec=v.codec_context.name,bitrate=bitrate,combined=not bool(v.bit_rate),
                    hdr10_compatible=hdr10.compatible(f),hdr10_tags=hdr10.metadata(f) if mode=='PQ' else {},
                    limit=round(fps*seconds),origin=f.time,delay=f.time-(c.start_time or 0)/1e6,
                    w=f.width,h=f.height,panorama=panorama(f,float(f.width*sar/f.height)),aspect=float(f.width*sar/f.height),
                    audio_tracks=tracks(c.streams.audio),subtitle_tracks=tracks(c.streams.subtitles),
                    audio=c.streams.audio[0].codec_context.name if c.streams.audio else None,
                    duration=(c.duration or 0)/1e6)

def decode(info,first=0,stop=None):
    rate=float(Fraction(info['rate']))
    begin=info['offset']+first
    end=info['offset']+stop if stop is not None else None
    expected=begin
    with av.open(info['path']) as c:
        v=c.streams.video[0]
        v.thread_type='AUTO'
        v.codec_context.thread_count=4
        if begin>2:
            c.seek(round((info['origin']+(begin-2)/rate)/v.time_base),stream=v)
        for f in c.decode(v):
            if f.pts is None:raise ValueError('Missing video timestamp.')
            index=(f.time-info['origin'])*rate
            if index<begin-.5:continue
            if abs(index-expected)>.15 or f.is_corrupt or f.interlaced_frame or (f.width,f.height)!=(info['w'],info['h']):
                raise ValueError(f'Inconsistent frame timing, format or damaged video at frame {expected:,}. Use progressive constant-rate video.')
            if transfer(f)!=info.get('transfer','SDR'):
                raise ValueError(f'Color transfer changes at frame {expected:,}. Use a single color format.')
            yield f
            expected+=1
            if end is not None and expected>=end:break
        if end is not None and expected!=end:raise ValueError('Unexpected end of video.')

def frames(info,start,stop,w,h,wide=None):
    ar=info['aspect']
    rw,rh=min(w,max(1,round(h*ar))),min(h,max(1,round(w/ar)))
    for i,f in enumerate(decode(info,start,stop)):
        if wide is not None:
            if not hdr10.compatible(f):raise ValueError('HDR10 input changed during rendering.')
            raw=color.wide_rgb(f,rw,rh)
            wide[i].fill(0)
            x,y=(w-rw)//2,(h-rh)//2
            wide[i,y:y+rh,x:x+rw]=hdr10.grade(raw,info['cfg'])
            im=color.mapped(raw,f,'PQ',{},info.get('hdr',{}))
        else:
            im=rgb(f,rw,rh,info.get('transfer','SDR'),cfg={} if info.get('cfg',{}).get('preserve_hdr') else info.get('cfg'),hdr=info.get('hdr',{}))
        if (rw,rh)==(w,h):yield im
        else:
            pad=np.zeros((h,w,3),np.uint8)
            x,y=(w-rw)//2,(h-rh)//2
            pad[y:y+rh,x:x+rw]=im
            yield pad

def scan(info,notify):
    sensitivity=info["cfg"]["cut_sensitivity"]
    from scipy.ndimage import median_filter
    from collections import deque
    radius=max(4,round(float(Fraction(info['rate']))*.5))
    history=deque(maxlen=2*radius+1) if output_format(info['cfg']).vr360 else None
    transitions=[]
    d=[];jump=[];prev=older=None
    for i,f in enumerate(decode(info)):
        im=rgb(f,144,80,info.get('transfer','SDR'),'FAST_BILINEAR')
        if history is not None:
            # A dissolve's midpoint approximates a blend of distinct endpoints.
            history.append(cv2.resize(im,(64,32),interpolation=cv2.INTER_AREA).astype('f'))
            if len(history)==history.maxlen:
                dist=np.abs(history[-1]-history[0]).mean()
                if dist>22:
                    err=np.abs(.5*(history[0]+history[-1])-history[radius]).mean()/dist
                    if err<.24:
                        center=i-radius
                        if not transitions or center-transitions[-1][0]>2*radius:
                            transitions.append((center,err))
                        elif err<transitions[-1][1]:transitions[-1]=(center,err)
        def delta(other):
            return 0. if other is None else sum(cv2.mean(cv2.absdiff(other,im))[:3])/3
        d.append(delta(prev));jump.append(delta(older))
        older,prev=prev,im
        if i%1200==0:notify(f'Checking timing and scene changes  ·  {i:,} frames')
        if len(d)==info['limit']:break
    if history is not None:info['dissolves']=[k for k,_ in transitions]
    n=len(d)
    if n<8:raise ValueError('Select at least eight frames within the video.')
    d=np.array(d)*sensitivity
    jump=np.array(jump)*sensitivity
    baseline=median_filter(d,size=13,mode='nearest')
    choices=np.flatnonzero((d>11)&(d>baseline*2.25+3.5) | ((d>36)&(d>1.45*baseline)))
    keep=[0]
    for k in choices:
        if k<8 or k>n-8 or min(jump[k],jump[k+1])<d[k]*.53:continue
        if k-keep[-1]<8:
            if d[k]>d[keep[-1]]:keep[-1]=int(k)
        else:keep.append(int(k))
    # Very long unbroken takes would exhaust scratch space. Split only those takes.
    target,maximum=canvas(info['cfg']).batch_limits
    edges=[0]
    for k in keep[1:]+[n]:
        while k-edges[-1]>maximum:edges.append(edges[-1]+target)
        edges.append(k)
    return edges

def mux(info,parts,dest):
    fps=Fraction(info['rate'])
    fmt=output_format(info['cfg'])
    listing=parts[0].parent/'parts.txt'
    listing.write_text(''.join("file '"+p.name+"'\n" for p in parts),encoding='ascii')
    cmd=FF+['-n','-f','concat','-safe','1','-i',str(listing)]
    if info['audio']:cmd+=audio_input(info)
    cmd+=['-map','0:v:0']
    if info['audio']:cmd+=audio_args(info)
    cmd+=['-map_metadata','-1','-map_chapters','-1','-c:v','copy']
    if fmt.vr:
        # Use exact MP4 ticks across batch boundaries.
        scale=1000 if fps.denominator==1 else 1
        clock=fps.numerator*scale
        ticks=fps.denominator*scale
        ts=f'setts=pts=N*{ticks}:dts=N*{ticks}:duration={ticks}:time_base=1/{clock}'
        cmd+=vr_mux_flags(info)+['-video_track_timescale',str(clock),
              '-movflags','+faststart+use_metadata_tags','-metadata',fmt.marker]
        if info['cfg'].get('encoder')=='x265':cmd+=['-tag:v','hvc1']
    else:
        step=f'*1000*{fps.denominator}/{fps.numerator}'
        ts=f'setts=pts=round(N{step}):dts=round(N{step}):duration=round((N+1){step})-round(N{step})'
        cmd+=['-metadata:s:v:0',fmt.marker]
    cmd+=['-bsf:v',ts,'-metadata','title='+info.get('output_title',Path(info['path']).stem),
          '-t',f"{float(info['edges'][-1]/fps):.8f}",str(dest)]
    subprocess.run(cmd,check=True,creationflags=subprocess.CREATE_NO_WINDOW)

def batch_sample(video,count):
    v=video.streams.video[0]
    v.codec_context.thread_count=2
    mid=count//2
    video.seek(int(Fraction(mid,1)/v.average_rate/v.time_base),stream=v)
    for frame in video.decode(v):
        if frame.pts is None:continue
        idx=round(frame.pts*frame.time_base*v.average_rate)
        if idx==mid:return frame
        if idx>mid:break
    raise ValueError('Missing midpoint frame in stereo batch.')

def verify(path,info,n,final=False,notify=None):
    rate=float(Fraction(info['rate']))
    fmt=output_format(info['cfg'])
    with av.open(str(path)) as c:
        v=c.streams.video[0]
        codec='hevc' if info['cfg'].get('encoder')=='x265' else 'h264'
        if final and fmt.vr and 'mp4' not in c.format.name.split(','):
            raise ValueError('Expected an MP4 container for VR output.')
        if not fmt.matches(v,c.metadata if final and fmt.vr else None) or v.codec_context.name!=codec:
            raise ValueError(f'Expected {fmt.width} × {fmt.height} left-first {codec.upper()} {fmt.layout} video.')
        preserve=info['cfg'].get('preserve_hdr')
        if preserve and (v.codec_context.profile!='Main 10' or (v.color_trc,v.color_primaries,v.colorspace)!=(16,9,9)):
            raise ValueError('Expected HEVC Main 10 with BT.2020 PQ signaling.')
        if not preserve and info.get('transfer','SDR')!='SDR' and (v.color_trc,v.color_primaries,v.colorspace)!=(1,1,1):
            raise ValueError('Expected BT.709 SDR metadata after HDR conversion.')
        if final and bool(c.streams.audio)!=bool(info['audio']):raise ValueError('Audio track check failed.')
        v.thread_type='AUTO'
        v.codec_context.thread_count=4
        v.codec_context.options={'err_detect':'explode'}
        count=0
        for x in (c.decode(v) if final else c.demux(v)):
            if not final and x.pts is None:continue
            t=float(x.pts*x.time_base)
            if count==0:t0=t
            if abs(t0)>.1 or abs(t-t0-count/rate)>.0012 or x.is_corrupt:
                raise ValueError(f'Video check failed at frame {count:,}.')
            if final and not fmt.anaglyph and not any('STEREO3D' in str(k) for k in x.side_data.keys()):
                raise ValueError('Stereo marker missing.')
            if final and preserve and (count==0 or x.key_frame):
                if not hdr10.compatible(x) or x.color_range!=1 or hdr10.metadata(x)!=info['hdr10_tags']:
                    raise ValueError(f'HDR10 signal or mastering metadata changed at frame {count}.')
            count+=1
            if notify and count%4800==0:notify(f'Verifying frame {count:,} of {n:,}')
        if count!=n:raise ValueError(f'Expected {n} frames, found {count}.')
    if final:verify_audio(path,info)
