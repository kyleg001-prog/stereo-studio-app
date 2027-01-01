"""Optional V10 depth refinement after tracking. Inputs are RGB SDR, relative near-depth and RVM coverage."""
import cv2
import numpy as np

def ramp(x,a,b):
    t=np.clip((x-a)/(b-a),0,1)
    return t*t*(3-2*t)

def sky_weight(rgb,a,top,bottom):
    # Require a wide area of smooth blue touching the top of the actual picture.
    h,w=a.shape
    r,g,b=cv2.split(cv2.GaussianBlur(rgb,(5,5),0).astype('f'))
    strong=(b>112)&(b-r>23)&(b-g>6)&(g-r>9)&(g>90)&(a<.65)
    # Allow the same sky to lose saturation towards the horizon.
    m=((b>112)&(b-r>11)&(b-g>3)&(g-r>4)&(g>90)&(a<.65)).astype('uint8')
    m[:top]=0
    m[round(h*.64):]=0
    m=cv2.morphologyEx(m,cv2.MORPH_OPEN,np.ones((3,3),np.uint8))
    n,labels,stats,_=cv2.connectedComponentsWithStats(m)
    seeds=np.bincount(labels[strong],minlength=n)
    large=(stats[:,2]>.055*w)&(stats[:,4]>.002*h*w)&(seeds>.001*h*w)
    take=(stats[:,1]<=top+3)&large
    take[0]=False
    # Recover adjacent sky split by a pole or roof only with a top anchor.
    if take.any():
        nearby=cv2.dilate(take[labels].astype('uint8'),np.ones((33,33),'uint8'))
        touches=np.bincount(labels[nearby>0],minlength=n)
        take|=large&(stats[:,1]<.18*h)&(touches>.0005*h*w)
        take[0]=False
    sky=take[labels].astype('f')
    sky=cv2.morphologyEx(sky,cv2.MORPH_CLOSE,np.ones((3,3),np.uint8))
    return cv2.GaussianBlur(sky,(5,5),1)*(1-ramp(a,.36,.72))*(1-ramp(np.arange(h,dtype='f')[:,None]/h,.47,.64))

def support(z,valid):
    # Interpolate each side independently using progressively wider neighborhoods.
    total=np.zeros_like(z)
    wt=np.zeros_like(z)
    planes=cv2.merge((z*valid,valid))
    for radius in (8,16,32):
        num,den=cv2.split(cv2.boxFilter(planes,-1,(2*radius+1,)*2))
        weight=ramp(den,.012,.12)*(1-wt)
        total+=num*weight/np.maximum(den,.001)
        wt+=weight
    return total/np.maximum(wt,.001),wt

def refine(z,rgb,a,top,bottom):
    sky=sky_weight(rgb,a,top,bottom)
    z=z-sky*np.maximum(z-.025,0)
    guard=np.ones((9,9),'uint8')
    fg=(cv2.erode(a,guard)>.88).astype('f')
    bg=(cv2.dilate(a,guard)<.06).astype('f')
    for mask in (fg,bg):
        mask[:top]=0
        mask[bottom:]=0
    near,nc=support(z,fg)
    far,fc=support(z,bg)
    # Retain depth within objects. Correct only a narrow band where the
    # two sides are well supported and foreground is convincingly nearer.
    boundary=(a>.5).astype('uint8')
    dist=cv2.distanceTransform(boundary,cv2.DIST_L2,3)+cv2.distanceTransform(1-boundary,cv2.DIST_L2,3)
    strength=(1-ramp(dist,4,13))*nc*fc*ramp(near-far,.065,.23)
    # Prefer the depth model where the matte is soft and there is no sky.
    sky_edge=cv2.dilate(sky,np.ones((25,25),'uint8'))
    sharp=ramp(cv2.dilate(a,guard)-cv2.erode(a,guard),.65,1)
    strength*=np.maximum(sky_edge,.22+.53*sharp)
    coverage=a*(1-.58*sky)
    mixed=coverage*near+(1-coverage)*far
    return z+strength*(mixed-z),sky

class Refiner:
    def __init__(self,top,bottom):
        self.top,self.bottom=top,bottom
        self.prev=None
        self.flow=cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_FAST)
    def step(self,z,rgb,mask):
        a=mask.astype('f')/255
        y=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
        curr,sky=refine(z,rgb,a,self.top,self.bottom)
        if self.prev is not None:
            py,pa,pz=self.prev
            if cv2.absdiff(y,py).mean()<28:
                h,w=z.shape
                uv=self.flow.calc(y,py,None)
                uv[:,:,0]+=np.arange(w,dtype='f')
                uv[:,:,1]+=np.arange(h,dtype='f')[:,None]
                wy,wa,wz=cv2.split(cv2.remap(cv2.merge((py.astype('f'),pa,pz)),uv,None,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE))
                # Reject mismatched pixels and avoid smearing new hair boundaries.
                trust=(1-ramp(abs(wy-y),5,20))*(1-ramp(abs(wa-a),.025,.18))*(1-ramp(abs(wz-curr),.035,.12))
                curr=curr+.64*trust*(wz-curr)
        curr[:self.top]=z[:self.top]
        curr[self.bottom:]=z[self.bottom:]
        self.prev=y,a,curr
        return curr,sky

class BatchRefiner:
    """Write one joined depth map per frame for both repair and projection."""
    def __init__(self, path, count, aspect, images):
        height=min(504,max(1,round(896/aspect)))
        top=(504-height)//2
        self.bounds=(top,top+height)
        self.images=iter(images)
        self.output=np.lib.format.open_memmap(path,'w+','float32',shape=(count,504,896))
        self.index=0
        self.reset()

    def reset(self):
        self.refiner=Refiner(*self.bounds)

    def __call__(self, depth, alpha):
        matte=(alpha[0,0]*255).round().byte().cpu().numpy()
        mask=cv2.resize(matte,(896,504),interpolation=cv2.INTER_AREA)
        refined,_=self.refiner.step(depth,next(self.images),mask)
        if not np.isfinite(refined).all():
            raise ValueError('Invalid V10 depth map.')
        self.output[self.index]=refined
        self.index+=1
        return refined

    def finish(self):
        if self.index!=len(self.output):
            raise ValueError('Incomplete V10 depth batch.')
        self.output.flush()
        print('V10 depth refinement complete',self.index,'frames',flush=True)
