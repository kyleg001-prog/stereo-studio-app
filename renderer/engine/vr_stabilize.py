"""Motion compensation for the shared 640 x 384 VR180 border, reset per shot."""
import cv2
import numpy as np
import torch
from torch.nn import functional as F


def transforms(raw,cuts):
    """Fit camera motion on captured features with a forward/backward optical flow check."""
    n=len(raw)
    mask=np.full((288,512),255,np.uint8)
    mask[56:-56,96:-96]=0
    mask[:6]=mask[-6:]=0
    mask[:,:6]=mask[:,-6:]=0
    steps=np.repeat(np.eye(3)[None],n,0)
    confidence=np.ones(n)
    for lo,hi in cuts:
        for i in range(lo,hi):
            b=cv2.cvtColor(raw[i],cv2.COLOR_RGB2GRAY)
            if i>lo:
                p=cv2.goodFeaturesToTrack(a,450,.004,6,mask=mask,blockSize=5)
                if p is None or len(p)<10:
                    confidence[i]=0
                    a=b
                    continue
                kw=dict(winSize=(21,21),maxLevel=3,criteria=(3,20,.01))
                q,v,err=cv2.calcOpticalFlowPyrLK(a,b,p,None,**kw)
                r,w,_=cv2.calcOpticalFlowPyrLK(b,a,q,None,**kw)
                good=(v[:,0]>0)&(w[:,0]>0)&(np.linalg.norm(r-p,axis=2)[:,0]<.7)&(err[:,0]<14)
                x=p[good,0]+[64.,48.]
                y=q[good,0]+[64.,48.]
                if len(x)>=10:
                    M,ok=cv2.estimateAffinePartial2D(x,y,method=cv2.RANSAC,ransacReprojThreshold=.75,refineIters=10)
                    if M is not None and ok.sum()>=8 and .96<np.linalg.det(M[:,:2])<1.04:
                        steps[i,:2]=M
                        confidence[i]=min(1,ok.mean()/.65,ok.sum()/50)
                    else:confidence[i]=0
                else:confidence[i]=0
            a=b
    poses=np.repeat(np.eye(3)[None],n,axis=0)
    for a,b in cuts:
        for i in range(a+1,b):
            if confidence[i]<.2:continue
            poses[i]=steps[i]@poses[i-1]
    return poses,confidence


@torch.inference_mode()
def stabilize(source,cuts,device):
    """Filter the border in place. Neighbor samples always come from unfiltered frames."""
    n=len(source)
    poses,conf=transforms(source[:,48:-48,64:-64],cuts)
    def gpu(x):return torch.as_tensor(x,device=device,dtype=torch.float32)
    y,x=np.mgrid[:384,:640]
    d=np.maximum((abs(x-319.5)-256)/64,(abs(y-191.5)-144)/48)
    ring=(d>0)
    iy,ix=[torch.as_tensor(t,device=device) for t in np.where(ring)]
    radius=gpu(d[ring])
    pos=gpu(np.stack([x[ring],y[ring],np.ones(ring.sum())]))
    # Motion around the picture edge is estimated only from genuine pixels.
    bx=(ix-64).clamp(7,504)
    by=(iy-48).clamp(7,280)
    offsets=gpu([.5,.5])
    scale=gpu([320.,192.])
    for lo,hi in cuts:
        # Each shot has its own temporal support. No history crosses a cut.
        # Bound GPU memory even on long shots. Copy the next window before
        # committing its predecessor, retaining 24 original frames on either side.
        pending=None
        for first in range(lo,hi,64):
            last=min(first+64,hi)
            start=max(lo,first-24)
            rgb=torch.as_tensor(source[start:min(hi,last+24)].copy(),device=device)
            if pending is not None:source[first-len(pending):first]=pending
            pending=np.empty_like(source[first:last],subok=False)
            for i in range(first,last):
                left,right=max(lo,i-24),min(hi,i+25)
                # Do not cross an unreliable camera fit, even inside a shot.
                while left<i and (conf[left+1:i+1]<.2).any():left+=1
                while right>i+1 and (conf[i+1:right]<.2).any():right-=1
                current=rgb[i-start]
                local=rgb[left-start:right-start].permute(0,3,1,2).float()
                idx=i-left
                delta=gpu(np.arange(left,right)-i).abs()
                T=poses[left:right]@np.linalg.inv(poses[i])
                grid=(gpu(T[:,:2])@pos).transpose(1,2)
                u,v=grid.unbind(-1)
                valid=(u>=0)&(v>=0)&(u<639)&(v<383)
                captured=(u>65)&(u<574)&(v>49)&(v<334)
                # Compute changes right inside the real frame at the nearest border.
                # Fast moving or newly occluded objects get shorter temporal support.
                real=current[48:336,64:576].float().permute(2,0,1)[None]
                changes=[]
                for j in (i-1,i+1):
                    if left<=j<right:
                        matrix=T[j-left,:2].copy()
                        matrix[:,2]+=matrix[:,:2]@[319.5,191.5]
                        matrix[:,:2]*=np.array([256.,144.])
                        matrix[:,2]-=[319.5,191.5]
                        matrix/=np.array([[320.],[192.]])
                        g=F.affine_grid(gpu(matrix)[None],real.shape,align_corners=False)
                        warped=F.grid_sample(local[j-left:j-left+1],g,align_corners=False)
                        residual=(warped-real).abs().mean(1,keepdim=True)
                        changes.append(F.avg_pool2d(residual,15,1,7)[0,0,by,bx])
                movement=(torch.stack(changes).mean(0) if changes else 0*radius)
                motion=((movement-3)/14).clamp(0,1)
                sigma=11.-8.8*motion
                shifts=((grid-grid[idx]).square().sum(-1)).sqrt()
                # Give nearby frames with newly revealed source pixels priority.
                weight=torch.exp(-.5*(delta[:,None]/sigma).square()-.5*(shifts/38).square())*valid
                weight*=1+captured.float()*2.0
                samples=F.grid_sample(local,((grid+offsets)/scale-1)[:,None],
                                      mode='bilinear',padding_mode='border',align_corners=False)[:,:,0]
                # Robust second pass suppresses brief hallucinations. Use a softer
                # preference for the current plate near moving parts of the seam.
                def average(w):return (samples*w[:,None]).sum(0)/w.sum(0).clamp(min=1.e-5)
                mean=average(weight)
                center=samples[idx]
                guide=mean.lerp(center,.75*motion[None])
                error=(samples-guide).abs().mean(1)
                weight/=1+(error/(35-12*motion)).square()
                weight[idx]=torch.maximum(weight[idx],1+motion*1.5)
                filtered=average(weight)
                mix=(.96-.37*motion)*(.72+.28*(radius/.14).clamp(0,1))
                out=current.clone()
                out[iy,ix]=center.lerp(filtered,mix).round().clip(0,255).byte().T
                pending[i-first]=out.cpu().numpy()
            print('VR180',9*n+last,10*n,flush=True)
        if pending is not None:source[hi-len(pending):hi]=pending
