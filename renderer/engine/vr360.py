"""Stereo projection for monoscopic equirectangular sources.

Estimate each perspective view in overlapping temporal windows. Stitch in
log radial distance, then shift longitude independently for the two eyes.
"""
import subprocess
import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d
from context_v9 import BASE, A, B, N, FPS, info, temp, edges, root, OUTPUT, CFG, media
from PIL import Image, ImageDraw

S=392
tan=1.36
cv2.setNumThreads(3)

def shots():
    bounds=[v for v in edges if A<=v<=B]
    return zip(bounds,bounds[1:])

def pictures(start,stop):
    for frame in media.decode(info,start,stop):
        yield media.rgb(frame,3840,1920,info['transfer'],cfg=CFG,hdr=info.get('hdr',{}))

def axes(k):
    yaw=k*np.pi/2 if k<4 else 0
    pitch=[0,0,0,0,np.pi/2,-np.pi/2][k]
    right=np.array([np.cos(yaw),0,-np.sin(yaw)])
    front=np.array([np.sin(yaw)*np.cos(pitch),np.sin(pitch),np.cos(yaw)*np.cos(pitch)])
    return np.float32([right,np.cross(right,front),front])
def view(k):
    u=((np.arange(S,dtype='f')+.5)*2/S-1)*tan
    x,y,z=(np.stack([*np.meshgrid(u,u),np.ones((S,S),'f')],-1)@axes(k)).transpose(2,0,1)
    return cv2.convertMaps((np.arctan2(x,z)/np.pi+1)*1920-.5,(1-2*np.arctan2(y,np.hypot(x,z))/np.pi)*960-.5,cv2.CV_16SC2)

W,H=1152,576
lon=(((np.arange(W,dtype='f')+.5)/W-.5)*2*np.pi)[None,:]
lat=(.5-(np.arange(H,dtype='f')+.5)/H)[:,None]*np.pi
rays=np.stack(np.broadcast_arrays(np.cos(lat)*np.sin(lon),np.sin(lat),np.cos(lat)*np.cos(lon)),axis=-1)
def remapper(i):
    u,v,z=(rays@axes(i).T).transpose(2,0,1)
    d=np.maximum(z,.1)
    x,y=u/(tan*d),v/(tan*d)
    wt=np.clip((1-np.maximum(abs(x),abs(y)))*3.4,0,1)**2*(z>.1)
    grid=cv2.convertMaps(((x+1)*S-1)*.5,((y+1)*S-1)*.5,cv2.CV_16SC2)
    return grid,wt,np.log(d)

def stitcher():
    maps=[remapper(k) for k in range(6)]
    weights=np.stack([m[1] for m in maps])
    assert weights.sum(axis=0).min()>0
    weights/=weights.sum(axis=0)
    pairs=[]
    rows=[]
    for i in range(6):
        for j in range(i):
            mask=np.flatnonzero(((weights[i]>.12)&(weights[j]>.12)).ravel())[::9]
            if len(mask)<20:continue
            pairs.append((i,j,mask))
            rows.append(np.eye(6)[i]-np.eye(6)[j])
    solve=np.linalg.pinv(np.stack(rows)).astype('f')
    def stitch(ds):
        # Convert axial depth into radial distance before comparing each overlap.
        faces=[cv2.remap(d,*g,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)-corr for d,(g,w,corr) in zip(ds,maps)]
        rhs=[np.median(faces[j].ravel()[ix]-faces[i].ravel()[ix]) for i,j,ix in pairs]
        offsets=solve@rhs
        return sum(w*(x+s) for w,x,s in zip(weights,faces,offsets))
    return stitch

def depth():
    import torch
    from depth_anything_3.api import DepthAnything3
    torch.set_num_threads(3)
    if not torch.cuda.is_available():raise RuntimeError('SBS 360 requires a CUDA GPU.')
    net=DepthAnything3.from_pretrained(str(BASE/'models/da3')).cuda().eval().model
    mean=torch.tensor([.485,.456,.406],device='cuda')[:,None,None]
    std=torch.tensor([.229,.224,.225],device='cuda')[:,None,None]
    @torch.inference_mode()
    def infer(imgs):
        x=torch.from_numpy(np.stack(imgs)).cuda().permute(0,3,1,2).float()/255
        x=(x-mean)/std
        with torch.autocast(device_type='cuda',dtype=torch.bfloat16):
            feats,_=net.backbone(x[None],cam_token=None,export_feat_layers=[],ref_view_strategy='saddle_balanced')
        d=net.head(feats,S,S,patch_start_idx=0).depth[0].float().cpu().numpy().reshape(-1,S,S)
        assert np.isfinite(d).all() and d.min()>0
        return np.log(d)

    views=[view(i) for i in range(6)]
    stitch=stitcher()
    dep=np.lib.format.open_memmap(temp/'radial.npy','w+',dtype='f',shape=(N,H,W))
    # Keep just the current window and its four-frame overlap in memory.
    pictures_in=iter(pictures(A,B))
    bounds=np.empty(N,dtype=np.float32)
    for start,stop in shots():
        banks=[[] for _ in views]
        previous=None
        for a in range(start,stop,8):
            b=min(a+12,stop)
            for _ in range(a+len(banks[0]),b):
                img=next(pictures_in)
                for bank,m in zip(banks,views):
                    bank.append(cv2.remap(img,*m,cv2.INTER_LINEAR,borderMode=cv2.BORDER_WRAP))
            maps=[]
            for k,bank in enumerate(banks):
                d=infer(bank)
                if previous is not None:
                    overlap=previous[k]
                    d+=np.median(overlap[:,::4,::4]-d[:4,::4,::4])
                    w=np.arange(1,5,dtype='f')[:,None,None]/5
                    d[:4]=d[:4]*w+overlap*(1-w)
                maps.append(d)
                del bank[:8]
            end=b if b==stop else a+8
            for j in range(a,end):
                dep[j-A]=stitch([face[j-a] for face in maps])
            print('PROGRESS',end-A,flush=True)
            if b==stop:break
            previous=[d[-4:].copy() for d in maps]
        sl=slice(start-A,stop-A)
        q=np.median(dep[sl,90:-90:6,::6],axis=(1,2))
        bounds[sl]=gaussian_filter1d(q,6)
    dep.flush()
    np.save(temp/'radial-range.npy',bounds)

def smooth_guide(rgb,d):
    g=cv2.resize(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY),(1152,576),interpolation=cv2.INTER_AREA).astype('f')/255
    p=np.pad(d,((0,0),(12,12)),mode='wrap')
    g=np.pad(g,((0,0),(12,12)),mode='wrap')
    def mean(x):return cv2.blur(x,(9,9))
    mg=mean(g)
    mp=mean(p)
    a=(mean(p*g)-mg*mp)/(mean(g*g)-mg*mg+.002)
    return (mean(a)*g+mean(mp-a*mg))[:,12:-12].clip(0,1)

def encode():
    import torch
    import torch.nn.functional as F
    torch.set_num_threads(3)
    W,H=3840,1920
    pad=20
    x=torch.arange(-pad,W+pad,dtype=torch.float32,device='cuda')[None,:]
    y=torch.arange(H,dtype=torch.float32,device='cuda')[:,None]
    u=torch.arange(.5,W,2,device='cuda')[None,:].expand(H,-1).contiguous()
    # Reduce baseline as eye direction approaches the poles.
    lat=((y+.5)/H-.5)*np.pi
    strength=(torch.cos(lat)/.86).clamp(0,1)**2
    dep=np.load(temp/'radial.npy',mmap_mode='r')
    mid=np.load(temp/'radial-range.npy')
    fades=np.ones(N,dtype='f')
    for center in info.get('dissolves',[]):
        if A-45<=center<B+45:
            fades=np.minimum(fades,1-.66*np.exp(-((np.arange(A,B)-center)/14)**2))
    def get(n):
        return np.exp((mid[n]-dep[n]).astype('f'))
    def stereo(rgb,n,first,last):
        center=get(n)
        val=center.copy()
        den=np.ones_like(center)
        for t in range(max(first,n-4),min(last,n+5)):
            if t==n:continue
            other=get(t)
            wt=np.exp(-((other-center)/(.21+.16*center))**2-((t-n)/3)**2)
            val+=other*wt
            den+=wt
        d=smooth_guide(rgb,((val/den-.27)/2.88).clip(0,1))
        depth=torch.from_numpy(np.ascontiguousarray(d)).cuda()[None,None]
        depth=F.interpolate(F.pad(depth,(6,6,0,0),'circular'),(H,W+2*pad),mode='bilinear',align_corners=False)[0,0]
        dx=depth*strength*(1.35*W/720)
        # Reduce disparity while different scenes are blended.
        dx*=float(fades[n])
        img=torch.from_numpy(rgb).cuda().permute(2,0,1)[None].float()
        img=F.pad(img,(pad,pad,0,0),'circular')
        eyes=[]
        for sign in (1,-1):
            # Resolve folds towards the nearer surface. Longitudinal sampling
            # wraps across the padded seam, never sampling the opposite eye.
            pos=x+sign*dx
            if sign==1:pos=pos.cummax(1).values
            else:pos=pos.flip(1).cummin(1).values.flip(1)
            ix=torch.searchsorted(pos,u).clamp_(1,pos.shape[1]-1)
            left=pos.gather(1,ix-1)
            r=((u-left)/(pos.gather(1,ix)-left).clamp_min(.00001)).clamp_(0,1)
            sx=ix.float()-1+r
            grid=torch.stack([2*(sx+.5)/(W+2*pad)-1,(2*(y+.5)/H-1).expand_as(sx)],-1)
            eyes.append(F.grid_sample(img,grid[None],mode='bilinear',padding_mode='border',align_corners=False)[0])
        return torch.cat(eyes,2).round().clamp_(0,255).byte().permute(1,2,0).contiguous().cpu().numpy()

    dest=temp/'encoded.mkv'
    args=media.FF+OUTPUT.encode_args(CFG,FPS)+[str(dest)]
    feed=iter(pictures(A,B))
    with subprocess.Popen(args,stdin=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW) as p:
        for start,stop in shots():
            first,last=start-A,stop-A
            for n in range(first,last):
                rgb=next(feed)
                pair=stereo(rgb,n,first,last)
                p.stdin.write(pair.tobytes())
                if n==N//2:
                    near=np.uint8(255*np.clip((get(n)-.27)/2.88,0,1))
                    preview(rgb,near,pair)
                if (n+1)%12==0:print('PROGRESS',n+1,flush=True)
    if p.returncode:raise RuntimeError('SBS 360 encoding failed.')
    media.verify(dest,info,N)

def preview(rgb,near,pair):
    source=Image.fromarray(rgb)
    distance=Image.fromarray(near).convert('RGB').resize(source.size)
    ref=Image.new('RGB',(3840,3840))
    ref.paste(source)
    ref.paste(distance,(0,1920))
    ref.save(root/'reference.tmp',format='PNG',compress_level=1)
    (root/'reference.tmp').replace(root/'reference.png')
    sheet=Image.new('RGB',(960,550),'#162431')
    draw=ImageDraw.Draw(sheet)
    eyes=[Image.fromarray(x) for x in np.hsplit(pair,2)]
    for i,(name,image) in enumerate(zip(('360 source','Radial depth  /  lighter is closer','Left eye','Right eye'),[source,distance,*eyes])):
        x,y=i%2*480,i//2*275
        draw.text((x+10,y+8),name,fill='#aff4dc',font_size=16)
        sheet.paste(image.resize((480,240)),(x,y+30))
    sheet.save(root/'stages.png')
