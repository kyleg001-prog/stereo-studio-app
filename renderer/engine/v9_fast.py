"""Timed fast V9 inference. Always retain stereo settings and the direct matches."""
import v9_pp as pp
from v9_motion_fast import CachedMotion
from v9_regions import windows
from v9_align import *
from concurrent.futures import ThreadPoolExecutor
import os,torch,sys
def main(regions=False):
    assert not regions
    start=time.perf_counter()
    rects={a:(0,0,960,544) for a,b in windows()}
    if full_range and PIXEL_SCALE==1:
        holes=read('holes')
        for a,b in windows():
            if not holes[a:b].any():rects[a]=None
    cv2.setNumThreads(1)
    pp.raft=pp.RAFT_bi(pp.path('raft-things'),'cuda')
    pp.flow=pp.RecurrentFlowCompleteNet(pp.path('recurrent_flow_completion')).cuda().eval().half()
    pp.net=pp.InpaintGenerator(model_path=pp.path('ProPainter')).cuda().eval().half()
    if OUTPUT.vr180 and CFG.get('vr_edge',0)==2:
        from vr180 import extend
        extend(pp,V,cuts,info['aspect'],CANVAS.crop)
        torch.cuda.empty_cache()
        print('VR180 READY',flush=True)
    motion=CachedMotion(pp.raft)
    if CANVAS.tiled:
        import native_paint
        def predict(a,b,rect,fetch):return pp.run(a,b,rect,motion,fetch)
        native_paint.render(V,windows(),pp.rgb,pp.alpha,read('holes'),predict)
        return
    tag='crop' if regions else 'exact'
    out=np.lib.format.open_memmap(V/(tag+'.npy'),'w+','uint8',shape=(length,540,960,3))
    fast_holes=read('holes') if CANVAS.fast else None
    queued={}
    print('ready',time.perf_counter()-start)
    with ThreadPoolExecutor(3) as pool:
        for lo,hi in cuts:
            last=lo
            for a in range(lo,hi,16):
                b=min(hi,a+24)
                rect=rects[a]
                for j in range(a,min(b+16,hi)):
                    if j not in queued:queued[j]=pool.submit(pp.inputs,j,fast_holes)
                def fetch(j):return queued[j].result()[0]
                if CANVAS.fast and not any(queued[j].result()[1] for j in range(a,b)):
                    rect=None
                if rect:
                    x0,y0,x1,y1=rect
                    part=pp.run(a,b,rect,motion,fetch)
                for i in range(a,b):
                    # Outside this box V9 only uses direct matches or the unmodified layer.
                    p=fetch(i)[1][2:-2].copy()
                    if rect:p[max(y0-2,0):min(y1-2,540),x0:x1]=part[i-a]
                    if i<last:
                        w=(i-a+1)/(last-a+1)
                        p=cv2.addWeighted(out[i],1-w,p,w,0)
                    out[i]=p
                queued={k:v for k,v in queued.items() if k>=a+16}
                print(round(time.perf_counter()-start,2),a,b,rect,'pairs',motion.n,'reused',motion.cache,'peak GB',round(torch.cuda.max_memory_allocated()/1e9,2))
                last=b
                if b==hi:break
            queued.clear()
    out.flush()
    print('Finished',tag,time.perf_counter()-start)
