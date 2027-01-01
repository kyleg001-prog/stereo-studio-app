from v8_layer import *
from v8_source import maps,prepared_maps
from v9_align import V,full_range,cuts
from v9full_layout import config
edges=config(A,B).edges
def arr(key,dims=None):
    f=V/(key+'.npy')
    if dims is None:return np.load(f,mmap_mode='r')
    return np.lib.format.open_memmap(f,'w+','uint8',shape=(N,*dims))

@torch.inference_mode()
def prepare():
    torch.set_num_threads(2)
    cv2.setNumThreads(2)
    m=Outlines()
    assert [k-A for k in edges if A<k<B]==[p for p,_ in cuts[1:]]
    rgb=arr('rgb',(HEIGHT,WIDTH,3))
    wide=np.lib.format.open_memmap(V/'hdr.npy','w+','uint16',shape=rgb.shape) if CFG.get('preserve_hdr') else None
    matte=arr('alpha',(HEIGHT,WIDTH))
    holes=arr('holes',(HEIGHT,WIDTH))
    low=arr('gray',(540,960))
    warm=A
    source=media.frames(info,warm,B,WIDTH,HEIGHT,wide=wide)
    refinement=None
    if CFG.get('v10_depth'):
        from v10_depth import BatchRefiner
        refinement=BatchRefiner(V/'refined.npy',N,info['aspect'],frames(A,B,896,504))
    for t,(r,d) in enumerate(zip(source,maps(warm,B),strict=True),warm):
        if t in edges:
            m.reset()
            if refinement is not None:refinement.reset()
        alpha,amt,front,back=m.render(r,d,prepare_only=True,refine_depth=refinement if t>=A else None)
        if t<A:continue
        i=t-A
        rgb[i]=r
        low[i]=cv2.cvtColor(cv2.resize(r,(960,540),interpolation=cv2.INTER_AREA),cv2.COLOR_RGB2GRAY)
        matte[i]=(alpha[0,0]*255).round().byte().cpu().numpy()
        h=footprint(m,alpha,amt,front,back)
        holes[i]=h.cpu().numpy()
        if i%100==0:print(i,time.ctime())
    assert i==N-1
    if refinement is not None:refinement.finish()
    print('complete',time.ctime())

def footprint(m,alpha,amt,front,back):
    h=torch.zeros_like(front,dtype=torch.uint8)
    for sign in (1,-1):
        def see(o):
            return F.grid_sample(alpha,m.grid(o,sign),mode='bilinear',padding_mode='border',align_corners=True)
        top=see(front)
        bg=see(back)
        edge=((amt>CFG['mask_threshold'])&(top<.96)&(bg>.14))[0,0]
        edge[:CROP_Y]=False;edge[-CROP_Y:]=False;edge[:,:CROP_X]=False;edge[:,-CROP_X:]=False
        core=(edge & ((amt>=.5)&(top<.5)&(bg>=.5))[0,0])
        for mask,n in [(edge,1),(core,2)]:
            y,x=torch.where(mask)
            bx=(x-sign*back[y,x]).round().long().clamp(0,WIDTH-1)
            h[y,bx]=h[y,bx].clamp_min(n)
    return h
