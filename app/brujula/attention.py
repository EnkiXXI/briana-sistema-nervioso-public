"""Unconfirmed visual attention. Camera-only hints, never tracker seeds/identity.

Small CPU motion residuals are used only with a stationary camera; global
changes, HUD bands and competing regions are rejected. Detector evidence has
priority. No device access and no stored images beyond the preceding frame.
"""
import math
import cv2
import numpy as np
from .control import Observation
from .distant import figures
from .targeting import iou


class VisualAttention:
    def __init__(self):
        self.reset()

    def reset(self):
        self.previous = None
        self.stamp = float('-inf')
        self.box = None
        self.count = 0
        self.reason = ''
        self.settle_until = float('-inf')

    def observe(self, frame, stamp, candidates=None, *, moving=False):
        self.reason = ''
        if not math.isfinite(stamp) or stamp <= self.stamp:
            self.box = None; self.count = 0
            return None
        old_stamp = self.stamp; self.stamp = stamp
        if moving:self.settle_until=stamp+.45
        h, w = frame.shape[:2]
        gray = cv2.cvtColor(cv2.resize(frame, (320, 180)), cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (5, 5), 0)
        prior = self.previous; self.previous = gray
        # Lower-confidence people may attract a glance, never a selection.
        options = figures(candidates or [], frame.shape)
        if len(options) > 1:
            self.box = None; self.count = 0
            return None
        if options:
            box = tuple(options[0][:4]); self.reason = 'figura pendiente de confirmar'
        else:
            # Motion of our own camera/locomotion is not someone else's motion.
            if stamp<self.settle_until or prior is None or not .025 <= stamp-old_stamp <= .45:
                self.box = None; self.count = 0
                return None
            delta = cv2.absdiff(prior, gray)
            mask = (delta > 22).astype(np.uint8)*255
            mask[:18] = 0; mask[158:] = 0; mask[:, :8] = 0; mask[:, -8:] = 0
            if np.count_nonzero(mask) > mask.size*.16:
                self.box = None; self.count = 0
                return None
            # Even a modest full-scene translation means camera/background,
            # not localized motion. No attempt to guess a person from it.
            shifts=[]
            for y0,y1 in ((18,88),(88,158)):
                for x0,x1 in ((8,160),(160,312)):
                    shift,response=cv2.phaseCorrelate(prior[y0:y1,x0:x1].astype(np.float32),
                                                      gray[y0:y1,x0:x1].astype(np.float32),
                                                      cv2.createHanningWindow((x1-x0,y1-y0),cv2.CV_32F))
                    if response>.15 and math.hypot(*shift)>1.5:shifts.append(shift)
            if len(shifts)>=3:
                self.box = None; self.count = 0
                return None
            mask = cv2.dilate(mask, np.ones((9, 9), np.uint8))
            mask = cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((9,25),np.uint8))
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            regions = [cv2.boundingRect(c) for c in contours if cv2.contourArea(c) >= 65]
            regions = [r for r in regions if r[3] >= 16 and r[2]*r[3] < 320*180*.30]
            if len(regions) != 1:
                self.box = None; self.count = 0
                return None
            x,y,bw,bh = regions[0]; box = (x*w/320,y*h/180,bw*w/320,bh*h/180)
            self.reason = 'movimiento localizado, no identificado'
        continuous = self.box is not None and stamp-old_stamp < .45 and iou(box,self.box) > .20
        self.count = self.count+1 if continuous else 1; self.box = box
        if self.count < 2:
            return None
        return Observation(box, .5, stamp, w, h, (.5,.35 if options else .5))
