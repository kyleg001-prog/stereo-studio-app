from context_v9 import *
import torch
import torch.nn.functional as F
from stereograft.core.depth import DepthEstimator
from stereograft.core.depth import _fit_affine,frames_to_pil
from depth_anything_3.model.dualdpt import custom_interpolate
from concurrent.futures import ThreadPoolExecutor

def pre(im):
    a=cv2.resize(im,(504,284),interpolation=cv2.INTER_AREA)
    return cv2.resize(a,(504,280),interpolation=cv2.INTER_AREA)

def preprocess(clip):
    t=torch.from_numpy(np.stack([pre(im) for im in clip])).permute(0,3,1,2).contiguous().float().div_(255)
    return t.sub_(torch.tensor([.485,.456,.406])[None,:,None,None]).div_(torch.tensor([.229,.224,.225])[None,:,None,None])

class MainHead(torch.nn.Module):
    def __init__(self,head):
        super().__init__()
        self.mod=head
    def forward(self,*features):
        m=self.mod
        pyramid=[]
        for i,j in enumerate(m.intermediate_layer_idx):
            x=m.norm(features[j]).permute(0,2,1).reshape(-1,2048,20,36)
            x=m.projects[i](x)
            if m.pos_embed:x=m._add_pos_embed(x,504,280)
            pyramid.append(m.resize_layers[i](x))
        s=m.scratch
        a,b,c,d=[getattr(s,f'layer{i+1}_rn')(t) for i,t in enumerate(pyramid)]
        x=s.refinenet4(d,size=c.shape[-2:])
        x=s.refinenet3(x,c,size=b.shape[-2:])
        x=s.refinenet2(x,b,size=a.shape[-2:])
        x=s.refinenet1(x,a)
        x=s.output_conv1(x)
        x=custom_interpolate(x,(280,504),mode='bilinear',align_corners=True)
        if m.pos_embed:x=m._add_pos_embed(x,504,280)
        return m._apply_activation_single(s.output_conv2(x)[:,0],m.activation)

class Fast(DepthEstimator):
    @staticmethod
    def _to_inverse_depth(d):return d
    def __init__(self):
        super().__init__(str(BASE/'models/da3'),process_res=504,window=16,overlap=6)
        self.head=MainHead(self.model.model.head)
        self.graph=None
        self.trt=None
    def fixed_grid(self):
        # All V5 inputs are 20x36 patch grids plus a camera token. Avoid
        # synchronizing on a GPU reduction twice in every attention block.
        net=self.model.model.backbone.pretrained
        getpos=net._prepare_rope
        positions={}
        def grid(b,s,h,w,device):
            assert (b,h,w)==(1,280,504)
            if s not in positions:positions[s]=getpos(b,s,h,w,device)
            return positions[s]
        net._prepare_rope=grid
        rope=net.rope
        def rotate(tokens,pos):
            cs=rope._compute_frequency_components(tokens.size(-1)//2,37,tokens.device,tokens.dtype)
            return torch.cat([rope._apply_1d_rope(x,pos[...,i],*cs) for i,x in enumerate(tokens.chunk(2,-1))],dim=-1)
        rope.forward=rotate
        head=self.head.mod
        add_pos=head._add_pos_embed
        embeddings={}
        def cached(x,w,h):
            key=(x.shape[1:],x.dtype,w,h)
            if key not in embeddings:embeddings[key]=add_pos(torch.zeros_like(x[:1]),w,h)
            return x+embeddings[key]
        head._add_pos_embed=cached
    def core(self,t):
        with torch.autocast(device_type='cuda',dtype=torch.bfloat16,cache_enabled=False):
            feats,_=self.model.model.backbone(t,cam_token=None,export_feat_layers=[],ref_view_strategy='saddle_balanced')
        inputs=[f[0].reshape(len(t[0]),720,2048) for f in feats]
        return torch.cat([(self.trt if self.trt and len(t[0])-i>=8 else self.head)(*[v[i:i+8] for v in inputs]) for i in range(0,len(t[0]),8)])
    @torch.inference_mode()
    def capture(self,t):
        self.static=t[:,:16].clone()
        st=torch.cuda.Stream()
        st.wait_stream(torch.cuda.current_stream())
        with torch.cuda.stream(st):
            for i in range(2):self.core(self.static)
        torch.cuda.current_stream().wait_stream(st)
        self.graph=torch.cuda.CUDAGraph()
        with torch.cuda.graph(self.graph):
            self.out=self.core(self.static)
    @torch.inference_mode()
    def fast(self,t):
        if t.shape[1]!=16 or self.graph is None:return self.core(t)
        self.static.copy_(t)
        self.graph.replay()
        return self.out
    @torch.inference_mode()
    def compute(self,t):
        buf=[]
        for i in range(0,len(t),10):
            hi=min(len(t),i+16)
            pred=self.fast(t[None,i:hi])
            buf.append(pred.clone())
            if hi>=len(t):break
        return torch.cat(buf).float().cpu()
    @staticmethod
    def align(buf,n):
        aligned=np.empty((n,504,896),dtype=np.float32)
        k=0
        for i in range(0,n,10):
            hi=min(n,i+16)
            sub=buf[k:k+hi-i]
            raw=F.interpolate(sub[:,None],(504,896),mode='bilinear',align_corners=False)[:,0].numpy()
            if i==0:aligned[:hi]=raw
            else:
                a,b=_fit_affine(raw[:6],aligned[i:i+6])
                aligned[i+6:hi]=a*raw[6:]+b
            if hi>=n:break
            k+=16
        return aligned
