from pathlib import Path
import os,sys,runpy,json,subprocess,shutil
import media
from fractions import Fraction
from PIL import Image, ImageDraw
import numpy as np

def sheet(job,a,b):
    from v9full_layout import config,OUTPUT
    vs=config(a,b)
    idx=(b-a)//2
    d=next(vs.prepared_maps(a+idx,a+idx+1))
    folder=job/'scratch'
    def arr(key):
        return np.load(folder/(key+'.npy'),mmap_mode='r')[idx].copy()
    source=arr('rgb')
    holes=arr('holes')
    result=Image.new('RGB',(960,903),'#162431')
    draw=ImageDraw.Draw(result)
    def tile(k,image,name):
        x,y=k%2*480,k//2*301
        draw.text((x+10,y+8),name,fill='#aff4dc',font_size=16)
        panel=Image.fromarray(image).convert('RGB')
        panel.thumbnail((480,270))
        result.paste(panel,(x+(480-panel.width)//2,y+29+(270-panel.height)//2))
    tile(0,source,'Source')
    depth=np.uint8(np.clip(d*255,0,255))
    tile(1,depth,'Depth  /  lighter is closer')
    tile(2,arr('alpha'),'Foreground matte')
    overlay=source.copy()
    overlay[holes>0]=[255,70,70]
    with np.load(folder/f'found-{idx}.npz') as match:
        overlay.reshape(-1,3)[match['idx']]=[0,255,155]
    tile(3,overlay,'Revealed areas  /  green matched, red unresolved')
    tile(4,arr('exact'),'ProPainter background')
    if OUTPUT.separate:
        with Image.open(folder/'stereo.jpg') as pair:
            tile(5,np.asarray(pair),OUTPUT.layout+'  /  input views')
    else:
        with media.av.open(str(folder/'encoded.mkv')) as c:
            f=media.batch_sample(c,b-a)
            tile(5,media.rgb(f,f.width,f.height,'PQ') if f.color_trc==16 else f.to_ndarray(format='rgb24'),'Final '+OUTPUT.layout)
    result.save(job/'stages.png')
    # Preserve just the latest source and depth sample before scratch cleanup.
    h,w=source.shape[:2]
    ref=Image.new('RGB',(w,2*h))
    ref.paste(Image.fromarray(source))
    ref.paste(Image.fromarray(depth).resize((w,h)),(0,h))
    ref.save(job/'reference.tmp',format='PNG',compress_level=1)
    (job/'reference.tmp').replace(job/'reference.png')

def main():
    task=sys.argv[1]
    job=Path(os.environ['V9_JOB'])
    cfg=json.loads((job/'request.json').read_text())
    if task=='scan':
        p=cfg.pop('path')
        info=media.inspect(p,cfg['start'],cfg['length'])
        media.output_format(cfg).check_rate(info['rate'])
        if info['sig']!=cfg.pop('sig'):raise ValueError('Source changed.')
        media.select_audio(info,cfg)
        info['cfg']=cfg
        media.check_export(info)
        info['edges']=media.scan(info,lambda msg:print(msg,flush=True))
        if 'subtitle_index' in cfg or 'subtitle_file' in cfg:
            import subtitles
            print('Preparing fixed-depth subtitles',flush=True)
            info['captions']=subtitles.extract(info,job)
        tmp=job/'source.tmp'
        tmp.write_text(json.dumps(info))
        tmp.replace(job/'source.json')
        return
    from context_v9 import A,B,edges,info,SRC,temp,OUTPUT
    if OUTPUT.separate:import multiview
    if media.signature(SRC)!=info['sig']:raise ValueError('Source changed. Start a new job.')
    if OUTPUT.vr360 and task in ('depth','encode'):
        import vr360
        if task=='depth':vr360.depth()
        else:vr360.encode()
        return
    if task=='faces':
        import v5_probe as p
        p.first=0;p.stop=B
        for i,x in enumerate(edges[:-1]):
            if not (job/f'boxes-{x}.json').is_file():
                p.first=x;p.edges=edges[i:];p.faces();break
    elif task=='depth':
        from v9full_layout import config
        vs=config(A,B)
        vs.restore([(A,B)],job)
        for f,g,l,r in vs.pieces:assert np.load(vs.cache8(f),mmap_mode='r').shape==(r-l,504,896)
    elif task=='prepare':
        import v9_prep
        v9_prep.prepare()
    elif task in ('align','recover'):
        if task=='recover' and cfg.get('hair_assist') and not (temp/'hair.done').exists():
            import hair
            hair.run()
            (temp/'hair.done').touch()
        runpy.run_module('v9_'+task,run_name='__main__')
    elif task=='paint':
        import v9_fast
        v9_fast.main(False)
    elif task=='encode':
        import v9_run
        v9_run.render(overlap=True)
        if OUTPUT.separate:multiview.check_part(OUTPUT,temp/('encoded'+OUTPUT.part_suffix),B-A)
        else:media.verify(temp/'encoded.mkv',info,B-A)
    elif task=='sheet':sheet(job,A,B)
    elif task=='mux':
        rec=json.loads((job/'join.json').read_text())
        info['output_title']=rec['title']
        parts=[job/f'part-{a:08}-{b:08}{OUTPUT.part_suffix}' for a,b in rec['batches']]
        for f,(a,b) in zip(parts,rec['batches']):
            if OUTPUT.separate:multiview.check_part(OUTPUT,f,b-a)
            else:media.verify(f,info,b-a)
        if OUTPUT.separate:multiview.mux(OUTPUT,info,parts,Path(rec['partial']))
        else:media.mux(info,parts,Path(rec['partial']))
    elif task=='verify':
        path=Path(json.loads((job/'join.json').read_text())['partial'])
        if OUTPUT.separate:multiview.verify(OUTPUT,path,info,B)
        else:media.verify(path,info,B,True,print)
    else:raise ValueError(task)

if __name__=='__main__':
    assert __debug__
    main()
