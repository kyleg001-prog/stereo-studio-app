from context_v9 import *
import torch
from v5_render import pair,NEAR,FAR,SCALE
import torch.nn.functional as F
class Matte:
    def __init__(self):
        self.model=torch.jit.load(str(BASE/'models/rvm_resnet50_fp32.torchscript'),map_location='cuda').eval()
        self.reset()
    def reset(self):self.state=[None]*4
    @torch.inference_mode()
    def process(self,x):
        # Keep RVM's recurrent features at their original budget. Its guided
        # refinement and the foreground composition use the full source tensor.
        f,a,*self.state=self.model(x,*self.state,.4/PIXEL_SCALE)
        return f.clamp(0,1),a.clamp(0,1)
def up(t,size=(HEIGHT,WIDTH)):
    return F.interpolate(t,size,mode='bilinear',align_corners=False)

def box(t,k):
    return F.avg_pool2d(t,k,1,k//2,count_include_pad=False)

def ease(t):
    s=t.clamp(0,1)
    return s*s*(3-2*s)

class Outlines:
    def __init__(self):
        self.m=Matte()
        self.x=torch.arange(WIDTH,device='cuda',dtype=torch.float32)[None,:].expand(HEIGHT,WIDTH)
        self.y=torch.arange(HEIGHT,device='cuda',dtype=torch.float32)[:,None].expand(HEIGHT,WIDTH)*(2/(HEIGHT-1))-1
        self.info=[]
    def reset(self):self.m.reset()
    def grid(self,offset,sign):
        return torch.stack(((self.x-sign*offset)*(2/(WIDTH-1))-1,self.y),-1)[None]
    @torch.inference_mode()
    def render(self,rgb,d,inspect=False,prepare_only=False,repair=None,capture=None,wide=None,refine_depth=None,hair=None,project=None):
        x=torch.as_tensor(rgb,device='cuda').permute(2,0,1)[None].float()/255
        f,a=self.m.process(x)
        if refine_depth is not None:
            d=refine_depth(d,a)
        z=torch.as_tensor(d,device='cuda')[None,None]
        # Estimate both surface depths from solid pixels away from the matte transition.
        z4=up(z,(270,480))
        a4=F.avg_pool2d(a,4*PIXEL_SCALE,4*PIXEL_SCALE)
        core=box(a4,3)
        fg=ease((core-.78)/.2)*a4
        bg=ease((.20-core)/.18)*(1-a4)
        fields=box(box(torch.cat((fg,bg,fg*z4,bg*z4),dim=1),13),9)
        fw,bw,fd,bd=fields.chunk(4,dim=1)
        # Correct uncertain boundaries only where the depth map independently
        # supports a person with a distinct background behind them.
        near=fd/fw.clamp_min(.001)
        far=bd/bw.clamp_min(.001)
        gap=near-far
        support=ease((torch.minimum(fw,bw)-.018)/.145)*ease((gap-CFG['min_depth_gap'])/.175)
        support=box(support,3)
        amount=up(support)
        front=up(near)[0,0]
        back=up(far)[0,0]
        off1=(front*(NEAR+FAR)-FAR)*(.5*SCALE)
        off2=(back*(NEAR+FAR)-FAR)*(.5*SCALE)
        # Keep the source for opaque pixels. Use the foreground estimate
        # only to reduce color bleed in partially transparent edge pixels.
        alpha=ease((a-.015)/.97)*.32+a*.68
        if hair is not None and hair[0].size:
            idx,value=hair
            ix=torch.as_tensor(idx.astype('int64'),device='cuda')
            dst=alpha.view(-1)
            dst[ix]=torch.maximum(dst[ix],torch.as_tensor(value,device='cuda').float()/255)
        if prepare_only:return alpha,amount,off1,off2
        if wide is not None:
            # Only transfer a bounded edge correction from the matte model.
            # An opaque subject always retains its original PQ values.
            f=(wide+(f-x).clamp(-.25,.25)*.4).clamp(0,1)
            x=wide
        premul=(x+CFG['spill_reduction']*(f-x).clamp(-.25,.25)*(2*(1-alpha)).clamp(0,1))*alpha
        rgba=torch.cat([premul,alpha],dim=1)
        # Fill newly exposed background with nearby unmasked color. At each
        # scale normalize by the amount of clear background, excluding clothing.
        clear=ease((.21-alpha)/.20)
        src=F.avg_pool2d(torch.cat((x*clear,clear),dim=1),2,2)
        fill=None
        pyramid=[src]
        for i in range(2+PIXEL_SCALE):pyramid.append(F.avg_pool2d(pyramid[-1],2,2,ceil_mode=True,count_include_pad=False))
        for band in reversed(pyramid):
            v=box(band,5)
            color=v[:,:3]/v[:,3:].clamp_min(.001)
            valid=ease(v[:,3:]/.14)
            if fill is None:fill=color
            else:fill=torch.lerp(up(fill,color.shape[-2:]),color,valid)
        background=torch.lerp(up(fill),((x-premul)/(1-alpha).clamp_min(.05)).clamp(0,1),ease((.65-alpha)/.48))
        if repair is not None:background=repair(background,alpha)
        if inspect:
            self.debug=(a[0,0].cpu().numpy(),amount[0,0].cpu().numpy(),front.cpu().numpy(),back.cpu().numpy())
        def layer(base,reverse):
            sign=-1 if reverse else 1
            top=F.grid_sample(rgba,self.grid(off1,sign),mode='bilinear',padding_mode='border',align_corners=True)
            under=F.grid_sample(background,self.grid(off2,sign),mode='bicubic',padding_mode='border',align_corners=True)
            composite=(top[:,:3]+under*(1-top[:,3:]))*255
            return torch.lerp(base,composite,amount)
        stat=torch.stack([a4.mean(),support.mean(),(support>.5).float().mean(),(gap*support).sum()/support.sum().clamp_min(1)])
        result=pair(rgb,d,NEAR*SCALE,FAR*SCALE,edge_layer=layer,capture=capture,wide=wide,project=project)
        self.info.append(stat.cpu().numpy())
        return result
