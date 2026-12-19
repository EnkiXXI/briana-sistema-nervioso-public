"""Happogahara. Short heading references for a fixed desktop view in VRChat."""
from math import isfinite


def delta(a, b):
    return (a - b + 180) % 360 - 180


def support_profile(rays, seated):
    """Classify support only. Never infer driving authority from avatar height."""
    floor, ahead = rays.get('Floor'), rays.get('AheadFloor')
    if floor is None or ahead is None:
        return 'unknown'
    if seated is True and .48 <= ahead <= .61:
        if .12 <= floor <= .28:
            return 'jza70'
        return 'check support'
    if seated is False and .24 <= floor <= .51 and 1.49 <= ahead <= 2.14:
        return 'walking'
    return 'unknown'


class Bridge:
    """Ordered elevation and bearing gates on this map, not a general GPS."""
    gates = ((4.05, 5.6, 80), (3.88, 4.45, 110),
             (4.12, 4.84, 156), (4.48, 5.12, 197), (4.81, 5.65, 230))

    def __init__(self):
        self.progress = [0, 0]
        self.since = [None, None]
        self.result = None

    def observe(self, t, height, heading):
        if self.result or height is None or heading is None:
            return self.result
        for sign, sequence in enumerate((self.gates, self.gates[::-1])):
            if self.since[sign] is not None and t-self.since[sign] > 90:
                self.progress[sign] = 0
                self.since[sign] = None
            lo,hi,bearing = sequence[self.progress[sign]]
            if lo <= height <= hi and abs(delta(heading, bearing+180*sign)) <= 16:
                if self.progress[sign] == 0:
                    self.since[sign] = t
                self.progress[sign] += 1
                if self.progress[sign] == len(sequence):
                    self.result = ('outbound','return')[sign]
                    return self.result


class Compass:
    """Hold a turn until its predicted exit, with hysteresis around straight."""
    def __init__(self):
        self.yaw = self.stamp = self.tick = None
        self.rate = 0.
        self.key = ""

    def update(self, pose, stamp, now, goal, reverse=False):
        if not isfinite(goal) or not 0 <= goal < 360:
            raise ValueError("heading")
        yaw = pose.get("camera_yaw")
        tick = pose.get("tick")
        if not 0 <= now - stamp < .22:
            raise RuntimeError("old image")
        if (pose.get("valid") and tick is not None and tick != self.tick
                and yaw is not None and isfinite(yaw)):
            if self.stamp is not None:
                dt = stamp - self.stamp
                change = delta(yaw, self.yaw)
                if not 0 < dt <= .32 or abs(change) > 23:
                    raise RuntimeError("heading discontinuity")
                speed = max(-80, min(80, change / dt))
                self.rate = .45 * self.rate + .55 * speed
            self.yaw, self.stamp, self.tick = yaw, stamp, tick
        if self.stamp is None or now - self.stamp > .32:
            raise RuntimeError("stale heading")
        error = delta(goal, self.yaw + self.rate * .20)
        if reverse:
            error = -error
        key = "d" if error > 0 else "a"
        self.key = key if abs(error) > (2 if self.key == key else 6) else ""
        return self.key


def speed_mask(roi):
    import cv2
    mask = cv2.inRange(roi, (210, 190, 130), (255, 251, 205))
    return mask & cv2.inRange(cv2.subtract(roi[:,:,0], roi[:,:,2]), 54, 105)


def hud_offset(frame):
    """Find a nearby gear glyph after changing seats. Reject ambiguous positions."""
    import cv2
    if frame.shape[:2] != (1032,1920):
        raise ValueError('window geometry')
    patch=frame[488:668,664:775,:3]
    mask = speed_mask(patch)
    candidates=[]
    for c in cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
        x,y,w,h=cv2.boundingRect(c)
        dx=round(x+w/2+664-724)
        dy=round(y+h/2+488-554)
        if 18<=w<=34 and 31<=h<=41 and abs(dx)<=22 and abs(dy)<=72:
            candidates.append((dx,dy))
    return candidates[0] if len(candidates)==1 else None


def zero_speed(frame, shift=(0,0)):
    """Require one cyan digit with a tall central hole at the JZA70 speed readout."""
    import cv2
    if frame.shape[:2] != (1032, 1920):
        return False
    dx,dy=shift
    patch = frame[446+dy:508+dy, 690+dx:781+dx,:3]
    mask = speed_mask(patch)
    contours, hierarchy = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    digits = [i for i, c in enumerate(contours)
              if hierarchy[0][i][3] == -1 and cv2.boundingRect(c)[3] >= 22]
    if len(digits) != 1:
        return False
    i = digits[0]
    x, y, w, h = cv2.boundingRect(contours[i])
    j = hierarchy[0][i][2]
    if j < 0 or not (18 <= w <= 32 and 28 <= h <= 43 and 60 <= x+w/2 <= 78):
        return False
    _, _, inner_w, inner_h = cv2.boundingRect(contours[j])
    return inner_h > .59*h and inner_w > .37*w


def corridor(view, anchor=480., *, wide=False):
    """Three cross sections of the road in the 750 x 173 windshield crop."""
    import cv2
    import numpy as np
    if view.shape[:2] != (173, 750):
        raise ValueError("windshield")
    patch = view[88:163, :676, :3].astype(np.float32)
    b, g, r = cv2.split(cv2.blur(patch, (7, 3)))
    raw = patch[:, :, 1]
    var = cv2.blur(raw * raw, (9, 5)) - cv2.blur(raw, (9, 5))**2
    paint = (g>75)&(g<173)&(b-g>-1.5)&(b-g<20)&(g-r>3)&(g-r<17)&(var<280)
    paint |= (g>123)&(g<177)&(b-g>-6)&(b-g<6)&(g-r>2)&(g-r<12)&(var<157)
    mask = cv2.morphologyEx(paint.astype('uint8'), cv2.MORPH_CLOSE,
                            cv2.getStructuringElement(cv2.MORPH_RECT,(27,3)))
    points = []
    for y, width in ((154,206),(138,150),(121,108)):
        row = mask[y-94:y-82].mean(axis=0) > .47
        edges = np.flatnonzero(np.diff(np.r_[0,row,0]))
        choices = []
        for left,right in edges.reshape(-1,2):
            span = int(right-left)
            if span < width*.30 or (span > width*2.6 and (y==121 or (span>630 and not wide))):
                continue
            x = (left+right)/2
            if wide and span>600 and left<60 and right>=620:
                # Both edges are outside the crop. A midpoint would bias us to the left.
                x=480.
            if abs(x-anchor)> (290 if not points else 150):
                continue
            if right>=670:
                x=max(x,left+width*.46)
            score = min(span,width) - abs(anchor-x)*.60
            choices.append((score, float(x), span))
        if choices:
            _,anchor,span=max(choices)
            points.append((y,anchor,span))
    return points


def lookahead(points, rays, *, tracked=False):
    """Aim down visible asphalt. Rays can veto or bias, never authorize a path."""
    if not points or points[0][0] != 154:
        return None
    if points[0][2] < (66 if tracked else 89) and not (len(points)>1 and points[1][0]==138
                                 and points[1][2]>=99 and abs(points[1][1]-480)<175):
        return None
    front = rays.get('Front')
    low = rays.get('FrontLow')
    diagonal = any(rays.get(k) is not None and rays[k] < 3.65
                   for k in ('FrontLeft','FrontRight'))
    if (front is not None and front < (3.5 if diagonal else 2.55)) or (low is not None and low < .35):
        return None
    x = .62*points[0][1] + .38*points[-1][1]
    for name,sign in [('FrontLeft',1),('FrontRight',-1)]:
        distance = rays.get(name)
        if distance is not None:
            x += sign * min(44,max(0,3.6-distance)*25)
    return x-480


def neutral(frame, shift=(0,0)):
    """Both tall uprights and the diagonal of the current JZA70 N."""
    import cv2
    dx,dy=shift
    patch=frame[521+dy:585+dy,683+dx:758+dx,:3]
    mask=cv2.inRange(patch,(190,165,105),(255,255,231))
    contours=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]
    if not contours:
        return False
    x,y,w,h=cv2.boundingRect(max(contours,key=cv2.contourArea))
    if not (26<=w<=33 and 33<=h<=42):
        return False
    char=cv2.resize(mask[y:y+h,x:x+w],(15,18),interpolation=cv2.INTER_AREA)
    return bool(char[:,1:3].mean()>180 and char[:,12:14].mean()>180
                and char[8:10,6:9].mean()>150 and char[1:4,8:11].mean()<90)


def speed_band(frame,shift=(0,0)):
    """JZA70 HUD. Number of digits limits throttle without assuming exact speed."""
    import cv2
    if zero_speed(frame,shift):
        return 'zero'
    dx,dy=shift
    roi=frame[446+dy:508+dy,682+dx:815+dx,:3]
    mask = speed_mask(roi)
    boxes=[cv2.boundingRect(c) for c in cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]]
    digits=[x for x,y,w,h in boxes if 28<=h<=44 and 10<=w<=34]
    if len(digits)==1 and 62<=digits[0]<=75:
        return 'single'
    if len(digits)==2:
        return 'double'
    return 'unknown'


def speed_value(roi, shapes, labels):
    """Match the two dashboard positions against locally calibrated prototypes."""
    import numpy as np
    import cv2
    mask = speed_mask(roi)
    digits=[]
    for c in cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
        x,y,w,h=cv2.boundingRect(c)
        if 28<=h<=44 and 10<=w<=34:
            v=cv2.resize(mask[y:y+h,x:x+w],(16,22),interpolation=cv2.INTER_AREA)
            error=np.abs(shapes-v.ravel().astype('float32')).mean(axis=1)
            idx=int(error.argmin())
            if error[idx]>37:
                return None
            digits.append((x,int(labels[idx])))
    digits.sort()
    if len(digits)==1 and 62<=digits[0][0]<=75:
        return digits[0][1]
    if len(digits)==2 and 20<=digits[1][0]-digits[0][0]<=36:
        return 10*digits[0][1]+digits[1][1]
    return None


class Descent:
    """Use only on a verified downhill run. Forget the reference after a climb."""
    refs = ((18,99),(20,104),(21,129),(22,168),(23,201),(24,246),
            (25,272),(26,288),(27,308),(29,309),(30,288),(31,238),
            (32,175),(33,140),(35,130),(38,115),(40,115),(41,125),
            (42,148),(43,198),(44,238),(45,266),(46,284),(47,296),
            (48,302),(50,313),(52,309),(53,303),(54,287),(55,245),
            (56,188),(57,160),(58,144),(60,128),(62,116),(64,116),
            (66,121),(67,102),(68,52),(69,16),(70,8),(72,20))

    def __init__(self):
        self.low = 100.
        self.enabled = True

    def preview(self, y):
        if not self.enabled or y is None or y > self.low+.9:
            return None
        return interpolate(self.refs, y-.50)

    def heading(self, y):
        if not self.enabled or y is None:
            return None
        self.low = min(y,self.low)
        if y < 18 or y > self.low+.9:
            self.enabled = False
            return None
        return interpolate(self.refs,y)


def interpolate(refs, y):
    if y is not None:
        for (a,u),(b,v) in zip(refs,refs[1:]):
            if a <= y <= b:
                return (u+delta(v,u)*(y-a)/(b-a))%360
    return None


class Uphill:
    """Opt-in ascent after the bridge. Heading table is specific to this bend."""
    refs=((16,215),(17,211),(18,201),(19,184),(20,162),(21,137),
          (22,111),(23,90),(24,76),(25,65),(26,60))

    def heading(self, y):
        return interpolate(self.refs,y)

    def target(self, y, offset):
        # In the uphill left turn the distant strip is on the inside of the
        # bend. Steering toward it too early cuts across the grassy bank.
        correction = max(-4, min(5, offset*.035))
        return self.heading(y) + correction


class Lane:
    def __init__(self):
        self.compass=Compass()
        self.bad=None
        self.zero=None
        self.fast=None
        self.offset=None
        self.uphill=None
        self.descent=None
        self.anchor=None
        self.full_width_at=None

    def road(self, view, pose):
        anchor = 480.
        height = pose.get('root_y')
        if self.uphill and height is not None and 19 <= height <= 24:
            anchor = min(440., self.anchor or 385.)
        wide = False
        if self.descent and not self.uphill:
            guide = self.descent.preview(height)
            wide = guide is not None and abs(delta(guide,pose['camera_yaw']))<=50
        return corridor(view, anchor, wide=wide)

    def decide(self,pose,stamp,now,points,rays,speed,elapsed,kmh=None):
        if support_profile(rays,True) != 'jza70':
            return 's','support'
        yaw=pose['camera_yaw']
        ref=self.uphill.heading(pose.get('root_y')) if self.uphill else None
        if ref is not None and abs(delta(ref,yaw))>65:
            return 's','off route'
        guide = self.descent.heading(pose.get('root_y')) if self.descent and not self.uphill else None
        if guide is not None and abs(delta(guide,yaw))>50:
            return 's','off route'
        # Only follow a narrow patch if it matches the recent left bend on the climb.
        recent = (ref is not None and self.full_width_at is not None and
                  0 <= now-self.full_width_at < .85 and self.anchor is not None and
                  points and 190 < points[0][1] < 400 and abs(points[0][1]-self.anchor)<52 and
                  kmh is not None and kmh<=15)
        offset=lookahead(points,rays,tracked=bool(recent))
        if (ref is not None and self.anchor is not None and offset is not None
                and 18 <= pose['root_y'] <= 24 and abs(points[0][1]-self.anchor)>95):
            # The stone wall can resemble asphalt when the bonnet rises.
            # Require continuity with the last accepted strip, even after a miss.
            offset=None
        if offset is None or speed=='unknown':
            if self.bad is None:
                self.bad=now
            if now-self.bad>.38:
                return 's','lost'
            # Brake on missing asphalt but keep the orientation clock alive.
            self.compass.update(pose,stamp,now,yaw)
            self.compass.key=''
            self.offset=None
            return 's',''
        if self.compass.stamp is not None and now-self.compass.stamp>.31:
            return 's','late'
        self.bad=None
        self.anchor=points[0][1]
        if points[0][2]>=89:
            self.full_width_at=now
        self.offset=offset if self.offset is None else .55*offset+.45*self.offset
        goal=(yaw+max(-42,min(42,self.offset*.115)))%360
        if guide is not None:
            # Keep the camera in charge of centering while anticipating hairpins.
            ahead=self.descent.preview(pose['root_y'])
            if ahead is None:ahead=guide
            curve=delta(ahead,guide)
            if abs(curve)>=7 or abs(delta(guide,yaw))>15:
                goal=(ahead+max(-9,min(9,self.offset*.05)))%360
            else:
                goal=(goal+max(-14,min(14,delta(guide,goal)*.50)))%360
        if ref is not None:
            goal=self.uphill.target(pose['root_y'],self.offset)
        key=self.compass.update(pose,stamp,now,goal)
        self.zero=(self.zero or now) if speed=='zero' else None
        self.fast=(self.fast or now) if speed=='double' else None
        if self.zero is not None and now-self.zero>1.65:
            return 's','stuck'
        if kmh is not None:
            bend=abs(points[0][1]-points[-1][1])
            target=max(11,24-.055*abs(self.offset)-.06*bend-.15*abs(self.compass.rate))
            if guide is not None and abs(curve)>=7:
                target=min(target,15)
            if guide is not None and 23 <= pose['root_y'] <= 26.5:
                # Slow before the bank, while the car still has normal support.
                target=min(target,11)
            if ref is not None:
                target=max(15,min(19,target))
            if kmh>target+2:
                return key+'s',''
            if kmh<target-2 and elapsed>.27:
                return key+'w',''
            return key,''
        if self.fast is not None:
            if now-self.fast>.46 or abs(self.offset)>95:
                return key+'s',''
            return key,''
        if elapsed<.28 or (elapsed>1.0 and speed=='single' and abs(self.offset)>90):
            return key,''
        return key+'w',''
