from v9_align import *
def windows():
    for lo,hi in cuts:
        for a in range(lo,hi,16):
            b=min(a+24,hi)
            yield a,b
            if b==hi:break
