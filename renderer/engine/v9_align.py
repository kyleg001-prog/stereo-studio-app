from context_v9 import *
V=temp
full_range=True
cuts=[(a-A,b-A) for a,b in zip(edges,edges[1:]) if A<=a<B]
length=B-A
def read(key):return np.load(V/(key+'.npy'),mmap_mode='r')

if __name__=='__main__':
    cv2.setNumThreads(3)
    gray,alpha=read('gray'),read('alpha')
    tr=np.tile(np.eye(3),(length,1,1))
    errors=np.zeros(length)
    stride=2*PIXEL_SCALE
    shift=(stride-1)/2
    S=np.array([[stride,0,shift],[0,stride,shift],[0,0,1.]])
    def clear(t):
        return np.uint8(cv2.dilate(alpha[t,::stride,::stride],np.ones((11,11),np.uint8))<18)*255
    for a,b in cuts:
        m=clear(a)
        for i in range(a+1,b):
            if i%120==0:print('PROGRESS',i,flush=True)
            p=cv2.goodFeaturesToTrack(gray[i-1],CFG['features'],.006,14,mask=m)
            if p is None or len(p)<12:
                errors[i]=99
                m=clear(i)
                continue
            q,ok,err=cv2.calcOpticalFlowPyrLK(gray[i-1],gray[i],p,None,winSize=(19,19),maxLevel=3)
            m=clear(i)
            x,y=np.round(q[:,0]).astype(int).T
            use=(ok[:,0]>0)&(err[:,0]<15)&(m[y.clip(0,539),x.clip(0,959)]>0)
            if use.sum()<12:errors[i]=99;continue
            affine,inlier=cv2.estimateAffinePartial2D(p[use],q[use],ransacReprojThreshold=CFG['ransac_px'])
            if affine is None or inlier.sum()<10:errors[i]=99;continue
            if not np.isfinite(affine).all() or not .6<np.linalg.det(affine[:,:2])<1.6:
                errors[i]=99
                continue
            d=np.linalg.norm(q[use]-cv2.transform(p[use],affine),axis=2)
            errors[i]=np.median(d)
            tr[i]=S @ np.vstack((affine,[0,0,1])) @ np.linalg.inv(S)
    np.savez(V/'motion.npz',tr=tr,err=errors)
    print('residual median percentiles',np.percentile(errors,[25,50,90,99,100]),'worst',np.argsort(errors)[-10:])
    h=read('holes')
    print('widths',np.percentile([np.count_nonzero(f==2) for f in h],[0,10,50,90,100]))
