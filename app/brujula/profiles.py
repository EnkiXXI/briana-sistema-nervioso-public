"""Local, user-labelled visual references; not biometric identity recognition."""
import json, uuid, math
from pathlib import Path
from dataclasses import dataclass
import cv2
import numpy as np
from .targeting import iou


def read_image(path):
    return cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)


def write_image(path, image):
    ok, data = cv2.imencode('.png', image)
    if not ok: raise ValueError('No se pudo guardar la referencia')
    data.tofile(str(path))


class ProfileStore:
    def __init__(self, root):
        self.root = Path(root); self.root.mkdir(parents=True, exist_ok=True)

    def path(self, key):
        if not isinstance(key, str) or len(key) != 32 or any(c not in '0123456789abcdef' for c in key):
            raise ValueError('Identificador de perfil inválido')
        return self.root / key

    def list(self):
        result = []
        for p in self.root.glob('*/person.json'):
            try:
                d = self.load(p.parent.name); result.append(d)
            except (OSError, ValueError, KeyError): pass
        return sorted(result, key=lambda x: x['name'].casefold())

    def load(self, key):
        d = json.loads((self.path(key) / 'person.json').read_text(encoding='utf8'))
        if d['id'] != key or d.get('schema') != 1: raise ValueError('Perfil no válido')
        return d

    def save(self, d):
        p = self.path(d['id']); p.mkdir(exist_ok=True)
        temp = p / 'person.tmp'
        temp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding='utf8')
        temp.replace(p / 'person.json')

    def create(self, name):
        name = name.strip()[:60]
        if not name: raise ValueError('Escribe un nombre')
        if any(d['name'].casefold() == name.casefold() for d in self.list()):
            raise ValueError('Ya existe un perfil con ese nombre')
        d = dict(schema=1, id=uuid.uuid4().hex, name=name, samples=[])
        self.save(d); return d

    def add(self, key, frame, box, label, role='body', height=.48):
        if role not in ('body', 'head'): raise ValueError('Tipo de referencia inválido')
        if not all(math.isfinite(v) for v in box): raise ValueError('Selección no válida')
        H, W = frame.shape[:2]; x,y,w,h = map(int, box)
        if x < 0 or y < 0 or w < 16 or h < 16 or x+w > W or y+h > H:
            raise ValueError('Marca un rectángulo completo de al menos 16 × 16 píxeles')
        d = self.load(key)
        if len(d['samples']) >= 30: raise ValueError('Máximo 30 muestras por perfil; elimina una antes de añadir otra')
        sid = uuid.uuid4().hex
        write_image(self.path(key) / (sid+'.png'), frame[y:y+h, x:x+w].copy())
        d['samples'].append(dict(id=sid, label=label.strip()[:80] or 'Referencia', role=role,
                                 width=w, height=h, target_height=float(height)))
        self.save(d); return sid

    def remove(self, key, sid):
        d = self.load(key)
        d['samples'] = [s for s in d['samples'] if s['id'] != sid]
        self.save(d)  # Keep image on disk for recovery, exclude from recognition.

    def calibrate(self, key, height):
        d = self.load(key)
        for s in d['samples']:
            if s['role'] == 'body': s['target_height'] = float(height)
        self.save(d)


@dataclass
class Match:
    box: tuple
    score: float
    sample: dict


class ProfileMatcher:
    """Search only saved crops, no generic person detector and no background learning.

    SIFT + RANSAC for scale/rotation, strict multiscale correlation fallback.
    Similar distant matches cause abstention. Runs only while tracking is idle.
    """
    def __init__(self, store, key):
        self.sift = cv2.SIFT_create(nfeatures=1000)
        self.refs = []
        d = store.load(key)
        for s in d['samples']:
            image = read_image(store.path(key) / (s['id']+'.png'))
            if image is None: continue
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            kp, des = self.sift.detectAndCompute(gray, None)
            self.refs.append((s, image, gray, kp, des))

    @classmethod
    def from_frame(cls,frame,box,target_height):
        """Session-only crop from manual, saved-profile or confirmed detector selection.

        This supplies appearance for tracking, never a person's name or identity.
        """
        self=cls.__new__(cls);self.sift=cv2.SIFT_create(nfeatures=1000);self.refs=[]
        x,y,w,h=map(int,box);H,W=frame.shape[:2]
        if x<0 or y<0 or min(w,h)<16 or x+w>W or y+h>H:return self
        image=frame[y:y+h,x:x+w].copy();gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY)
        kp,des=self.sift.detectAndCompute(gray,None)
        sample=dict(id='session-selected',role='body',target_height=target_height)
        self.refs.append((sample,image,gray,kp,des));return self

    def find(self, frame):
        if not self.refs:return None
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        fk, fd = self.sift.detectAndCompute(gray, None)
        matches = []
        for s, image, rg, rk, rd in self.refs:
            h,w = rg.shape; H,W = gray.shape
            if rd is not None and fd is not None and len(fd) >= 2:
                pairs = cv2.BFMatcher().knnMatch(rd, fd, k=2)
                good = [a for pair in pairs if len(pair)==2 for a,b in [pair] if a.distance < .68*b.distance]
                if len(good) >= 8:
                    src = np.float32([rk[m.queryIdx].pt for m in good])
                    dst = np.float32([fk[m.trainIdx].pt for m in good])
                    matrix, mask = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=3)
                    if matrix is not None and mask is not None:
                        keep = mask.ravel().astype(bool); pts = src[keep]
                        coverage = np.ptp(pts,axis=0) if len(pts) else [0,0]
                        scale = np.linalg.norm(matrix[:,0]); angle = abs(math.atan2(matrix[1,0],matrix[0,0]))
                        if keep.sum() >= 8 and keep.mean() >= .65 and coverage[0] > w*.25 and coverage[1] > h*.25 and .15 < scale < 5 and angle < .35:
                            corners = cv2.transform(np.float32([[[0,0],[w,0],[w,h],[0,h]]]), matrix)[0]
                            lo=corners.min(axis=0); hi=corners.max(axis=0)
                            box=(*lo,*(hi-lo))
                            if lo.min()>=0 and hi[0]<=W and hi[1]<=H:
                                # Background keypoints can survive after the person leaves.
                                # Require dense appearance agreement inside the crop centre too.
                                aligned=cv2.warpAffine(frame,cv2.invertAffineTransform(matrix),(w,h))
                                centre=np.zeros((h,w),np.uint8)
                                cv2.ellipse(centre,(w//2,h//2),(max(1,int(w*.30)),max(1,int(h*.43))),0,0,360,1,-1)
                                mask_c=centre.astype(bool)
                                a=rg[mask_c].astype(float);b=cv2.cvtColor(aligned,cv2.COLOR_BGR2GRAY)[mask_c].astype(float)
                                da=a-a.mean();db=b-b.mean()
                                similarity=float(np.dot(da,db)/max(1e-6,np.linalg.norm(da)*np.linalg.norm(db)))
                                color_error=np.abs(aligned[mask_c].astype(float)-image[mask_c].astype(float)).mean()
                                if similarity>=.60 and color_error<42:
                                    matches.append(Match(tuple(map(float,box)), float(min(.99,.85+keep.sum()*.003)), s))
            # Full crop correlation rejects plain backgrounds and preserves color.
            if float(rg.std()) < 15: continue
            for scale in (.35,.5,.7,1.,1.4,2.):
                tw,th=round(w*scale),round(h*scale)
                if min(tw,th)<20 or tw>W or th>H: continue
                tpl=cv2.resize(rg,(tw,th)); corr=cv2.matchTemplate(gray,tpl,cv2.TM_CCOEFF_NORMED)
                for _ in range(2):
                    _,value,_,xy=cv2.minMaxLoc(corr)
                    if value < .9: break
                    x,y=xy; patch=cv2.resize(frame[y:y+th,x:x+tw],(w,h))
                    color_error=np.abs(patch.astype(float).mean((0,1))-image.astype(float).mean((0,1))).mean()
                    if color_error<28: matches.append(Match((x,y,tw,th),float(value),s))
                    corr[max(0,y-th//2):min(corr.shape[0],y+th//2+1),max(0,x-tw//2):min(corr.shape[1],x+tw//2+1)]=-1
        # Prefer a whole-body reference: head-only cannot set walking distance.
        bodies=[m for m in matches if m.sample['role']=='body']
        pool=sorted(bodies or matches,key=lambda m:m.score,reverse=True)
        if not pool:return None
        top=pool[0]
        for other in pool[1:]:
            if iou(top.box,other.box)<.2 and other.score>=top.score-.06:return None
        return top


class Confirmation:
    def __init__(self): self.reset()
    def reset(self): self.previous=None;self.count=0;self.stamp=0
    def update(self, match, stamp):
        if stamp<=self.stamp:return None
        if match is None:self.reset();return None
        same=(self.previous is not None and stamp-self.stamp<3 and
              self.previous.sample['role']==match.sample['role'] and iou(self.previous.box,match.box)>.5)
        self.count=self.count+1 if same else 1;self.previous=match;self.stamp=stamp
        return match if self.count>=3 else None
