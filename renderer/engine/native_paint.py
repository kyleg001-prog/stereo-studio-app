"""Prepare background repairs and keep registered source matches at full resolution."""
import cv2
import numpy as np

def proxy_inputs(folder,i,raw,alpha,holes=None):
    plate=raw.copy()
    mask=np.uint8(alpha>14)*255
    with np.load(folder/f'found-{i}.npz') as match:
        idx=match['idx']
        plate.reshape(-1,3)[idx]=match['rgb']
        mask.ravel()[idx]=0
    def proxy(x):
        a=cv2.resize(x,(960,540),interpolation=cv2.INTER_AREA)
        return cv2.copyMakeBorder(a,2,2,0,0,cv2.BORDER_REPLICATE)
    needed=True
    if holes is not None:
        # Same UHD footprint as v9_run.repair. Matched pixels were cleared above.
        area=cv2.dilate(holes,np.ones((9,9),np.uint8))
        needed=bool(np.any((area>0)&(alpha>=25)&(mask>0)))
    m=proxy(mask)>0
    # Protect subpixel silhouettes in the reduced neural input.
    mask=cv2.dilate(np.uint8(m),np.ones((3,3),'uint8'))
    return (proxy(raw),proxy(plate),mask),needed

def restore_proxy(folder,i,proxy,size):
    if proxy.shape!=(540,960,3):raise ValueError('Expected a 960 × 540 repair plate.')
    image=cv2.resize(proxy,size,interpolation=cv2.INTER_CUBIC)
    with np.load(folder/f'found-{i}.npz') as match:
        image.reshape(-1,3)[match['idx']]=match['rgb']
    return image

def tiles():
    # Each network input is 960 x 544. Keep context outside the blended region.
    for top in range(0,2160,432):
        for left in range(0,3840,768):
            x=min(max(0,left-96),3840-960)
            y=min(max(0,top-56),2160-544)
            yield (x,y,x+960,y+544),left,top

def ramp(pos,start,size,margin,limit):
    w=np.ones(len(pos),np.float32)
    if start:w=np.minimum(w,(pos-start+margin+.5)/(2*margin))
    if start+size<limit:w=np.minimum(w,(start+size+margin-pos-.5)/(2*margin))
    return w.astype(np.float32)

def prepare(folder,i,raw,alpha,holes):
    plate=raw.copy()
    mask=np.uint8(alpha>14)
    with np.load(folder/f'found-{i}.npz') as match:
        idx=match['idx']
        plate.reshape(-1,3)[idx]=match['rgb']
        mask.ravel()[idx]=0
    # The final repair blend has a four-pixel radius and starts at alpha 0.10.
    y,x=np.nonzero((cv2.dilate(holes,np.ones((9,9),np.uint8))>0)&(alpha>=25)&(mask>0))
    guarded=cv2.dilate(mask,np.ones((3,3),np.uint8))
    guarded.ravel()[idx]=0
    return (raw,plate,guarded),(y,x,np.zeros((len(y),3),np.float32),np.zeros(len(y),np.float32))

def fill_window(a,b,frames,points,predict,progress=None):
    def fetch(i):return frames[i-a]
    for index,(rect,left,top) in enumerate(tiles()):
        select=[np.flatnonzero((x>=left-24)&(x<left+768+24)&(y>=top-16)&(y<top+432+16))
                for y,x,_,_ in points]
        if not any(len(idx) for idx in select):continue
        part=predict(a,b,rect,fetch)
        for j,idx in enumerate(select):
            if not len(idx):continue
            y,x,sums,weights=points[j]
            u,v=x[idx],y[idx]
            w=ramp(u,left,768,24,3840)*ramp(v,top,432,16,2160)
            sums[idx]+=part[j,v-rect[1],u-rect[0]]*w[:,None]
            weights[idx]+=w
        del part
        if progress:progress(index+1)
    for (_,plate,_),(y,x,sums,weights) in zip(frames,points):
        if not np.all(weights>0):raise RuntimeError('Incomplete 4K tile coverage')
        plate[y,x]=np.rint(sums/weights[:,None]).clip(0,255).astype(np.uint8)

def render(folder,windows,rgb,alpha,holes,predict):
    if rgb.shape[1:]!=(2160,3840,3):raise ValueError('Expected UHD input')
    out=np.lib.format.open_memmap(folder/'exact.npy','w+','uint8',shape=rgb.shape)
    # Price the actual overlapping inference windows, including shot boundaries.
    # The latest tile report stays useful even when a window takes minutes.
    windows=list(windows)
    tile_count=sum(1 for _ in tiles())
    units=sum(b-a for a,b in windows)*tile_count
    completed=last=0
    for a,b in windows:
        frames,points=zip(*(prepare(folder,i,rgb[i],alpha[i],holes[i]) for i in range(a,b)))
        def progress(k):
            print('PAINT_WORK',completed+k*(b-a),units,flush=True)
        fill_window(a,b,frames,points,predict,progress)
        for i,(_,plate,_) in enumerate(frames,a):
            if i<last:
                w=(i-a+1)/(last-a+1)
                plate=cv2.addWeighted(out[i],1-w,plate,w,0)
            out[i]=plate
        del frames,points
        last=b
        completed+=tile_count*(b-a)
        print('PAINT_WORK',completed,units,flush=True)
    out.flush()
