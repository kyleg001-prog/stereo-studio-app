"""Run official ProPainter locally. Background only, overlapping windows within each shot."""
from v9_align import *
from native_paint import proxy_inputs
import sys, torch
sys.path.insert(0,str(BASE/'ProPainter'))
from model.modules.flow_comp_raft import RAFT_bi
from model.recurrent_flow_completion import RecurrentFlowCompleteNet
from model.propainter import InpaintGenerator
W,H=960,544
torch.set_num_threads(2)
cv2.setNumThreads(2)
weights=BASE/'models'/'propainter'
def path(name):return str(weights/(name+'.pth'))
analysis=read('rgb')
rgb=media.hdr10.ProxyFrames(read('hdr')) if CFG.get('preserve_hdr') else analysis
alpha=read('alpha')
def inputs(i,holes=None):
    data,needed=proxy_inputs(V,i,rgb[i],alpha[i],holes[i] if holes is not None else None)
    if CFG.get('preserve_hdr'):
        # RAFT sees the SDR analysis copy. The plate it propagates is PQ.
        flow_image=cv2.resize(analysis[i],(960,540),interpolation=cv2.INTER_AREA)
        data=(cv2.copyMakeBorder(flow_image,2,2,0,0,cv2.BORDER_REPLICATE),*data[1:])
    return data,needed
@torch.inference_mode()
def run(a,b,rect=(0,0,W,H),motion=None,source=None,*,surround=False):
    if source is None:source=lambda i:inputs(i)[0]
    t=b-a
    x0,y0,x1,y1=rect
    def roi(i):
        raw,plate,mask=source(i)
        if not surround and CANVAS.tiled and CFG.get('preserve_hdr'):raw=analysis[i]
        return tuple(im[y0:y1,x0:x1] for im in (raw,plate,mask))
    param=next(net.parameters())
    raw,r,mask=[torch.as_tensor(np.stack(v),device=param.device).unsqueeze(0) for v in zip(*(roi(i) for i in range(a,b)))]
    raw=raw.permute(0,1,4,2,3).float()/127.5-1
    r=(r.permute(0,1,4,2,3).float()/127.5-1).to(param.dtype)
    mask=mask.unsqueeze(2).to(param.dtype)
    if motion is None:
        seq=[raft(raw[:,i:i+5],iters=20) for i in range(0,t-1,4)]
        gt=tuple(torch.cat(v,1).to(param.dtype) for v in zip(*seq))
    else:gt=motion(raw,a,rect)
    flowmask=torch.nn.functional.max_pool2d(mask[0],5,1,2)[None]
    flows,_=flow.forward_bidirect_flow(gt,flowmask)
    flows=flow.combine_flow(gt,flows,flowmask)
    known=r*(1-mask)
    bg,left=net.img_propagation(known,flows,mask,'nearest')
    filled=known+mask*bg.view_as(r)
    left=left.view_as(mask)
    result=torch.zeros_like(r[0],dtype=torch.float32)
    count=torch.zeros((t,1,1,1),device=param.device)
    for start in range(0,t,8):
        lo=max(0,start-2)
        hi=min(start+10,t)
        ids=list(range(lo,hi))+[j for j in range(0,t,5) if j<lo or j>=hi]
        local=tuple(f[:,lo:hi-1] for f in flows)
        pred=net(filled[:,ids],local,mask[:,ids],left[:,ids],hi-lo)
        result[lo:hi]+=pred.view(-1,3,y1-y0,x1-x0)
        count[lo:hi]+=1
    result/=count
    assert torch.isfinite(result).all()
    result=known[0]+mask[0]*result
    result=((result+1)*127.5).round().clamp_(0,255).byte().permute(0,2,3,1)
    if not surround and not CANVAS.tiled:result=result[:,max(2-y0,0):min(H-2,y1)-y0]
    return result.cpu().numpy()
