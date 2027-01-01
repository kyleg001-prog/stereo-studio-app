"""Optional multiview codecs. Each batch encodes directly from RGB, with no lossy SBS transcode."""
import os, subprocess as sp, struct, re, tempfile
from pathlib import Path
from fractions import Fraction
from contextlib import contextmanager
import av, imageio_ffmpeg
if __package__:from . import media
else:import media

FF=[imageio_ffmpeg.get_ffmpeg_exe(),'-v','error','-nostdin']
HIDDEN=getattr(sp,'CREATE_NO_WINDOW',0)

def tools():
    return Path(os.environ['V9_ROOT'])/'stereo_tools'

def run(args,**kw):
    sp.run(args,creationflags=HIDDEN,check=True,**kw)

@contextmanager
def encoder(fmt,cfg,fps,folder,count):
    w,h=fmt.width//2,fmt.height
    rate=str(fps)
    q=str(cfg['quality'])
    peak=str(min(20000,(cfg['target_mbps']*fmt.bitrate_scale+fmt.peak_extra)*500))
    convert=FF+['-y','-f','rawvideo','-s',f'{w*2}x{h}','-pix_fmt','rgb24','-r',rate,'-i','pipe:0']
    vf='scale=out_color_matrix=bt709,setsar=1,format=yuv420p,setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709'
    if fmt.layout=='SVAF 2ES':
        filters=vf+f',split[l][r];[l]crop={w}:{h}:0:0[a];[r]crop={w}:{h}:{w}:0[b]'
        convert+=['-filter_complex',filters,'-map','[a]','-map','[b]','-c:v','libx264','-preset','veryfast','-threads','3',
                  '-crf',q,'-maxrate',peak+'k','-bufsize',peak+'k','-color_primaries','bt709','-color_trc','bt709',
                  '-colorspace','bt709','-level:v','4.1','-bf','0','-g',str(round(fps)),'encoded.mkv']
        with sp.Popen(convert,cwd=folder,stdin=sp.PIPE,creationflags=HIDDEN) as enc:
            yield enc
            enc.stdin.close()
            if enc.wait():raise RuntimeError('SVAF encoding failed')
        return
    convert+=['-vf',vf,'-f','rawvideo','pipe:1']
    if fmt.layout=='MVC':
        args=[tools()/'x264-mvc.exe','--mvc','--mvc-layout','sbs','--mvc-dependent','encoded.mvc',
              '--demuxer','raw','--input-res',f'{w*2}x{h}','--threads','8','--bluray-compat','--slices','4',
              '--ref','2','--level','4.1','--vbv-maxrate',peak,'--vbv-bufsize',peak,'-o','encoded.264','-']
    else:
        (folder/'multi.cfg').write_text('--num-views 2\n--format 1\n--input -\n',encoding='ascii')
        args=[tools()/'x265-mv.exe','--multiview-config','multi.cfg','--input-res',f'{w}x{h}',
              '--pools','4','--frame-threads','1','--no-open-gop','--repeat-headers','-o','encoded.hevc']
    args[1:1]=['--fps',rate,'--frames',str(count),'--preset','veryfast' if fmt.layout=='MVC' else 'ultrafast',
               '--no-progress','--bframes','0','--aud','--keyint',str(round(fps)),'--crf',q,
               '--colorprim','bt709','--transfer','bt709','--colormatrix','bt709']
    with sp.Popen(convert,cwd=folder,stdin=sp.PIPE,stdout=sp.PIPE,creationflags=HIDDEN) as enc:
        with sp.Popen(args,cwd=folder,stdin=enc.stdout,creationflags=HIDDEN) as codec:
            enc.stdout.close()
            try:
                yield enc
            finally:
                enc.stdin.close()
            if codec.wait() or enc.wait():raise RuntimeError(fmt.layout+' encoder failed')

def nals(stream):
    # Read Annex B without loading a whole feature into memory.
    rest=b''
    while buf:=stream.read(1024*1024):
        pieces=re.split(b'\x00\x00(?:\x00)?\x01',rest+buf)
        rest=pieces.pop()
        yield from (n for n in pieces if n)
    if rest:yield rest

def hevc_pairs(path):
    # x265 emits an AUD and repeated parameter sets for each view. Keep one
    # header group per access unit so the MP4 muxer timestamps both eyes together.
    pending=False
    with path.open('rb') as stream:
        for nal in nals(stream):
            kind=(nal[0]>>1)&63
            if kind<32:
                layer=((nal[0]&1)<<5)+(nal[1]>>3)
                if layer!=int(pending) or not nal[2]&128:raise ValueError('Unexpected MV-HEVC layer or slice')
                pending=not pending
            elif pending:continue
            yield b'\0\0\0\1'+nal
    if pending:raise ValueError('Missing second HEVC view')

def check_part(fmt,part,count):
    if fmt.layout=='SVAF 2ES':
        with av.open(str(part)) as c:
            if len(c.streams.video)!=2:raise ValueError('Expected two AVC tracks')
            counts=[0,0]
            for p in c.demux(video=(0,1)):
                if p.pts is not None:counts[p.stream.index]+=1
            if counts!=[count,count]:raise ValueError('Incomplete SVAF video')
    elif fmt.layout=='MVC':
        for path,types in [(part,(1,5)),(part.with_suffix('.mvc'),(20,))]:
            with path.open('rb') as f:
                if sum((nal[0]&31) in types for nal in nals(f))!=4*count:
                    raise ValueError('Incomplete MVC batch, expected four slices per view')
    elif sum((n[4]>>1&63)<32 for n in hevc_pairs(part))!=2*count:
        raise ValueError('Incomplete MV-HEVC video')

def audio(info):
    fps=Fraction(info['rate'])
    t=info['delay']+float(info['offset']/fps)
    return ['-ss',f'{max(0,t):.8f}','-i',info['path']]

def mux(fmt,info,parts,dest):
    fps=Fraction(info['rate'])
    length=f"{float(info['edges'][-1]/fps):.8f}"
    folder=parts[0].parent
    if fmt.layout=='MVC':
        rate='24' if fps==24 else '23.976'
        def join(ext):
            return '+'.join(p.with_suffix(ext).name for p in parts)
        lines=['MUXOPT --vbr',f"V_MPEG4/ISO/AVC, {join('.264')}, fps={rate}",
               f"V_MPEG4/ISO/MVC, {join('.mvc')}, fps={rate}"]
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            if info['audio'] and media.copying(info):
                cmd=FF+media.audio_input(info)
                for num,src in enumerate(media.selected_audio(info)):
                    kind,ext=media.MVC_AUDIO[src['codec']]
                    track=Path(tmp)/f'audio-{num}.{ext}'
                    cmd+=['-map','0:a:'+str(src['index']),'-t',length,'-c:a','copy','-copypriorss:a','0',track]
                    lang=src.get('language','').lower()
                    options=', lang='+lang if re.fullmatch('[a-z]{3}',lang) else ''
                    lines.append(kind+', '+str(track.relative_to(folder))+options)
                run(cmd)
            elif info['audio']:
                track=Path(tmp)/'audio.aac'
                run(FF+audio(info)+['-map',"0:a:"+str(info['cfg'].get('audio_index',0)),'-t',length,'-c:a','aac','-ac','2','-ar','48000','-b:a','192k',track])
                lines.append('A_AAC, '+str(track.relative_to(folder)))
            control=Path(tmp)/'mux.meta'
            control.write_text('\n'.join(lines)+'\n',encoding='ascii')
            run([tools()/'tsMuxeR.exe',control,dest],cwd=folder)
        return
    svaf=fmt.layout=='SVAF 2ES'
    cmd=FF+['-n']
    if svaf:
        listing=folder/'parts.txt'
        listing.write_text(''.join("file '"+p.name+"'\n" for p in parts),encoding='ascii')
        cmd+=['-f','concat','-safe','1','-i',listing]
    else:cmd+=['-r',str(fps),'-f','hevc','-i','pipe:0']
    if info['audio']:cmd+=media.audio_input(info)
    cmd+=['-map','0:v','-c:v','copy','-map_metadata','-1','-map_chapters','-1','-video_track_timescale','120000']
    if info['audio']:cmd+=media.audio_args(info)
    step=Fraction(120000,1)/fps
    if step.denominator!=1:raise ValueError('Unsupported output frame rate')
    cmd+=['-bsf:v',f'setts=pts=N*{step}:dts=N*{step}:duration={step}:time_base=1/120000','-t',length]
    if svaf:
        run(cmd+['-disposition:v:1','default',dest])
        tag_svaf(dest)
    else:
        with sp.Popen(cmd+['-tag:v','hvc1',dest],stdin=sp.PIPE,creationflags=HIDDEN) as proc:
            for part in parts:
                for buf in hevc_pairs(part):proc.stdin.write(buf)
            proc.stdin.close()
            if proc.wait():raise RuntimeError('MV-HEVC mux failed')

def box(name,data):
    return struct.pack('>I4s',len(data)+8,name)+data

def boxes(data):
    pos=0
    while pos<len(data):
        size,name=struct.unpack_from('>I4s',data,pos)
        if size<8 or pos+size>len(data):raise ValueError('Invalid MP4 box')
        yield name,data[pos+8:pos+size]
        pos+=size

SVMI=box(b'svmi',struct.pack('>IBBI',0,3,1,0))
TREF=box(b'tref',box(b'svdp',struct.pack('>I',1)))

def tag_tracks(data,track=0):
    result=[]
    for name,body in boxes(data):
        if name==b'trak':
            fields=dict(boxes(body))
            header=fields[b'tkhd']
            ident=struct.unpack_from('>I',header,20 if header[0] else 12)[0]
            if ident in (1,2):body=tag_tracks(body,ident)
        elif name in (b'mdia',b'minf'):
            if name==b'mdia' and track==2:result.append(TREF)
            body=tag_tracks(body,track)
        elif name==b'stbl':body+=SVMI
        result.append(box(name,body))
    return b''.join(result)

def tag_svaf(path):
    # Only rewrite ftyp and the trailing moov. Never shift the large mdat payload.
    with path.open('r+b') as f:
        size=path.stat().st_size
        while f.tell()<size:
            pos=f.tell()
            length,name=struct.unpack('>I4s',f.read(8))
            if length==1:length=struct.unpack('>Q',f.read(8))[0]
            if length<8 or pos+length>size:raise ValueError('Invalid MP4 size')
            if name==b'ftyp':
                data=f.read(length-8)
                if b'isom' not in data[8:]:raise ValueError('Unsupported MP4 brands')
                f.seek(pos+8)
                f.write(b'ss01'+data[4:-4]+b'ss01')
            if name==b'moov' and pos+length==size:
                data=tag_tracks(f.read(length-8))
                if data.count(SVMI)!=2 or data.count(TREF)!=1:raise ValueError('Invalid SVAF signalling')
                f.seek(pos)
                f.write(box(name,data))
                return
            f.seek(pos+length)
    raise ValueError('Expected trailing movie header')

def verify(fmt,path,info,count):
    fps=float(Fraction(info['rate']))
    if fmt.layout=='MVC' and not media.copying(info):
        with av.open(str(path)) as c:
            if bool(c.streams.audio)!=bool(info['audio']):raise ValueError('Audio mismatch')
            if info['audio'] and not any(p.size for p in c.demux(audio=0)):raise ValueError('Empty audio')
    else:media.verify_audio(path,info)
    if fmt.layout=='MVC':
        if __package__:from .mvc_verify import verify_mvc
        else:from mvc_verify import verify_mvc
        return verify_mvc(path,tools()/'edge264mvc.2.dll',fps,count)
    svaf=fmt.layout=='SVAF 2ES'
    if svaf:
        with path.open('rb') as f:
            if f.read(12)[8:12]!=b'ss01':raise ValueError('Missing SVAF brand')
    for j in (0,1):
        with av.open(str(path)) as c:
            if len(c.streams.video)!=(2 if svaf else 1):raise ValueError('Video track count mismatch')
            s=c.streams.video[j if svaf else 0]
            if (s.width,s.height)!=fmt.eye_size[::-1] or s.codec_context.name!=('h264' if svaf else 'hevc'):
                raise ValueError('Unexpected multiview geometry or codec')
            s.codec_context.thread_count=4
            s.codec_context.options={'err_detect':'explode',**({} if svaf else {'view_ids':str(j)})}
            n=0
            for f in c.decode(s):
                if f.is_corrupt or f.time is None or abs(f.time-n/fps)>.0012 or (f.color_trc,f.color_primaries,f.colorspace)!=(1,1,1):
                    raise ValueError(f'View {j+1} frame {n} failed checks ({f.time}, {f.color_trc}, {f.color_primaries}, {f.colorspace}, {f.is_corrupt})')
                n+=1
                if n%2400==0:print('Verified view',j+1,n,flush=True)
            if n!=count:raise ValueError(f'Expected {count} frames in view {j+1}, got {n}')
