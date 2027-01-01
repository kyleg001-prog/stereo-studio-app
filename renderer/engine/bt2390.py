"""Static max-RGB display mapping using ITU-R BT.2390-8 section 5.4.1."""
from functools import lru_cache
import struct
import numpy as np


def metadata(frame):
    """Read the native AVMasteringDisplayMetadata and AVContentLightMetadata fields."""
    result = {}
    for kind, side in frame.side_data.items():
        if kind.name == 'MASTERING_DISPLAY_METADATA' and side.buffer_size >= 88:
            # Eight chromaticity rationals, minimum and maximum, two presence flags.
            num, den, _, present = struct.unpack_from('=iiii', bytes(side), 72)
            if present and den > 0 and 100 <= num/den <= 10000:
                result['mastering'] = round(num/den)
        elif kind.name == 'CONTENT_LIGHT_LEVEL' and side.buffer_size >= 8:
            cll, _ = struct.unpack_from('=II', bytes(side))
            if 100 <= cll <= 10000:
                result['cll'] = cll
    return result


def source_peak(cfg, tags, mode):
    choice = cfg.get('bt_source', 0)
    if choice in (2, 3, 4):
        return {2:1000, 3:4000, 4:10000}[choice]
    if mode == 'HLG':
        return 1000  # Matches Studio's reference HLG display.
    order = ('cll','mastering') if choice == 1 else ('mastering','cll')
    return next((tags[k] for k in order if k in tags), 1000)


def pq(nits):
    p = (np.asarray(nits, dtype=float)/10000)**(2610/16384)
    return ((3424/4096 + 2413/128*p)/(1 + 2392/128*p))**(2523/32)


def map_nits(light, source, target):
    # Equal black points (0.005 nit) remove the toe term. Below the knee the
    # mapping is identity. The Hermite segment ends with zero slope at white.
    if source <= target:
        return np.minimum(light, target)
    white = pq(source)
    knee = 1.5*pq(target) - .5*white
    signal = np.minimum(pq(light), white)
    t = np.maximum((signal-knee)/(white-knee), 0)
    # With the specified knee, the Hermite polynomial reduces to this cubic.
    mapped = signal - (white-knee)*t**2*(1-t/3)
    p = mapped**(32/2523)
    return 10000*(np.maximum(p-3424/4096,0)/(2413/128-2392/128*p))**(16384/2610)


@lru_cache(maxsize=8)
def gains(source, target, ev):
    # Square-root spacing gives fine steps near black and covers even the
    # highest BT.2020 to BT.709 matrix gain on a 10,000-nit input.
    nits = (np.arange(65536, dtype=float)/450)**2
    light = map_nits(nits*2**ev, source, target)
    scale = np.full_like(light, 2**ev/target)
    np.divide(light, nits*target, out=scale, where=nits>0)
    return scale.astype(np.float32)


def apply(linear, peak, cfg, source, encode):
    table = gains(source, cfg.get('bt_target', 100), cfg.get('bt_input_ev', 0))
    np.sqrt(peak, out=peak)
    np.rint(peak*450, out=peak)
    linear *= table[peak.astype(np.uint16)][:,:,None]
    np.minimum(linear, 1, out=linear)
    if cfg.get('bt_display', 0):
        np.power(linear, 1/2.4, out=linear)
        return np.rint(linear*255).astype(np.uint8)
    return encode[np.rint(linear*65535).astype(np.uint16)]
