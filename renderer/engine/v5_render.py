from context_v9 import *
import torch
import torch.nn.functional as F
from scipy.ndimage import gaussian_filter1d,median_filter
NEAR,FAR=CFG['near_px'],CFG['far_px']
SCALE=PIXEL_SCALE*(WIDTH-2*CROP_X)/WIDTH
def track_depth(depth,video):
    h,w=depth.shape[1:]
    xy=np.indices((h,w),dtype=np.float32)[::-1].transpose(1,2,0).copy()
    grays=[cv2.cvtColor(im,cv2.COLOR_RGB2GRAY) for im in video]
    flow=cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_FAST)
    def along(order):
        prev=None
        for i in order:
            current=depth[i]
            if prev is not None:
                field=flow.calc(grays[i],grays[last],None)
                prevZ=cv2.remap(prev,xy+2*cv2.resize(field,(w,h)),None,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
                reproj=cv2.remap(grays[last],xy[::2,::2]*.5+field,None,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
                err=cv2.GaussianBlur(cv2.absdiff(reproj,grays[i]),(5,5),1)
                weight=CFG['temporal_weight']*np.exp(-((prevZ-current)/.16)**2-(cv2.resize(err,(w,h)).astype(np.float32)/19)**2)
                current=current+weight*(prevZ-current)
            prev=current
            last=i
            yield i,current
    backward=np.empty_like(depth)
    for i,cur in along(range(len(depth)-1,-1,-1)):backward[i]=cur
    for i,cur in along(range(len(depth))):
        yield cv2.bilateralFilter(.5*(cur+backward[i]),5,.04,1.8)

@torch.inference_mode()
def pair(rgb,z,near_px=11.5,far_px=9.5,edge_layer=None,*,device='cuda',capture=None,wide=None,project=None):
    h,w=rgb.shape[:2]
    if (h,w)!=(HEIGHT,WIDTH):raise ValueError('Projection input does not match working resolution.')
    img=torch.as_tensor(rgb,device=device).permute(2,0,1)[None].float()
    x=torch.arange(w,device=device,dtype=torch.float32).expand(h,w).contiguous()
    y=torch.arange(h,device=device,dtype=torch.float32)[:,None].expand(h,w)
    box=lambda t:F.avg_pool2d(t,9,1,4,count_include_pad=False)
    rel=F.interpolate(torch.as_tensor(z,device=device)[None,None],(h,w),mode='bilinear',align_corners=False)
    # Edge refinement uses luminance, with limited influence on the depth map.
    lum=(img[:,0:1]*.30+img[:,1:2]*.59+img[:,2:3]*.11)/255.
    mean=box(lum)
    mr=box(rel)
    coef=(box(lum*rel)-mean*mr)/(box(lum*lum)-mean.square()+.003)
    refined=box(coef)*lum+box(mr-coef*mean)
    rel=(rel+CFG['edge_refinement']*(refined-rel).clamp(-.11,.11)).clamp(0,1)[0,0]
    off=rel*((near_px+far_px)*.5)-far_px*.5
    # Use the same guidance image for both paths. Only change the pixels
    # projected into the eyes, retaining fractional precision through packing.
    if wide is not None:img=wide*255
    views=[]
    for reverse in (False,True):
        d=off.flip(1) if reverse else off
        # Restore visibility order for each scanline. Limit expansion into
        # uncovered background, then invert continuously between pixel centers.
        ramp=1.15*x
        d=ramp+torch.cummax((d-ramp).flip(1),dim=1).values.flip(1)
        fwd=x+d
        visible=torch.cummax(fwd,dim=1).values
        high=torch.searchsorted(visible,x).clamp_(1,w-1)
        lo=fwd.gather(1,high-1)
        hi=fwd.gather(1,high)
        sx=high.float()-1+((x-lo)/(hi-lo).clamp_min(1e-5)).clamp_(0,1)
        if reverse:sx=(w-1)-sx.flip(1)
        grid=torch.stack((sx*(2/(w-1))-1,y*(2/(h-1))-1),dim=2)
        view=F.grid_sample(img,grid[None],mode='bicubic',padding_mode='border',align_corners=True)
        if edge_layer is not None:view=edge_layer(view,reverse)
        views.append(view[:,:,CROP_Y:-CROP_Y,CROP_X:-CROP_X])
    if OUTPUT.vr180:
        if project is None:raise ValueError('SBS 180 requires projected stereo views.')
        eyes=project(torch.cat(views),capture)
    else:
        eyes=F.interpolate(torch.cat(views),OUTPUT.eye_size,mode='bicubic',align_corners=False,antialias=True)
        if capture is not None:capture(eyes)
    packed=OUTPUT.combine(eyes)
    if wide is not None:
        return packed.mul_(257).round_().clamp_(0,65535).permute(1,2,0).contiguous().cpu().numpy().astype('<u2')
    return packed.round().clamp_(0,255).byte().permute(1,2,0).contiguous().cpu().numpy()
def face_samples(boxes,s,l):
    samples=[]
    for k,bb in boxes.items():
        i=int(k)-l
        if not 0<=i<len(s):continue
        candidates=[]
        for x,y,w,h in bb:
            cx,cy=2*x+w,2*y+h
            roi=s[i,cy-h//2:cy+h//2,cx-w//2:cx+w//2]
            depth=float(np.median(roi))
            if depth<.33:continue
            # Prefer prominent, centered faces over small background detections.
            candidates.append((w*(1-.45*abs(cx-448)/448),depth,cx,cy,w))
        if candidates:samples.append((i,*max(candidates)[1:]))
    kept=[]
    for i,d,x,y,w in samples:
        if any(0<abs(i-j)<=20 and abs(u-x)+abs(v-y)<w*2 and .6<z/w<1.67
               for j,_,u,v,z in samples):
            kept.append((i,d))
    return kept

def normalize(raw,boxes,l,*,reuse=False):
    d=raw[:,::6,::6]
    near,far=np.percentile(d,[2.5,97.5],axis=(1,2))
    def slow(v):
        smoothed=.60*np.median(v)+.40*gaussian_filter1d(v,16,mode='reflect')
        return smoothed.astype('float32')[:,None,None]
    a,b=slow(near),slow(far)
    if reuse:
        s=np.subtract(b,raw,out=raw)
        s/=np.maximum(b-a,.00001)
    else:s=(b-raw)/np.maximum(b-a,.00001)
    samples=face_samples(boxes,s,l)
    idx=np.arange(len(s))
    # Aim the convergence plane just behind the main subject. Interpolate over
    # missed detections, returning gently to the default during long gaps.
    if samples:
        t,values=np.asarray(samples).T
        levels=np.interp(idx,t,median_filter(values,5,mode='nearest'))
        gap=np.min(abs(idx[:,None]-t),axis=1)
        trust=np.clip((72-gap)/48,0,1)
        anchor=.77+trust*(np.clip(levels,.52,1.14)-.77)
        anchor=gaussian_filter1d(anchor,CFG['convergence_smoothing'],mode='reflect')
    else:anchor=np.full(len(s),.77)
    pivot=anchor.astype('float32')[:,None,None]
    # Target +2.5 on faces, around -6 at mid-depth and -12 to -18 on
    # typical backdrops. Reserve +12 / -22 for the extremes.
    if reuse:
        for i in range(0,len(s),8):
            t=s[i:i+8]
            p=pivot[i:i+8]
            t[:]=np.where(t<p,(t-p)*((FAR+CFG['face_px'])/p),(t-p)*((NEAR-CFG['face_px'])/np.maximum(.21,1-p)))+CFG['face_px']
            np.clip(t,-FAR,NEAR,out=t)
            t+=FAR
            t/=NEAR+FAR
    else:
        behind=(s-pivot)*((FAR+CFG['face_px'])/pivot)
        front=(s-pivot)*((NEAR-CFG['face_px'])/np.maximum(.21,1-pivot))
        mapped=np.where(s<pivot,behind,front)+CFG['face_px']
        np.clip(mapped,-FAR,NEAR,out=mapped)
    face_offsets=[float(np.clip(CFG['face_px']+(v-anchor[i])*((FAR+CFG['face_px'])/anchor[i] if v<anchor[i] else
                    (NEAR-CFG['face_px'])/max(.21,1-anchor[i])),-FAR,NEAR)) for i,v in samples]
    return (s if reuse else (mapped+FAR)/(NEAR+FAR)),face_offsets
