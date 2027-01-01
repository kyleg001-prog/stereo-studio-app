"""Background-assisted silhouette refinement. Only add motion-confirmed coverage."""
from concurrent.futures import ThreadPoolExecutor
from v9_prep import *

scale=PIXEL_SCALE
stride=scale*2
W,H=320*scale,200*scale
tile,pad=120*scale,82
size=tile+2*pad
archive=V/'hair.npz'

def ramp(x,lo,hi):
    u=np.clip((x-lo)/(hi-lo),0,1)
    return u*u*(3-2*u)

def tracks(rects):
    # Smooth only close matches from the same shot. Do not invent a track
    # across missing detections, cuts or a change in subject count.
    paths=[]
    for lo,hi in cuts:
        for i in range(lo,hi):
            row=[]
            for x,y in rects[i]:
                near=[(x,y)]
                for j in range(max(lo,i-2),min(hi,i+3)):
                    if i==j or not rects[j]:continue
                    u,v=min(rects[j],key=lambda p:(p[0]-x)**2+(p[1]-y)**2)
                    if abs(u-x)<90*scale and abs(v-y)<60*scale:near.append((u,v))
                u,v=np.median(near,axis=0).astype('int32')
                row.append((u+W//2,v+70*scale))
            paths.append(row)
    return paths

def bounds(i,centers):
    # Measure the connected upper silhouette. Limit the search for joined
    # subjects using the spacing of the detected head centers.
    frame=arr('alpha')[i,::stride,::stride]
    boxes=[]
    for x,y in centers:
        cx=x//stride
        top=y//stride
        widths=[]
        for line in frame[top+8:top+110:8]:
            if line[cx]<100:continue
            l=np.flatnonzero(line[:cx]<100)
            r=np.flatnonzero(line[cx:]<100)
            widths.append((cx+(int(r[0]) if len(r) else len(line)-cx)-(int(l[-1]) if len(l) else 0))*stride)
        span=min((abs(x-u) for u,v in centers if u!=x),default=420*scale)
        width=min(np.median(widths) if widths else 250*scale,1.15*span)
        half=int(np.clip(.85*width+42*scale,180*scale,430*scale))
        boxes.append((half,int(half*1.78)))
    return boxes

def heads(mask):
    # Find the tops of substantial opaque silhouettes, including joined subjects.
    m=(mask[::stride,::stride]>155).astype('uint8')
    m=cv2.morphologyEx(m,cv2.MORPH_OPEN,np.ones((9,9),'uint8'))
    y=np.where(m.any(0),m.argmax(0),m.shape[0]).astype('float32')
    y=cv2.medianBlur(y[None],5)[0]
    local=cv2.erode(y[None],np.ones((1,111),'uint8'))[0]
    points=np.flatnonzero((y<=local+1)&(y<250))
    rects=[]
    for i in sorted(points,key=lambda i:y[i]):
        if any(abs(i*stride-x-W//2)<205*scale for x,t in rects):continue
        top=int(y[i])
        if np.count_nonzero(m[top:top+54,max(0,i-25):i+25])<1050:continue
        left=right=i
        while left>0 and y[left-1]<top+17 and i-left<70:left-=1
        while right+1<len(y) and y[right+1]<top+17 and right-i<70:right+=1
        mid=int((left+right)*scale)
        if any(abs(mid-x-W//2)<195*scale for x,t in rects):continue
        rects.append((min(WIDTH-W,max(0,mid-W//2)),max(0,top*stride-70*scale)))
        if len(rects)>=6:break
    return rects

def vote(ref,others):
    a=ref['alpha']
    votes=[]
    for z in others:
        m=headwarp(ref,z)
        if m is None or not (.8<np.linalg.det(m[:,:2])<1.25):continue
        p=cv2.dilate(z['signal'],cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(5,5)))
        votes.append(cv2.warpAffine(p,m,(W,H),flags=cv2.WARP_INVERSE_MAP|cv2.INTER_LINEAR))
    if len(votes)<2:return np.zeros_like(a)
    strength=ref['signal']*ramp(np.sort(votes,axis=0)[-2],.035,.115)
    dist=cv2.distanceTransform((a<.18).astype('uint8'),cv2.DIST_L2,5)
    strength*=1-ramp(dist,14*scale,24*scale)
    strength*=1-ramp(a,.13,.45)
    tight=np.minimum(np.minimum(strength,.65),ref['strict'])
    joint=cv2.dilate(((tight>.045)|(a>.09)).astype('uint8'),np.ones((3,3),'uint8'))
    n,labels,_,_=cv2.connectedComponentsWithStats(joint)
    anchor=np.bincount(labels[a>.38],minlength=n)>10
    anchor[0]=False
    # Taper the boundary of the moving crop so it cannot cut off a strand.
    u=np.minimum(np.arange(W),np.arange(W)[::-1]).astype('f')
    v=np.minimum(np.arange(H),np.arange(H)[::-1]).astype('f')
    fade=ramp(u,10*scale,34*scale)[None,:]*ramp(v,10*scale,34*scale)[:,None]
    return tight*anchor[labels]*fade

def headwarp(target,other):
    def gray(d):return cv2.cvtColor(d['img'],cv2.COLOR_RGB2GRAY)
    y0,y1=gray(target),gray(other)
    core=cv2.erode((target['alpha']>.8).astype('uint8'),np.ones((9,9),'uint8'))
    pts=cv2.goodFeaturesToTrack(y0,240,.002,6,mask=core)
    if pts is None or len(pts)<5:return None
    q,s,e=cv2.calcOpticalFlowPyrLK(y0,y1,pts,None)
    r,v,_=cv2.calcOpticalFlowPyrLK(y1,y0,q,None)
    good=((s[:,0]>0)&(v[:,0]>0)&(e[:,0]<15)&(np.linalg.norm((r-pts)[:,0],axis=1)<1))
    if good.sum()<5:return None
    m,inliers=cv2.estimateAffinePartial2D(pts[good],q[good],ransacReprojThreshold=2.0)
    if m is None or inliers.sum()<5:return None
    return m
def region(i,centers,old,ramp):
    if len(centers)==0:return None,[]
    boxes=[]
    for (cx,top),(w,h) in zip(centers,bounds(i,centers)):
        boxes.append((max(0,int(cx-w)),max(14*scale,int(top)-75*scale),min(WIDTH,int(cx+w)),min(HEIGHT,int(top+h))))
    left=min(b[0] for b in boxes)//tile*tile
    right=max(b[2] for b in boxes)
    bottom=max(b[3] for b in boxes)
    gate=np.zeros((HEIGHT,WIDTH),'f')
    for x0,y0,x1,y1 in boxes:
        x=np.arange(x0,x1,dtype='f')
        y=np.arange(y0,y1,dtype='f')
        fade=ramp(np.minimum(x-x0,x1-x),0,30*scale)[None,:]*ramp(np.minimum(y-y0,y1-y),0,30*scale)[:,None]
        np.maximum(gate[y0:y1,x0:x1],fade,out=gate[y0:y1,x0:x1])
    # Continue outside the crown. Keep its original center.
    for x,y in old:
        u=np.arange(W,dtype='f')
        v=np.arange(H,dtype='f')
        gate[y:y+H,x:x+W]*=1-ramp(np.minimum(u,W-1-u),10*scale,34*scale)[None,:]*ramp(np.minimum(v,H-1-v),10*scale,34*scale)[:,None]
    return gate,[(x,y) for y in range(0,bottom,tile) for x in range(left,right,tile)]



def consensus(colors,clear,dt):
    """Run only the integer consensus on CUDA. Keep spatial filtering in OpenCV."""
    n=colors.shape[1]
    result=np.empty((n,4),'f')
    delta=torch.as_tensor(dt,dtype=torch.int32,device='cuda')[:,None]
    for start in range(0,n,65536):
        block=slice(start,start+65536)
        c=torch.as_tensor(np.ascontiguousarray(colors[:,block]),device='cuda')
        valid=torch.as_tensor(np.ascontiguousarray(clear[:,block]),device='cuda')
        count=valid.sum(0)
        ordered=torch.where(valid[...,None],c,255).sort(dim=0).values
        median=ordered.gather(0,(count//2)[None,:,None].expand(1,-1,3))[0]
        agree=((c.short()-median).abs().sum(2)<=32)&valid
        span=torch.where(agree,delta,-9999).amax(0)-torch.where(agree,delta,9999).amin(0)
        votes=agree.sum(0)
        ok=(votes>=3)&(span>=4)&(5*votes>=3*count)
        total=(c*agree[...,None]).sum(0,dtype=torch.int32)
        result[block]=torch.cat((total,(votes*ok)[:,None]),1).float().cpu().numpy()
    return result[:,3]>0,result[:,:3]/np.maximum(result[:,3:],1)

def aligned(i,views,pts,rgb,avoid):
    samples=[]
    for j,m in views:
        uv=cv2.transform(pts,m).reshape(-1,2)
        u,v=np.rint(uv).astype('int32').T
        ok=(u>0)&(u<WIDTH-1)&(v>0)&(v<HEIGHT-1)
        ok[ok]&=avoid[j,v[ok],u[ok]]<15
        if not ok.any():continue
        coords=np.resize(uv,((len(u)+255)//256,256,2))
        colors=cv2.remap(rgb[j],coords,None,cv2.INTER_LINEAR).reshape(-1,3)[:len(u)]
        samples.append((j-i,colors,ok))
    if len(samples)<3:return None,None
    dt,colors,clear=map(np.stack,zip(*samples))
    return consensus(colors,clear,dt)

def spatial(image,a,ok,bg,crown):
    ease=ramp
    # Use the same footprint on each side when reducing grain.
    def blur(z):return cv2.GaussianBlur(z,(5,5),.95)
    support=blur(ok.astype('f'))
    bg=blur(bg*ok[...,None])/np.maximum(support[...,None],.001)
    img=blur(image.astype('f'))
    def mean(u):return cv2.boxFilter(u,-1,(141,141))
    core=(a>.86).astype('f')
    c=mean(core)
    fg=mean(img*core[...,None])/np.maximum(c[...,None],.001)
    # Fit the observed color as a mixture. Retain the original alpha on
    # invisible, saturated, low-contrast or inconsistent references.
    direction=fg-bg
    energy=(direction**2).sum(2)
    frac=((img-bg)*direction).sum(2)/np.maximum(energy,1)
    residual=np.sqrt(np.mean(((img-bg)-frac[...,None]*direction)**2,axis=2))
    cn=np.sqrt(energy/3)
    # Avoid uncertain geometry on strong architecture contours.
    gray=cv2.cvtColor(bg,cv2.COLOR_RGB2GRAY)
    grad=cv2.magnitude(cv2.Sobel(gray,-1,1,0),cv2.Sobel(gray,-1,0,1))*.125
    grad=cv2.dilate(grad,np.ones((5,5),'uint8'))
    conf=ok*ease(support,.5,.94)*ease(c,.006,.07)*ease(cn,32,68)*(1-ease(residual,7,16))*(1-ease(grad,6,18))
    signal=np.clip(frac,0,1)*conf*ease(frac*cn,7,18)
    # If a plausible small camera alignment error explains the observation,
    # let the original mask stand. Restrict to strand-sized residuals.
    lum=cv2.cvtColor(img,cv2.COLOR_RGB2GRAY)
    valid=ok&(support>.72)
    kernel=cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(15,15))
    low=cv2.erode(np.where(valid,gray,255.),kernel)
    high=cv2.dilate(np.where(valid,gray,0.),kernel)
    contrast=np.maximum(low-lum,lum-high)
    texture=cv2.dilate(high-low,np.ones((9,9),'uint8'))
    fg_luma=cv2.cvtColor(fg,cv2.COLOR_RGB2GRAY)
    thin=np.where(fg_luma<gray,cv2.morphologyEx(lum,cv2.MORPH_BLACKHAT,kernel),
                  cv2.morphologyEx(lum,cv2.MORPH_TOPHAT,kernel))
    strict=signal*ease(contrast,7,17)*(1-ease(texture,17,38))*ease(thin,4,12)
    if crown:return signal,strict
    # Downweight bright skin and saturated fabric along lower contours.
    # This deliberately favors darker strands over ambiguous low-contrast edges.
    red,green,blue=cv2.split(fg)
    hair=(1-ease(fg_luma,88,140))*(1-ease(blue-red,4,24))*(1-ease(red-green,44,72))
    return signal.astype('f'),(strict*hair).astype('f')

def crowns(i,rects,rgb,alpha,avoid,pose,views):
    items=[]
    for x,y in rects:
        area=np.s_[y:y+H,x:x+W]
        src=rgb[i][area].copy()
        a=alpha[i][area].astype('f')/255
        band=(cv2.dilate(a,np.ones((147,147),'uint8'))>.17)&(cv2.erode(a,np.ones((51,51),'uint8'))<.46)
        if not band.any():continue
        off=np.linalg.inv(pose[i])@np.array([[1.,0,x],[0,1.,y],[0,0,1.]])
        samples=[]
        for j,_ in views:
            mat=(pose[j]@off)[:2]
            valid=cv2.warpAffine(avoid[j],mat,(W,H),flags=cv2.WARP_INVERSE_MAP|cv2.INTER_NEAREST,borderValue=255)<15
            if not valid.any():continue
            colors=cv2.warpAffine(rgb[j],mat,(W,H),flags=cv2.WARP_INVERSE_MAP|cv2.INTER_LINEAR)
            samples.append((j-i,colors[band],valid[band]))
        if len(samples)<3:continue
        dt,colors,clear=map(np.stack,zip(*samples))
        ok=np.zeros(a.shape,bool)
        bg=np.zeros(src.shape,'f')
        ok[band],bg[band]=consensus(colors,clear,dt)
        signal,strict=spatial(src,a,ok,bg,True)
        items.append((x,y,dict(img=src,alpha=a,signal=signal,strict=strict)))
    return items

def detect():
    rgb,alpha=arr('rgb'),arr('alpha')
    avoid=arr('avoid',(HEIGHT,WIDTH))
    kernel=np.ones((4*scale+1,)*2,'uint8')
    def block(i):
        avoid[i]=cv2.dilate(alpha[i],kernel)
        return heads(alpha[i])
    with ThreadPoolExecutor(4) as pool:old=list(pool.map(block,range(N)))
    centers=tracks(old)
    with np.load(V/'motion.npz') as motion:
        tr,err=motion['tr'],motion['err']
    pose=np.tile(np.eye(3),(N,1,1))
    out=[]
    for lo,hi in cuts:
        for k in range(lo+1,hi):pose[k]=tr[k]@pose[k-1]
        def compute(i):
            if not old[i] and not len(centers[i]):return {},{},[]
            gate,tiles=region(i,centers[i],old[i],ramp)
            views=[]
            inv=np.linalg.inv(pose[i])
            for step in (1,2,3,5,7,10,14,19,25,32,40,50,62,76):
                for j in (i-step,i+step):
                    if step>CFG["search_frames"] or not lo<=j<hi:continue
                    l,r=sorted((i,j))
                    if np.sum(err[l+1:r+1]**2)<=CFG['motion_error']:
                        views.append((j,(pose[j]@inv)[:2]))
            if len(views)<3:return {},{},[]
            tops=crowns(i,old[i],rgb,alpha,avoid,pose,views)
            samples=[]
            signals={}
            candidates={}
            for x,y in tiles:
                # Always leave enough context for the 141-pixel color filter.
                x0=max(0,min(WIDTH-size,x-pad))
                y0=max(0,min(HEIGHT-size,y-pad))
                crop=np.s_[y0:y0+size,x0:x0+size]
                area=np.s_[y:y+tile,x:x+tile]
                core=np.s_[y-y0:y-y0+tile,x-x0:x-x0+tile]
                w=gate[area]
                if cv2.countNonZero(w)==0:continue
                a=alpha[i][crop]
                if a.max()<128 or a.min()>114:continue
                # The extra 18-pixel halo provides background support for
                # filtering. Only pixels in the narrow band can be changed.
                band=(cv2.dilate(a,np.ones((85,85),'uint8'))>=46)&(cv2.erode(a,np.ones((37,37),'uint8'))<115)
                if not band[core].any():continue
                dy,dx=np.where(band)
                samples.append((x,y,crop,core,band,(dy+y0)*WIDTH+dx+x0))
            if not samples:return signals,candidates,tops
            # Overlapping patches share the same aligned source coordinates.
            mask=np.zeros((HEIGHT,WIDTH),bool)
            for *_,indices in samples:mask.flat[indices]=True
            yy,xx=np.where(mask)
            lookup=np.zeros((HEIGHT,WIDTH),np.int32)
            lookup[yy,xx]=np.arange(len(yy),dtype='int32')
            pts=np.float32(np.column_stack((xx,yy))).reshape(-1,1,2)
            valid,colors=aligned(i,views,pts,rgb,avoid)
            if valid is None:return signals,candidates,tops
            for x,y,crop,core,band,indices in samples:
                slots=lookup.ravel()[indices]
                if not valid[slots].any():continue
                w=gate[y:y+tile,x:x+tile]
                aa=alpha[i][crop].astype('f')/255
                ok=np.zeros(band.shape,bool)
                bg=np.zeros((*band.shape,3),'f')
                ok[band]=valid[slots]
                bg[band]=colors[slots]
                signal,strict=spatial(rgb[i][crop],aa,ok,bg,False)
                signals[x,y]=signal[core].copy()
                dist=cv2.distanceTransform((alpha[i][crop]<46).astype('uint8'),cv2.DIST_L2,5)
                tight=np.minimum(signal*(1-ramp(dist,8*scale,12*scale))*(1-ramp(aa,.13,.45)),np.minimum(strict,.65))
                tight=tight[core].copy()
                tight[:w.shape[0],:w.shape[1]]*=w
                tight[w.shape[0]:]=0
                tight[:,w.shape[1]:]=0
                if (tight>aa[core]+.5/255).any():candidates[x,y]=tight
            return signals,candidates,tops
        def changes(i,window):
            edits={}
            signals,candidates,_=window[i]
            if not candidates:return edits
            total_h=max(y for x,y in signals)+tile
            proposal=np.zeros((total_h,WIDTH),'f')
            for (x,y),tight in candidates.items():
                x0=max(0,min(WIDTH-size,x-pad))
                y0=max(0,min(HEIGHT-size,y-pad))
                crop=np.s_[y0:y0+size,x0:x0+size]
                core=np.s_[y-y0:y-y0+tile,x-x0:x-x0+tile]
                def view(j):return dict(img=rgb[j][crop],alpha=alpha[j][crop].astype('f')/255)
                ref=view(i)
                votes=[]
                for j,(other,_,_) in window.items():
                    if j==i:continue
                    m=headwarp(ref,view(j))
                    if m is None or not .8<np.linalg.det(m[:,:2])<1.25:continue
                    p=np.zeros((size,size),'f')
                    for (u,v),patch in other.items():
                        l,t=max(u,x0),max(v,y0)
                        r,b=min(u+tile,x0+size),min(v+tile,y0+size)
                        if l<r and t<b:p[t-y0:b-y0,l-x0:r-x0]=patch[t-v:b-v,l-u:r-u]
                    p=cv2.dilate(p,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(5,5)))
                    votes.append(cv2.warpAffine(p,m,(size,size),flags=cv2.WARP_INVERSE_MAP|cv2.INTER_LINEAR)[core].copy())
                if len(votes)<2:continue
                w=ramp(np.sort(votes,axis=0)[-2],.035,.115)
                proposal[y:y+tile,x:x+tile]=np.minimum(tight,signals[x,y]*w)
            # Evaluate connectivity across all tiles before adding any opacity.
            base=alpha[i,:total_h]
            joint=cv2.dilate(((proposal>.045)|(base>22)).astype('uint8'),np.ones((3,3),'uint8'))
            n,labels=cv2.connectedComponents(joint)
            anchor=np.bincount(labels[base>96],minlength=n)>10
            anchor[0]=False
            vals=np.rint(255*proposal).astype('uint8')
            yy,xx=np.where((vals>base)&anchor[labels])
            assert (base[yy,xx]<115).all()
            return dict(zip(yy*WIDTH+xx,vals[yy,xx]))
        def upper(i,window):
            edits={}
            for x,y,ref in window[i][2]:
                others=[]
                for j,(_,_,items) in window.items():
                    if j==i or not items:continue
                    xx,yy,other=min(items,key=lambda p:(x-p[0])**2+(y-p[1])**2)
                    if abs(x-xx)<90*scale and abs(y-yy)<60*scale:others.append(other)
                strength=vote(ref,others)
                proposed=np.rint(strength*255).astype('uint8')
                base=alpha[i,y:y+H,x:x+W]
                dy,dx=np.where(proposed>base)
                assert (base[dy,dx]<115).all()
                for ix,val in zip((dy+y)*WIDTH+x+dx,proposed[dy,dx]):
                    edits[ix]=max(edits.get(ix,0),val)
            return np.fromiter(edits,'int32'),np.fromiter(edits.values(),'uint8')

        # Each frame contributes to up to five temporal decisions. Keep a
        # bounded rolling window rather than recomputing its exposure mask.
        with ThreadPoolExecutor(4) as pool:
            pending={}
            past={}
            for i in range(lo,hi):
                for j in range(i,min(hi,i+7)):
                    if j not in pending and j not in past:pending[j]=pool.submit(compute,j)
                past.pop(i-3,None)
                for j in range(i,min(hi,i+3)):
                    if j not in past:past[j]=pending.pop(j).result()
                edits=changes(i,past)
                idx,val=upper(i,past)
                for k in idx:edits.pop(k,None)
                e=np.fromiter(edits,'int32')
                v=np.fromiter(edits.values(),'uint8')
                out.append((np.concatenate((idx,e)),np.concatenate((val,v))))
                if i%24==0:print('HAIR',i,N,flush=True)
    assert len(out)==N
    pending=archive.with_suffix('.tmp')
    with pending.open('wb') as f:
        np.savez(f,lengths=[len(idx) for idx,_ in out],indices=np.concatenate([idx for idx,_ in out]),
                 values=np.concatenate([v for _,v in out]))
    pending.replace(archive)
    return out

def load():
    with np.load(archive,allow_pickle=False) as z:
        ends=np.cumsum(z['lengths'])[:-1]
        edits=list(zip(np.split(z['indices'],ends),np.split(z['values'],ends)))
    assert len(edits)==N
    return edits

@torch.inference_mode()
def run():
    cv2.setNumThreads(1)
    torch.set_num_threads(2)
    edits=load() if archive.exists() else detect()
    rgb=arr('rgb')
    alpha=np.load(V/'alpha.npy',mmap_mode='r+')
    holes=np.load(V/'holes.npy',mmap_mode='r+')
    if not any(idx.size for idx,val in edits):return
    model=Outlines()
    # Replay only through the last edited frame of each shot, maintaining
    # the same recurrent state and continuous alpha as the encoder.
    for lo,hi in cuts:
        last=next((j for j in range(hi-1,lo-1,-1) if edits[j][0].size),None)
        if last is None:continue
        model.reset()
        for i,d in enumerate(prepared_maps(A+lo,A+last+1),lo):
            if i%36==0:print('HAIR',N+i,N,flush=True)
            idx,val=edits[i]
            if not idx.size:
                model.m.process(torch.as_tensor(rgb[i].copy(),device='cuda').permute(2,0,1)[None].float()/255)
                continue
            mat,amt,front,back=model.render(rgb[i].copy(),d,prepare_only=True,hair=edits[i])
            alpha[i].ravel()[idx]=val
            holes[i]=footprint(model,mat,amt,front,back).cpu().numpy()
    alpha.flush()
    holes.flush()
