"""Experimental renderer-frame XYZ packet. No engine or motor integration.

32 bytes LE: version(0x41), valid(0/1), tick u16 at 10Hz,
XYZ i32 millimetres, quaternion xyzw i16/32767, uniform scale u16/256,
two reserved zero bytes, CRC32 over first 28 bytes.
13x48 grid: 8 colour cells + 40 signature bits, 6 data rows + complements.
Last 32 data bits are zero padding. ROOT means renderer, not player capsule.
"""
import math, struct, zlib
import numpy as np

HEADER=0x791CA62E5B
ROI=(.55,.70,.44,.12)
COLORS=np.array([[0,255,255],[255,255,0],[255,0,255],[0,255,0],[0,0,255],[255,0,0],[255,255,0],[0,255,255]])

def encode(position=(0,0,0),rotation=(0,0,0,1),scale=1,tick=0,valid=True):
    p=tuple(position);q=tuple(rotation)
    if len(p)!=3 or len(q)!=4 or not all(math.isfinite(x) for x in (*p,*q,scale)): raise ValueError('finite shape')
    if any(abs(x)>100000 for x in p) or not .03125<=scale<16: raise ValueError('range')
    if abs(sum(x*x for x in q)-1)>.001: raise ValueError('quaternion')
    b=struct.pack('<BBH3i4hH2x',0x41,int(bool(valid)),tick%65536,*[math.floor(v*1000+.5) for v in p],*[int(math.floor(v*32767+.5)) for v in q],int(math.floor(scale*256+.5)))
    return b+struct.pack('<I',zlib.crc32(b))

def parse(b):
    if len(b)!=32:return dict(valid=False,reason='length')
    if zlib.crc32(b[:28])!=struct.unpack('<I',b[28:])[0]:return dict(valid=False,reason='crc')
    v,flags,tick,*a=struct.unpack('<BBH3i4hH2x',b[:28])
    if v!=0x41 or flags not in (0,1) or b[26:28]!=b'\0\0':return dict(valid=False,reason='contract')
    if not flags:return dict(valid=False,reason='shader_invalid',seq=tick)
    p=[x/1000 for x in a[:3]];q=[x/32767 for x in a[3:7]];sc=a[7]/256
    n=sum(x*x for x in q)
    if any(abs(x)>100000 for x in p) or not .03125<=sc<16 or abs(n-1)>.001:return dict(valid=False,reason='range')
    return dict(valid=True,reason='ok',position=p,rotation=[x/math.sqrt(n) for x in q],scale=sc,seq=tick,frame='renderer_sensor_rig')

def grid(b):
    bits=[(v>>i)&1 for v in b for i in range(8)]+[0]*32
    g=np.zeros((13,48),int)
    g[0,8:]=[(HEADER>>i)&1 for i in range(40)]
    for r in range(6):g[1+2*r]=bits[r*48:(r+1)*48];g[2+2*r]=1-g[1+2*r]
    return g

def draw(frame,b,roi=ROI):
    h,w=frame.shape[:2];x,y,rw,rh=roi;g=grid(b)
    for r in range(13):
        for c in range(48):
            v=COLORS[c][::-1] if r==0 and c<8 else np.repeat(g[r,c]*255,3)
            frame[round((y+rh*r/13)*h):round((y+rh*(r+1)/13)*h),round((x+rw*c/48)*w):round((x+rw*(c+1)/48)*w)]=v
    return frame

def decode(frame,roi=ROI):
    h,w=frame.shape[:2];x,y,rw,rh=roi
    if rw*w/48<3 or rh*h/13<3:return dict(valid=False,reason='resolution')
    cells=[]
    for r in range(13):
        row=[]
        for c in range(48):
            a=frame[int((y+rh*(r+.25)/13)*h):int((y+rh*(r+.75)/13)*h),int((x+rw*(c+.25)/48)*w):int((x+rw*(c+.75)/48)*w)]
            if not a.size:return dict(valid=False,reason='roi')
            row.append(np.median(a.reshape(-1,3),axis=0)[::-1])
            if r==0 and c==7 and np.max(np.abs(np.array(row)-COLORS))>65:return dict(valid=False,reason="signature")
        if r==0 and np.max(np.abs(np.array(row[:8])-COLORS))>65:return dict(valid=False,reason="signature")
        cells.append(row)
    a=np.array(cells)
    if np.max(np.abs(a[0,:8]-COLORS))>65:return dict(valid=False,reason='signature')
    lo=np.max(a,axis=2)<75;hi=np.min(a,axis=2)>180
    if not np.all((lo|hi)[1:]) or not np.all((lo|hi)[0,8:]):return dict(valid=False,reason='ambiguous')
    g=hi.astype(int)
    if list(g[0,8:])!=[(HEADER>>i)&1 for i in range(40)]:return dict(valid=False,reason='header')
    if any(not np.all(g[1+2*r]+g[2+2*r]==1) for r in range(6)):return dict(valid=False,reason='complement')
    bits=g[1::2].ravel().tolist()
    if any(bits[256:]):return dict(valid=False,reason='padding')
    return parse(bytes(sum(bits[n*8+i]<<i for i in range(8)) for n in range(32)))
