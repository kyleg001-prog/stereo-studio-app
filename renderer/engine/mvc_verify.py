"""Validate both views in a tsMuxeR M2TS using the edge264mvc v2 API."""
import ctypes as ct
import re
from collections import deque

class View(ct.Structure):
    _fields_=[('planes',ct.c_void_p*3),('pts',ct.c_int64),('user',ct.c_int64),('display',ct.c_int64),
              ('poc',ct.c_int32),('order',ct.c_int32),('flags',ct.c_uint32),('unused',ct.c_uint32)]

class Frame(ct.Structure):
    _fields_=[('views',View*2),('w',ct.c_int),('h',ct.c_int),('extra',ct.c_byte*112)]

def pairs(path):
    # tsMuxeR assigns 0x1011 and 0x1012 to the two video elementary streams.
    pids=(4113,4114)
    ready={key:deque() for key in pids}
    active={}
    with path.open('rb') as f:
        while packet:=f.read(192):
            if len(packet)!=192 or packet[4]!=71:raise ValueError('M2TS sync error')
            pid=((packet[5]&31)<<8)+packet[6]
            if pid not in ready or not packet[7]&16:continue
            data=packet[9+packet[8] if packet[7]&32 else 8:]
            if packet[5]&64:
                if data[:3]!=b'\0\0\1' or not data[7]&128:raise ValueError('Missing MVC timestamps')
                p=data[9:14]
                pts=((p[0]&14)<<29)+(p[1]<<22)+((p[2]&254)<<14)+(p[3]<<7)+(p[4]>>1)
                if pid in active:ready[pid].append(active[pid])
                if len(ready[pid])>240:raise ValueError('Missing MVC stream')
                active[pid]=(pts,bytearray())
                data=data[9+data[8]:]
                if all(ready.values()):yield tuple(q.popleft() for q in ready.values())
            active[pid][1].extend(data)
    for k in pids:ready[k].append(active[k])
    yield from zip(*ready.values(),strict=True)

def verify_mvc(path,library,fps,count):
    dll=ct.CDLL(str(library))
    if dll.edge264mvc_api_version()>>16!=2:raise ValueError('Requires edge264mvc API 2')
    settings=ct.create_string_buffer(192)
    dll.edge264mvc_default_settings(settings)
    ct.c_int.from_buffer(settings).value=3
    ptr=ct.c_void_p()
    if dll.edge264mvc_open(ct.byref(ptr),settings):raise RuntimeError('Cannot open MVC decoder')
    n=0
    def drain():
        nonlocal n
        frame=Frame()
        while True:
            status=dll.edge264mvc_receive_frame(ptr,ct.byref(frame))
            if status in (-1,-2):return status
            if status:raise ValueError('MVC frame decode error')
            try:
                if (frame.w,frame.h)!=(1920,1080) or any(not v.planes[0] or v.flags&1 for v in frame.views):
                    raise ValueError(f'Missing or damaged MVC eye at frame {n}')
                n+=1
                if n%2400==0:print('Verified MVC pairs',n,flush=True)
            finally:dll.edge264mvc_release_frame(ptr,ct.byref(frame))
    try:
        for i,views in enumerate(pairs(path)):
            if i==0:origin=views[0][0]
            for pts,payload in views:
                if abs(pts-origin-i*90000/fps)>3:raise ValueError(f'MVC timing mismatch at {i}, tick {pts-origin}')
                for nal in re.split(b'\x00\x00(?:\x00)?\x01',payload)[1:]:
                    if nal[0]&31 in (9,10,11,12,24):continue
                    while True:
                        ret=dll.edge264mvc_send_nal(ptr,nal,ct.c_size_t(len(nal)),ct.c_int64(pts),ct.c_int64(0))
                        if ret!=-1:break
                        drain()
                    if ret:raise ValueError(f'MVC NAL decode failed at {i} ({ret})')
            drain()
        if dll.edge264mvc_send_end(ptr) or drain()!=-2 or n!=count:
            raise ValueError(f'Expected {count} MVC pairs, decoded {n}')
    finally:dll.edge264mvc_close(ct.byref(ptr))
