from context_v9 import CFG
"""Optimize ProPainter RAFT inference without dropping iterations or reducing precision.
Use the same layers as sczhou/ProPainter, and reuse invariant work. See ProPainter/LICENSE.
"""
from RAFT.corr import CorrBlock,bilinear_sampler
import torch
class CachedMotion:
    def __init__(self,model):
        self.m=model.fix_raft
        self.saved={}
        self.n=0
        self.cache=0
        self.grids={}
    def direction(self,image,one,two):
        m=self.m
        net,inp=m.cnet(image).split([m.hidden_dim,m.context_dim],dim=1)
        net,inp=torch.tanh(net),torch.relu(inp)
        key=image.shape
        if key not in self.grids:
            base=m.initialize_flow(image)[0]
            r=m.args.corr_radius
            offsets=torch.linspace(-r,r,2*r+1,device=image.device)
            delta=torch.stack(torch.meshgrid(offsets,offsets,indexing='ij'),dim=-1)[None]
            self.grids[key]=(base,delta)
        base,delta=self.grids[key]
        b,_,h,w=base.shape
        xy=base
        pyr=CorrBlock(one,two,radius=m.args.corr_radius).corr_pyramid
        u=m.update_block
        for it in range(CFG['raft_iterations']):
            center=xy.permute(0,2,3,1).reshape(b*h*w,1,1,2)
            corr=torch.cat([bilinear_sampler(c,center/(2**level)+delta).view(b,h,w,-1)
                            for level,c in enumerate(pyr)],dim=-1).permute(0,3,1,2).contiguous()
            feat=u.encoder(xy-base,corr)
            net=u.gru(net,torch.cat([inp,feat],dim=1))
            xy=xy+u.flow_head(net)
        # Intermediate upsampled outputs never feed the next update.
        return m.upsample_flow(xy-base,.25*u.mask(net)).half()
    def __call__(self,raw,a,rect):
        seq=[]
        nxt={}
        for start in range(0,raw.shape[1]-1,4):
            pack=raw[0,start:start+5].contiguous()
            key=(a+start,len(pack),rect)
            if key in self.saved:
                pair=self.saved[key]
                self.cache+=len(pack)-1
            else:
                x,y=pack[:-1],pack[1:]
                one,two=self.m.fnet([x,y])
                pair=(self.direction(x,one,two),self.direction(y,two,one))
                self.n+=len(pack)-1
            seq.append(pair)
            if start>=16:nxt[key]=pair
        self.saved=nxt
        return tuple(torch.cat(f,dim=0)[None] for f in zip(*seq))
