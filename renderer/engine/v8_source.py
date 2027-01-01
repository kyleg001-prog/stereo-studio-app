from context_v9 import *
from concurrent.futures import ThreadPoolExecutor
def selected(lo,hi):
    return [p for p in pieces if p[3]>lo and p[2]<hi]

def cache8(a):
    return j8/f'map-{a}.npy'

def restore(urls,boxroot=BASE/'v6'):
    from opt_depth import Fast,preprocess,torch
    from v5_render import normalize,track_depth
    torch.set_num_threads(3)
    cv2.setNumThreads(3)
    todo=[]
    for lo,hi in urls:
        for p in selected(lo,hi):
            if not cache8(p[0]).exists() and p not in todo:todo.append(p)
    if not todo:return
    engine=Fast()
    engine.fixed_grid()
    def track(p,buf):
        a,b,l,r=p
        d=Fast.align(buf,r-l)
        shot=max(k for k in edges if k<=a)
        boxes=json.loads((boxroot/f'boxes-{shot}.json').read_text())
        norm,_=normalize(d,boxes,l,reuse=True)
        low=list(frames(l,r,448,252))
        z=np.lib.format.open_memmap(j8/'pending.npy','w+','float32',shape=norm.shape)
        for i,f in enumerate(track_depth(norm,low)):z[i]=f
        assert i+1==r-l and np.isfinite(z).all()
        z.flush()
        del z
        retry_busy((j8/'pending.npy').replace,cache8(a))
        log(f'V6 map ready: {a}..{b}')
    def prep(p):
        a,b,l,r=p
        return preprocess(list(frames(l,r,896,504)))
    with ThreadPoolExecutor(1) as loader,ThreadPoolExecutor(1) as tracker:
        pending=loader.submit(prep,todo[0])
        last=None
        for i,p in enumerate(todo):
            x=pending.result().cuda()
            if i+1<len(todo):pending=loader.submit(prep,todo[i+1])
            # Keep memory available for the full-resolution matting and stereo worker.
            buf=engine.compute(x)
            if last:last.result()
            last=tracker.submit(track,p,buf)
        last.result()

def prepared_maps(lo,hi):
    # Projection and the stage preview must use the exact depth used for holes.
    if not CFG.get('v10_depth'):
        yield from maps(lo,hi)
        return
    data=np.load(temp/'refined.npy',mmap_mode='r')
    if data.shape!=(N,504,896) or data.dtype!=np.float32 or not A<=lo<hi<=B:
        raise ValueError('Unexpected V10 depth batch.')
    for i in range(lo-A,hi-A):
        yield data[i].copy()

def maps(lo,hi):
    loaded={}
    for t in range(lo,hi):
        sel=[(a,l,r) for a,b,l,r in pieces if l<=t<r]
        for a in list(loaded):
            if not any(k==a for k,_,_ in sel):del loaded[a]
        for a,l,r in sel:
            if a not in loaded:
                start=time.monotonic()
                while not cache8(a).is_file():
                    if time.monotonic()-start>300:raise TimeoutError(a)
                    time.sleep(.5)
                loaded[a]=np.load(cache8(a),mmap_mode='r')
        a,l,r=sel[0]
        z=loaded[a][t-l]
        if len(sel)==2:
            u,v,_=sel[1]
            m=np.float32(.5-.5*np.cos(np.pi*(t-v)/(r-v-1)))
            z=z*(1-m)+loaded[u][t-v]*m
        yield z.copy()
