"""ITU-R BT.2446-1 Method A, plus an optional display lift for SDR playback."""
import cv2
import numpy as np


def _method_a(rgb, to_709):
    # ITU-R BT.2446-1, section 4.1 tables 2 and 3. Linear BT.2020 in nits.
    r,g,b=np.moveaxis(np.clip(rgb/1000.,0,1)**(1/2.4),-1,0)
    y=.2627*r+.6780*g+.0593*b
    ph=1+32*(1000/10000)**(1/2.4)
    ps=1+32*(100/10000)**(1/2.4)
    p=np.log1p((ph-1)*y)/np.log(ph)
    knee=np.where(p<=.7399,1.077*p,np.where(p<.9909,(-1.151*p+2.7811)*p-.6302,.5*p+.5))
    sdr=np.expm1(knee*np.log(ps))/(ps-1)
    factor=np.divide(sdr,1.1*y,out=np.zeros_like(y),where=y>0)
    cb=factor*(b-y)/1.8814
    cr=factor*(r-y)/1.4746
    adjusted=sdr-np.maximum(.1*cr,0)
    red=adjusted+1.4746*cr
    blue=adjusted+1.8814*cb
    green=(adjusted-.2627*red-.0593*blue)/.678
    # Method A ends at SDR BT.2020. For SDR output convert to linear BT.709 and
    # limit out-of-gamut components, then apply inverse display gamma.
    linear=np.maximum(np.stack([red,green,blue],axis=-1),0)**2.4
    rec709=cv2.transform(linear,to_709)
    return np.rint(np.clip(rec709,0,1)**(1/2.4)*255).astype('uint8')

def _brighter(a):
    # Additional display adjustment, separate from the published method.
    rgb=a.astype(np.float32)/255
    peak=rgb.max(axis=2)
    gain=2**(1/2.4)
    high=np.maximum(peak*gain-.75,0)
    mapped=np.minimum(peak*gain,.75)+.25*(-np.expm1(-4*high))
    return np.rint(rgb*(mapped/np.maximum(peak,1e-8))[:,:,None]*255).astype(np.uint8)


def apply(light, to_709, brighter=False):
    # The mapping is local to each pixel. Limit scratch memory at 4K and
    # keep the same response across scanlines, frames and render batches.
    result = np.empty(light.shape, np.uint8)
    for start in range(0, light.shape[0], 96):
        band = slice(start, start+96)
        sdr = _method_a(light[band], to_709)
        result[band] = _brighter(sdr) if brighter else sdr
    return result
