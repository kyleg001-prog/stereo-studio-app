from v9_prep import *
from native_paint import restore_proxy
from concurrent.futures import ThreadPoolExecutor
from PIL import Image
import multiview
video=V/'encoded.mkv'
def command(dest):
    if CFG.get('preserve_hdr'):
        return FF+media.hdr10.encode_args(OUTPUT,CFG,FPS,info['hdr10_tags'])+[str(dest)]
    return FF+OUTPUT.encode_args(CFG,FPS)+[str(dest)]
@torch.inference_mode()
def render(overlap=False):
    torch.set_num_threads(2)
    cv2.setNumThreads(2)
    model=Outlines()
    edits=None
    if CFG.get('hair_assist'):
        from hair import load
        edits=load()
    paint,holes,rgb,matte=[arr(k) for k in ('exact','holes','rgb','alpha')]
    hdr=arr('hdr') if CFG.get('preserve_hdr') else None
    project=None
    if OUTPUT.vr180:
        from vr180 import Projector
        edge=CFG.get('vr_edge',0)
        projector=Projector(OUTPUT.height,info['aspect'],CFG['vr_fov'],CANVAS.size,CANVAS.crop,'cuda',edge)
        surround=arr('surround') if edge==2 else None
        def project(views,capture):
            return projector(views,surround[i] if surround is not None else None,capture)
    if OUTPUT.separate:
        pipe=multiview.encoder(OUTPUT,CFG,FPS,V,N)
    else:
        cmd=command(video)
        pipe=subprocess.Popen(cmd,stdin=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
    def cuda(x):
        return torch.as_tensor(x,device='cuda').permute(2,0,1)[None].float()/(65535 if x.dtype==np.uint16 else 255)
    def repair(background,alpha):
        # Only reveal the new plate inside the V8 background footprint, with
        # extra room for the bicubic filter. Keep the original foreground.
        area=torch.as_tensor(holes[i].copy(),device='cuda')[None,None].float()
        radius=2*PIXEL_SCALE
        w=F.max_pool2d(area,2*radius+1,1,radius).clamp_max(1)*ease((alpha-.10)/.38)*CFG['repair_blend']
        if i%48==0:
            match=(alpha[0,0]*255).round().byte().cpu().numpy()
            assert np.mean(cv2.absdiff(match,matte[i]))<.03
        return torch.lerp(background,cuda(plate),w)
    from subtitles import Layer
    captions=Layer(info,root,A,B)
    def capture(eyes):
        captions.draw(eyes,A+i)
        if not save_eyes:return
        pair=torch.cat([eyes[0],eyes[1]],dim=2).round().clamp_(0,255).byte()
        Image.fromarray(pair.permute(1,2,0).contiguous().cpu().numpy()).save(V/'stereo.jpg',quality=96,subsampling=0)
    def load_plate(j):
        if CANVAS.tiled:
            if paint.shape[1:]!=(HEIGHT,WIDTH,3):raise ValueError('Expected a native 4K repair plate.')
            image=paint[j].copy()
        else:
            image=restore_proxy(V,j,paint[j],(WIDTH,HEIGHT))
        return image if hdr is None else media.hdr10.plate(V,j,image)
    with pipe as enc, ThreadPoolExecutor(2) as pool:
        if overlap:
            ready=pool.submit(load_plate,0)
            last=None
        resets={a for a,b in cuts if a}
        for i,d in enumerate(prepared_maps(A,B)):
            if i in resets:model.reset()
            plate=ready.result() if overlap else load_plate(i)
            if overlap and i+1<N:ready=pool.submit(load_plate,i+1)
            save_eyes=OUTPUT.anaglyph and i==N//2
            result=model.render(rgb[i].copy(),d,repair=repair,hair=edits[i] if edits is not None else None,
                                capture=capture if save_eyes or captions.cues else None,
                                wide=cuda(hdr[i].copy()) if hdr is not None else None,project=project)
            if result.shape!=(OUTPUT.height,OUTPUT.width,3) or result.dtype!=(np.uint16 if hdr is not None else np.uint8):
                raise ValueError('Packed frame does not match the selected output format.')
            if OUTPUT.separate and i==N//2:
                Image.fromarray(result).save(V/'stereo.jpg',quality=96,subsampling=0)
            if overlap:
                if last:last.result()
                last=pool.submit(enc.stdin.write,memoryview(result))
            else:enc.stdin.write(result.tobytes())
            if i%96==0:print(i,time.ctime())
        if overlap:last.result()
        enc.stdin.close()
        if enc.wait():raise RuntimeError('Stereo encoder input failed')
    print('encoded',time.ctime())
