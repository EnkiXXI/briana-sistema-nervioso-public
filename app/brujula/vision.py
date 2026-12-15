"""Independent ONNX adapters. MixFormerV2 weights from AXERA-TECH; see notices."""
from pathlib import Path
import math, os, sys, time
import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
_dlls=[]

def session(path, cuda=True, budget_mb=1800):
    import onnxruntime as ort
    if os.name=='nt':
        for p in (Path(sys.prefix)/'Lib/site-packages/nvidia').glob('*/bin'):
            _dlls.append(os.add_dll_directory(str(p)))
        ort.preload_dlls(directory='')
    options=ort.SessionOptions(); options.intra_op_num_threads=3
    options.log_severity_level=3
    providers=[('CUDAExecutionProvider',dict(device_id=0,gpu_mem_limit=budget_mb*1024**2,
        arena_extend_strategy='kSameAsRequested',cudnn_conv_algo_search='HEURISTIC'))] if cuda else []
    providers.append('CPUExecutionProvider')
    result=ort.InferenceSession(str(path),sess_options=options,providers=providers)
    if cuda and result.get_providers()[0]!='CUDAExecutionProvider':
        raise RuntimeError('CUDA no pudo cargarse. Selecciona CPU explícitamente o revisa Diagnóstico.')
    return result

def sample(frame, box, factor, side):
    x,y,w,h=map(float,box)
    size=max(16,math.ceil(math.sqrt(max(1,w*h))*factor))
    # Cap pathological search boxes before allocation.
    size=min(size,4096)
    left=round(x+w*.5-size*.5); top=round(y+h*.5-size*.5)
    fh,fw=frame.shape[:2]
    patch=np.zeros((size,size,3),np.uint8)
    xa,ya=max(0,left),max(0,top); xb,yb=min(fw,left+size),min(fh,top+size)
    if xb>xa and yb>ya: patch[ya-top:yb-top,xa-left:xb-left]=frame[ya:yb,xa:xb]
    rgb=cv2.cvtColor(cv2.resize(patch,(side,side)),cv2.COLOR_BGR2RGB).astype(np.float32)/255.
    rgb=(rgb-np.array([.485,.456,.406],np.float32))/np.array([.229,.224,.225],np.float32)
    return np.ascontiguousarray(rgb.transpose(2,0,1)[None]), size, (left,top)

def bounded(box, shape):
    H,W=shape[:2];x,y,w,h=map(float,box)
    x=max(0.,min(W-8.,x));y=max(0.,min(H-8.,y))
    return (x,y,max(8.,min(W-x,w)),max(8.,min(H-y,h)))

class Tracker:
    def __init__(self,cuda=True, model='MixFormerV2', net=None):
        self.model=model
        self.net=net if net is not None else session(ROOT/'models'/('mixformer_v2.onnx' if model=='MixFormerV2' else 'vittrack.onnx'),cuda)
        self.provider=self.net.get_providers()[0]
        self.box=None; self.template=None; self.online=None; self.count=0; self.ms=0.
        self.hann=np.outer(np.hanning(18)[1:-1],np.hanning(18)[1:-1])

    def select(self,frame,box):
        self.box=bounded(box,frame.shape)
        self.reference_aspect=self.box[2]/max(1,self.box[3])
        self.template=sample(frame,self.box,2,112 if self.model=='MixFormerV2' else 128)[0]
        self.online=self.template.copy(); self.count=0; self.last_good=time.monotonic()

    def update(self, frame):
        if self.box is None:return None,0.
        start=time.perf_counter()
        side=224 if self.model=='MixFormerV2' else 256
        search,size,origin=sample(frame,self.box,4.5 if side==224 else 4,side)
        if side==224:
            outputs=self.net.run(None,{'img_t':self.template,'img_ot':self.online,'img_search':search})
            cx,cy,w,h=np.asarray(outputs[0]).reshape(-1,4).mean(axis=0)
            score=float(np.asarray(outputs[1]).reshape(-1)[0])
            candidate=(origin[0]+(cx-w/2)*size,origin[1]+(cy-h/2)*size,w*size,h*size)
        else:
            conf,sz,off=self.net.run(None,{'template':self.template,'search':search})
            conf=conf.reshape(16,16)*self.hann;sz=sz.reshape(2,16,16);off=off.reshape(2,16,16)
            iy,ix=np.unravel_index(conf.argmax(),conf.shape);score=float(conf[iy,ix])
            cx=(ix+off[0,iy,ix])/16;cy=(iy+off[1,iy,ix])/16;w=sz[0,iy,ix];h=sz[1,iy,ix]
            candidate=(origin[0]+(cx-w/2)*size,origin[1]+(cy-h/2)*size,w*size,h*size)
        self.ms=(time.perf_counter()-start)*1000
        if not math.isfinite(score) or not all(math.isfinite(v) for v in candidate):return self.box,0.
        oldarea=self.box[2]*self.box[3];newarea=candidate[2]*candidate[3]
        if not .25<newarea/max(1,oldarea)<4 or candidate[2]<8 or candidate[3]<8:score=0.
        aspect=candidate[2]/max(1,candidate[3])/max(.01,self.reference_aspect)
        if not .4<aspect<2.5:score=0.
        if score<.65:self.online=self.template.copy()
        if score>=.35:
            self.box=bounded(candidate,frame.shape);self.count+=1;self.last_good=time.monotonic()
            # Preserve original identity. Refresh only online template after sustained high confidence.
            if side==224 and self.count%100==0 and score>.85:
                self.online=sample(frame,self.box,2,112)[0]
        return self.box,score

class Detector:
    def __init__(self,cuda=True):
        self.net=session(ROOT/'models/yolox.onnx',cuda,1000)
        self.name=self.net.get_inputs()[0].name
        self.grid=[];self.strides=[]
        for s in (8,16,32):
            yy,xx=np.mgrid[:640//s,:640//s]
            self.grid.extend(np.stack([xx,yy],-1).reshape(-1,2)); self.strides.extend([s]*(640//s)**2)
        self.grid=np.asarray(self.grid);self.strides=np.asarray(self.strides)[:,None]

    def detect(self,frame):
        h,w=frame.shape[:2];r=min(640/w,640/h)
        img=np.full((640,640,3),114,np.uint8);res=cv2.resize(frame,(round(w*r),round(h*r)))
        img[:res.shape[0],:res.shape[1]]=res
        pred=self.net.run(None,{self.name:img.transpose(2,0,1)[None].astype(np.float32)})[0].reshape(-1,85)
        pred[:,:2]=(pred[:,:2]+self.grid)*self.strides
        pred[:,2:4]=np.exp(pred[:,2:4])*self.strides
        scores=pred[:,4]*pred[:,5];keep=scores>.25
        xywh=pred[keep,:4]/r;xywh[:,:2]-=xywh[:,2:]/2
        scores=scores[keep];indices=cv2.dnn.NMSBoxes(xywh.tolist(),scores.tolist(),.25,.45)
        return [(*map(float,xywh[int(i)]),float(scores[int(i)])) for i in np.asarray(indices).reshape(-1)]
