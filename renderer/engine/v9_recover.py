from v9_align import *
from concurrent.futures import ThreadPoolExecutor
import csv
cv2.setNumThreads(1)
rgb=read('rgb')
hdr=read('hdr') if CFG.get('preserve_hdr') else None
alpha=read('alpha')
holes=read('holes')
motion=np.load(V/'motion.npz')
tr,err=motion['tr'],motion['err']
pose=np.tile(np.eye(3),(length,1,1))
limits=[None]*length
for a,b in cuts:
    limits[a:b]=[(a,b)]*(b-a)
    for i in range(a+1,b):pose[i]=tr[i]@pose[i-1]
def cache(k,dims):
    return np.lib.format.open_memmap(V/(k+'.npy'),'w+','uint8',shape=(length,*dims))
kernel=np.ones((4*PIXEL_SCALE+1,)*2,'uint8')
avoid=cache('avoid',(HEIGHT,WIDTH))
def block(i):avoid[i]=cv2.dilate(alpha[i],kernel)
def task(i):
    a,b=limits[i]
    h=holes[i]
    mask=(cv2.dilate(h,kernel)>0)&(alpha[i]>18)
    y,x=np.where(mask)
    n=len(y)
    core=h[y,x]==2
    y,x=y.astype('int32'),x.astype('int32')
    # Remap only the relevant points. Accept the first pair of independent
    # source frames agreeing in color, using the nearer sample as an anchor.
    pts=np.float32(np.column_stack((x,y))).reshape(-1,1,2)
    inv=np.linalg.inv(pose[i])
    picked=np.zeros(len(y),bool)
    seen=picked.copy()
    prev=np.zeros((len(y),3),'int16')
    colors=np.zeros((len(y),3),'uint8')
    if hdr is not None:
        prev_hdr=np.zeros((len(y),3),'uint16')
        wide=np.zeros_like(prev_hdr)
    for step in (1,2,3,5,7,10,14,19,25,32,40,50,62,76):
        for j in (i-step,i+step):
            if step>CFG['search_frames'] or j<a or j>=b:continue
            lo,hi=sorted((i,j))
            if np.sum(err[lo+1:hi+1]**2)>CFG['motion_error']:continue
            ix=np.flatnonzero(~picked)
            if not len(ix):break
            xy=cv2.transform(pts[ix],(pose[j]@inv)[:2]).reshape(-1,2)
            u,v=np.rint(xy).astype('int32').T
            margin=2*PIXEL_SCALE
            ok=(u>=margin)&(u<WIDTH-margin)&(v>=margin)&(v<HEIGHT-margin)
            ok[ok]&=avoid[j,v[ok],u[ok]]<15
            if not ok.any():continue
            k=ix[ok]
            uv=xy[ok]
            coords=np.resize(uv,((len(k)+255)//256,256,2))
            sample=cv2.remap(rgb[j],coords,None,cv2.INTER_LINEAR).reshape(-1,3)[:len(k)].astype('int16')
            good=seen[k]&(np.abs(prev[k]-sample).sum(axis=1)<=CFG['color_tolerance'])
            use=k[good]
            picked[use]=True
            colors[use]=(2*prev[use]+sample[good]+1)//3
            if hdr is not None:
                # Reuse the exact coordinates and agreement mask, sampling the
                # original high-precision picture instead of the analysis RGB.
                raw=cv2.remap(hdr[j],coords,None,cv2.INTER_LINEAR).reshape(-1,3)[:len(k)]
                wide[use]=(2*prev_hdr[use].astype('uint32')+raw[good]+1)//3
                prev_hdr[k]=raw
            prev[k]=sample
            seen[k]=True
    keep=picked[:n]
    idx=(y[:n]*WIDTH+x[:n])[keep]
    if hdr is None:
        np.savez(V/f'found-{i}.npz',idx=idx,rgb=colors[:n][keep])
    else:
        matched=wide[:n][keep]
        np.savez(V/f'found-{i}.npz',idx=idx,hdr=matched,rgb=np.rint(matched/257.).astype('uint8'))
    return [i,int(core.sum()),int((core&keep).sum())]
if __name__=='__main__':
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(block,range(length)))
        print('masks ready',time.ctime())
        with open(V/'coverage.csv','w',newline='') as f:
            writer=csv.writer(f)
            writer.writerow(['index','core','found'])
            for row in pool.map(task,range(length)):
                writer.writerow(row)
                if row[0]%60==0:print(time.ctime(),row);f.flush()
    print('done',time.ctime())
