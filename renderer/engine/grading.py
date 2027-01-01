"""Fixed, scene-independent BT.709 display grading in normalized luma."""
import numpy as np

INPUT = (16, 19, 24, 33, 50, 70, 85, 104, 122, 139, 151, 164, 181, 204, 235)

def outputs(cfg):
    # Absent points are neutral, including in pre-editor render checkpoints.
    return [cfg.get('rh_y'+str(level), level) for level in INPUT]

def curve(x, cfg):
    y = np.clip(np.asarray(x, dtype=float), 0, 1)
    mix = cfg.get('hd_match', 0) / 100
    if mix or any(k.startswith('rh_y') for k in cfg):
        from scipy.interpolate import PchipInterpolator
        source = np.array(INPUT)
        # Keep old job files reproducible. New jobs store the curve directly.
        target = np.array([16, 26, 40, 52, 66, 83, 95, 112, 129, 150, 170, 192, 216, 230, 235]
                          if mix else outputs(cfg))
        fit = PchipInterpolator((source-16)/219, (target-16)/219)
        y += (mix or 1)*(fit(y)-y)
    y = (y * 2**(cfg.get('exposure_ev', 0)/2.2)) ** (1/cfg.get('gamma', 1))
    y = (y-.4)*cfg.get('contrast', 1)+.4
    shoulder = cfg.get('highlight_compression', 0)
    if shoulder:
        knee = 1-.48*shoulder
        y = np.minimum(y, knee) + (1-knee)*(-np.expm1(-np.maximum(y-knee, 0)/(1-knee)))
    return np.clip(y, 0, 1)

def saturation(cfg):
    return cfg.get('saturation', 1)*cfg.get('rh_saturation', 1)*(1-.135*cfg.get('hd_match', 0)/100)

def grade(rgb, cfg, hdr=True):
    method = cfg.get('tone_method', 0)
    if not hdr or method!=0:
        cfg = {k:v for k,v in cfg.items() if not k.startswith('rh_')}
    if hdr and method==2 and 'bt_saturation' in cfg:
        cfg['saturation'] = cfg.get('saturation', 1)*cfg['bt_saturation']
    if not (cfg.get('hd_match') or cfg.get('highlight_compression') or cfg.get('exposure_ev')
            or any(k.startswith('rh_') for k in cfg)
            or any(cfg.get(k, 1)!=1 for k in ('gamma','saturation','contrast'))):
        return rgb
    import cv2
    y = cv2.transform(rgb, np.float32([[.2126,.7152,.0722]]))
    levels = np.arange(256)
    sat = saturation(cfg)
    shift = (255*curve(levels/255, cfg) - sat*levels).astype(np.float32)
    delta = cv2.LUT(y, shift)
    return cv2.merge([cv2.addWeighted(ch, sat, delta, 1, 0, dtype=cv2.CV_8U)
                      for ch in cv2.split(rgb)])
