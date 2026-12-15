"""Local DINOv2 descriptors of a fictional avatar. Frozen weights, no API calls.

0.1.9: one batched inference per search, optional reuse of the engine's fresh
detections, crops from the native-resolution capture
when available, and an explicit outcome for telemetry (match / ambiguous / ...).
Thresholds and the decision rule are unchanged unless a calibration file is
explicitly supplied (see evaluation/calibrate_gallery.py).

26821 candidate: an unsuccessful, unambiguous search may request a bounded
native-resolution tile scan. It retains capture freshness and does not feed
generic person acquisition. No extra scan after an ambiguous appearance match.
"""
from pathlib import Path
import json,os,sys,time
import cv2,numpy as np
from .priority import GalleryMatch
from .targeting import iou

MEAN=np.array([.485,.456,.406],np.float32);STD=np.array([.229,.224,.225],np.float32)
SCORE_MIN=.78;MARGIN_MIN=.08;AMBIGUITY=.065;MAX_CROPS=6;BATCH=16


def prepare(im,layout='stretch'):
    # Preserve full body rather than centre-cropping the outfit away.
    if layout=='padded':
        h,w=im.shape[:2];side=max(h,w);canvas=np.full((side,side,3),114,np.uint8)
        canvas[(side-h)//2:(side-h)//2+h,(side-w)//2:(side-w)//2+w]=im;im=canvas
    rgb=cv2.cvtColor(cv2.resize(im,(224,224),interpolation=cv2.INTER_AREA),cv2.COLOR_BGR2RGB).astype(np.float32)/255
    return ((rgb-MEAN)/STD).transpose(2,0,1)


class AppearanceEncoder:
    def __init__(self,path,cuda=True):
        import onnxruntime as ort
        self.dlls=[]
        if os.name=='nt':
            for p in (Path(sys.prefix)/'Lib/site-packages/nvidia').glob('*/bin'):
                self.dlls.append(os.add_dll_directory(str(p)))
            ort.preload_dlls(directory='')
        opt=ort.SessionOptions();opt.intra_op_num_threads=2;opt.log_severity_level=3
        providers=[('CUDAExecutionProvider',dict(device_id=0,gpu_mem_limit=768*1024**2,arena_extend_strategy='kSameAsRequested',cudnn_conv_algo_search='HEURISTIC'))] if cuda else []
        self.net=ort.InferenceSession(str(path),opt,providers=providers+['CPUExecutionProvider'])
        self.provider=self.net.get_providers()[0]
        shape=self.net.get_inputs()[0].shape
        self.dynamic_batch=not isinstance(shape[0],int)

    def tokens(self,images,layout='stretch'):
        """Full last_hidden_state (CLS + patch tokens), batched when the ONNX allows it."""
        return self.run([prepare(im,layout) for im in images])

    def run(self,batch):
        out=[];step=BATCH if self.dynamic_batch else 1
        for i in range(0,len(batch),step):
            out.append(self.net.run(None,{'pixel_values':np.ascontiguousarray(np.stack(batch[i:i+step]))})[0])
        return np.concatenate(out) if out else np.zeros((0,1,384),np.float32)

    @staticmethod
    def cls(out):
        # CLS embedding (384 dimensions), not averaged image pixels.
        v=out[:,0] if out.ndim==3 else out
        return np.float32(v/np.maximum(1e-8,np.linalg.norm(v,axis=1,keepdims=True)))

    def encode(self,images,layout='stretch'):
        if not len(images):return np.zeros((0,384),np.float32)
        return self.cls(self.run([prepare(im,layout) for im in images]))

    def encode_pairs(self,images):
        """Stretch and padded layouts of every crop in a single batched inference."""
        if not len(images):return np.zeros((0,384),np.float32),np.zeros((0,384),np.float32)
        v=self.cls(self.run([prepare(im,'stretch') for im in images]+[prepare(im,'padded') for im in images]))
        return v[:len(images)],v[len(images):]


class AppearanceGallery:
    def __init__(self,root,cuda=True,detector=None):
        self.root=Path(root);self.manifest=json.loads((self.root/'gallery.json').read_text(encoding='utf8'))
        self.cuda=cuda
        self.encoder=AppearanceEncoder(self.root/'dinov2-small.onnx',cuda)
        data=np.load(self.root/'embeddings.npz',allow_pickle=False)
        self.vectors=data['positive'];self.negatives=data['negative'];self.indices=data['sample_indices']
        self.samples=self.manifest['samples'];self.last_scores=[];self.last_outcome='idle'
        self._detector=detector
        self.score_min=SCORE_MIN;self.margin_min=MARGIN_MIN
        self.review_at=0.;self.review_inferences=0
        self.scan_at=float('-inf');self.scan_info={};self.capture_deadline=float('inf')

    @property
    def detector(self):
        # Lazy: only searches without fresh engine detections need a second YOLOX.
        if self._detector is None:
            from .vision import Detector
            self._detector=Detector(self.cuda)
        return self._detector

    def crops(self,frame,candidates,native=None,scale=1.):
        crops=[];boxes=[]
        H,W=frame.shape[:2];src=native if native is not None else frame
        s=scale if native is not None else 1.;SH,SW=src.shape[:2]
        # Pixel budget belongs to the actual source, not the 960px tracker view.
        # Do not trust a claimed scale which could turn a tiny crop into evidence.
        if not np.isfinite(s) or s<=0:return boxes,crops
        s=min(s,SW/max(1,W),SH/max(1,H))
        for c in candidates:
            if len(c)!=5 or not all(np.isfinite(c)) or c[4]<.30:continue
            x,y,w,h=c[:4]
            if min(w,h)*s<20 or h*s<48 or not .6<h/max(1,w)<5:continue
            x=max(0,int(x));y=max(0,int(y));w=min(int(w),W-x);h=min(int(h),H-y)
            if min(w,h)*s<20:continue
            nx,ny=int(x*s),int(y*s);nw=min(int(round(w*s)),SW-nx);nh=min(int(round(h*s)),SH-ny)
            if min(nw,nh)<20 or nh<48:continue
            boxes.append((x,y,w,h));crops.append(src[ny:ny+nh,nx:nx+nw])
            if len(crops)>=MAX_CROPS:break
        return boxes,crops

    def score(self,crops):
        """Per-crop best positive (index) and best negative, both layouts in one batch."""
        stretch,padded=self.encoder.encode_pairs(crops)
        rows=[]
        for v,pad in zip(stretch,padded):
            pair=np.stack((v,pad),axis=1)
            scores=(self.vectors@pair).max(axis=1);ix=int(np.argmax(scores))
            negative=float(np.max(self.negatives@pair)) if len(self.negatives) else 0.
            rows.append((float(scores[ix]),ix,negative,(v+pad)/2))
        return rows

    def rank(self,frame,candidates,native=None,scale=1.):
        boxes,crops=self.crops(frame,candidates,native,scale)
        self.last_scores=[]
        if not crops:
            self.last_outcome='no_candidates';return None
        ranked=[]
        for box,(score,ix,negative,_) in zip(boxes,self.score(crops)):
            self.last_scores.append(dict(box=box,score=score,negative=negative))
            if score>=self.score_min and score-negative>=self.margin_min:
                ranked.append(GalleryMatch(box,score,self.samples[int(self.indices[ix])]))
        ranked.sort(key=lambda m:m.score,reverse=True)
        if not ranked:
            self.last_outcome='no_match';return None
        top=ranked[0]
        if any(iou(m.box,top.box)<.2 and top.score-m.score<AMBIGUITY for m in ranked[1:]):
            self.last_outcome='ambiguous';return None
        self.last_outcome='match'
        return top

    def find(self,frame,candidates=None,native=None,scale=1.):
        if candidates is None:candidates=self.detector.detect(frame)
        # Review at most two already-proposed distant figures at source resolution.
        # This path never feeds anonymous acquisition or bypasses the identity gate.
        if self._detector is not None and time.monotonic()-self.review_at>=.5:
            from .appearance_proposals import refine
            # Never load another GPU detector just to refine shared proposals.
            if any(len(c)==5 and c[4]>=.30 and 0<c[3]<frame.shape[0]*.14 for c in candidates):
                self.review_at=time.monotonic()
                candidates,self.review_inferences=refine(frame,candidates,self.detector,native,scale)
        match=self.rank(frame,candidates,native,scale)
        # Reviewed Companion appearance only: a distant figure missing from full-frame
        # YOLO can be proposed at a second scale. Never override ambiguity or
        # weaken the gallery/temporal gates; no proposals go to generic pursuit.
        now=time.monotonic()
        if (match is None and self.last_outcome!='ambiguous' and native is not None
                and now-self.scan_at>=.5 and now<self.capture_deadline):
            from .priority_scan import scan
            self.scan_at=now
            proposals,self.scan_info=scan(frame,candidates,self.detector,native,scale,self.capture_deadline)
            if self.scan_info.get('proposals',0) and time.monotonic()<self.capture_deadline:
                first=self.last_outcome
                match=self.rank(frame,proposals,native,scale)
                # 26821 review: a re-rank whose proposals yield no valid crop must not turn a
                # first-pass 'no_match' (a conflicting appearance: gate resets) into
                # 'no_candidates' (a detection gap: gate preserves sightings).
                if match is None and self.last_outcome=='no_candidates':self.last_outcome=first
            elif self.scan_info.get('proposals',0):
                # The tiles used the whole budget: a second DINO pass would only produce a
                # result the engine must discard as stale. Keep the first-pass outcome.
                self.scan_info=dict(self.scan_info,reason='deadline_before_rank')
        return match
