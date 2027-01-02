"""Left-first 180 x 180 degree equirectangular exports with shared video outpainting."""
import math
import cv2
import numpy as np
import torch
import torch.nn.functional as F
if __package__:from .vr_stabilize import stabilize
else:from vr_stabilize import stabilize

# One low-resolution, temporally coherent extension for both eyes. The original
# stereo image stays at working precision right up to the captured boundary.
W,H=640,384
DX,DY=64,48
BYTES_PER_FRAME=W*H*3

def bounds(shape,crop,aspect):
    """Active picture within the already stereo-cropped working canvas."""
    h,w=shape
    cy,cx=crop
    rw,rh=min(w,max(1,round(h*aspect))),min(h,max(1,round(w/aspect)))
    l,t=(w-rw)//2,(h-rh)//2
    return (slice(max(0,t-cy),min(h-2*cy,t+rh-cy)),
            slice(max(0,l-cx),min(w-2*cx,l+rw-cx)))

def extend(pp,folder,cuts,aspect,crop):
    n,h,w=pp.analysis.shape[:3]
    cy,cx=crop
    region=bounds((h,w),crop,aspect)
    out=np.lib.format.open_memmap(folder/'surround.npy','w+','uint8',shape=(n,H,W,3))
    mask=np.ones((H,W),dtype='uint8')
    mask[DY:H-DY,DX:W-DX]=0
    def pad(frame):
        active=frame[cy:h-cy,cx:w-cx][region]
        small=cv2.resize(active,(W-2*DX,H-2*DY),interpolation=cv2.INTER_AREA)
        return cv2.copyMakeBorder(small,DY,DY,DX,DX,cv2.BORDER_CONSTANT)
    def fetch(i):
        raw=pad(pp.analysis[i])
        plate=raw if pp.rgb is pp.analysis else pad(pp.rgb[i])
        return raw,plate,mask
    for lo,hi in cuts:
        # Reset temporal context at every cut. Four overlapping frames smooth
        # window seams without carrying objects across a shot change.
        last=lo
        for a in range(lo,hi,8):
            b=min(a+12,hi)
            if b-a==1:
                out[a]=fetch(a)[1]
            else:
                block=pp.run(a,b,(0,0,W,H),source=fetch,surround=True)
                for j in range(a,b):
                    if j<last:
                        t=(j-a+1)/(last-a+1)
                        out[j]=cv2.addWeighted(out[j],1-t,block[j-a],t,0)
                    else:out[j]=block[j-a]
            last=b
            print('VR180',9*b,10*n,flush=True)
            if b==hi:break
    stabilize(out,cuts,next(pp.net.parameters()).device)
    out.flush()

def smooth(t):
    t=t.clamp(0,1)
    return t*t*(3-2*t)

class Projector:
    """Inverse rectilinear camera projection indexed by longitude and latitude."""
    def __init__(self,side,aspect,fov,shape,crop,device,edge=0):
        if not 65<=fov<=120:raise ValueError('SBS 180 field of view must be 65–120 degrees.')
        if edge not in (0,1,2):raise ValueError('Unknown SBS 180 edge treatment.')
        self.edge=edge
        self.region=bounds(shape,crop,aspect)
        self.side=side
        # Pixel centers never land on the singularities at +/- pi/2.
        a=((torch.arange(side,device=device,dtype=torch.float32)+.5)/side-.5)*math.pi
        tangent=math.tan(math.radians(fov*.5))
        x=(a.tan()/tangent).expand(side,-1)
        y=a.tan()[:,None]*aspect/(a.cos()[None,:]*tangent)
        self.camera=torch.stack([x,y],-1)[None].clamp_(-1,1)
        sx,sy=(W-2*DX)/W,(H-2*DY)/H
        if edge==0:
            # Feather entirely inside the captured picture.
            distance=torch.maximum(x.abs(),y.abs())
            self.fade=smooth((1-distance)/.065)[None,None]
        else:
            if edge==2:self.border=torch.stack([x*sx,y*sy],-1)[None].clamp_(-1,1)
            d=torch.maximum((x.abs()-1)*sx/(1-sx),(y.abs()-1)*sy/(1-sy))
            self.mix=smooth(d/(.18 if edge==2 else .36))[None,None]
            self.fade=(1-smooth((d-.32)/.68))[None,None]
        self.filter_width=round(side*fov/180*1.5)

    def __call__(self,views,plate=None,capture=None):
        eyes=views[...,self.region[0],self.region[1]]
        if self.edge==1:
            # A soft shared color wash from both eyes, before any subtitle burn-in.
            small=F.interpolate(eyes,(48,88),mode='bilinear',align_corners=False,antialias=True)
            wash=F.avg_pool2d(F.pad(small.mean(0,keepdim=True),(2,2,2,2),mode='replicate'),5,1)
        if capture is not None:capture(eyes)
        if eyes.shape[-1]>self.filter_width:
            h=round(eyes.shape[-2]*self.filter_width/eyes.shape[-1])
            eyes=F.interpolate(eyes,(max(h,1),self.filter_width),mode='bicubic',
                               align_corners=False,antialias=True)
        center=F.grid_sample(eyes,self.camera.expand(2,-1,-1,-1),mode='bicubic',
                             padding_mode='border',align_corners=False)
        if self.edge==0:return center.mul_(self.fade)
        if self.edge==1:
            extension=F.grid_sample(wash,self.camera,padding_mode='border',align_corners=False)
        else:
            if plate is None:raise ValueError('AI extension requires a stabilized surround plate.')
            pixels=torch.as_tensor(plate.copy(),device=eyes.device).permute(2,0,1)[None].float()
            extension=F.grid_sample(pixels,self.border,padding_mode='border',align_corners=False)
        return center.lerp_(extension,self.mix).mul_(self.fade)
