import unittest
from happo_drive import drive, plan
from happo_nav import Bridge, Compass, Lane, Uphill, lookahead, corridor, speed_band
from happo_replay import path, summary
from happo_nav import Descent, support_profile, hud_offset, neutral

SEAT = dict(Floor=.1661,AheadFloor=.5252)


class SteeringTest(unittest.TestCase):
    def setUp(self):
        self.t = 0
        self.edges = []

    def wait(self, secs):
        self.t += secs

    def run_steps(self, guard=lambda: None):
        drive(["d:.62", "dw:.69", "d:.32", "ds:.78", "s:.4"], guard,
              lambda k, v: self.edges.append((k, v, round(self.t, 3))),
              lambda i, t: None, lambda: self.t, self.wait)

    def test_hold_between_pedals(self):
        self.run_steps()
        self.assertEqual(self.edges, [
            ("d", True, 0), ("w", True, .62), ("w", False, 1.31),
            ("s", True, 1.63), ("d", False, 2.41), ("s", False, 2.81)])

    def test_cancel(self):
        def guard():
            if self.t > .7:
                raise RuntimeError("lost focus")
        with self.assertRaises(RuntimeError):
            self.run_steps(guard)
        self.assertEqual([(k, v) for k,v,t in self.edges[-2:]], [("d", False), ("w", False)])

    def test_invalid(self):
        for s in (["ws:1"], ["ad:1"], ["x:1"], ["q:1"], ["aw:nan"], ["d:2"]*5):
            with self.assertRaises(ValueError):
                plan(s)

    def test_compass(self):
        compass = Compass()
        def point(t, yaw, goal=8, reverse=False):
            return compass.update(dict(valid=True, tick=int(t*10), camera_yaw=yaw), t, t, goal, reverse)
        self.assertEqual(point(0, 355), "d")
        self.assertEqual(point(.1, 358), "d")
        self.assertEqual(point(.2, 2), "")
        self.assertEqual(point(.3, 5), "")
        self.assertEqual(point(.4, 5, 30, True), "a")
        with self.assertRaises(RuntimeError):
            compass.update(dict(valid=False), .8, .8, 0)

    def test_expired_tick_releases(self):
        compass = Compass()
        def steer(i,t):
            return compass.update(dict(valid=True,tick=1,camera_yaw=42), t, t, 80)
        with self.assertRaisesRegex(RuntimeError, "stale heading"):
            drive(["w:1"], lambda:None, lambda k,v:self.edges.append((k,v)),
                  lambda i,t:None,lambda:self.t,self.wait,steering=steer)
        self.assertEqual(self.edges, [("d",True),("w",True),("d",False),("w",False)])

    def test_rays_veto_or_bias(self):
        points=[(154,480,200),(138,480,150)]
        self.assertIsNone(lookahead([],dict(Front=None)))
        self.assertIsNone(lookahead(points,dict(Front=2.2)))
        self.assertIsNone(lookahead(points,dict(Front=3.3975,FrontLeft=3.3307)))
        self.assertIsNone(lookahead(points,dict(Front=3.2166,FrontRight=3.218)))
        self.assertEqual(lookahead(points,dict(Front=3.2)),0)
        self.assertIsNone(lookahead(points,dict(FrontLow=.0014)))
        self.assertGreater(lookahead(points,dict(FrontLeft=2.2)),0)
        self.assertLess(lookahead(points,dict(FrontRight=2.2)),0)
        self.assertIsNone(lookahead([(154,230,75)],{}))

    def test_sun_and_shade(self):
        import numpy as np
        for bgr in [(153,155,149),(110,99,88)]:
            a=np.zeros((173,750,3),np.uint8)
            a[:,390:590]=bgr
            points=corridor(a)
            self.assertEqual(len(points),3)
            self.assertLess(abs(lookahead(points,{})),15)

    def test_brake_when_road_lost(self):
        lane=Lane()
        pose=dict(camera_yaw=45,tick=0,valid=True)
        self.assertEqual(lane.decide(pose,1,1,[],SEAT,'single',1),('s',''))
        self.assertEqual(lane.decide(pose,1.5,1.5,[],SEAT,'single',1.5),('s','lost'))

    def test_braking_keeps_fresh_heading(self):
        lane=Lane()
        points=[(154,480,240),(138,480,180)]
        for i in range(6):
            t=1+.1*i
            pose=dict(camera_yaw=10+i,tick=i,valid=True)
            key,why=lane.decide(pose,t,t,points if i in (0,5) else [],SEAT,'single',t)
            self.assertEqual(why,'')
            self.assertEqual(key,'w' if i in (0,5) else 's')

    def test_profiles(self):
        foot = dict(Floor=.38,AheadFloor=1.77)
        self.assertEqual(support_profile(SEAT,True),'jza70')
        self.assertEqual(support_profile(foot,False),'walking')
        self.assertEqual(support_profile(foot,True),'unknown')
        self.assertEqual(support_profile(dict(SEAT,Floor=.34),True),'check support')
        self.assertEqual(Lane().decide({},0,0,[],foot,'zero',0),('s','support'))

    def test_dash_does_not_clip_tens(self):
        import cv2
        import numpy as np
        im=np.zeros((1032,1920,3),np.uint8)
        cyan=(250,232,174)
        self.assertEqual(speed_band(im),'unknown')
        cv2.ellipse(im,(763,483),(11,16),0,0,360,cyan,4)
        self.assertEqual(speed_band(im),'zero')
        im[:]=0
        for x in (750,780):
            cv2.rectangle(im,(x,466),(x+20,500),cyan,-1)
        self.assertEqual(speed_band(im),'double')

    def test_gear_anchor_after_reseating(self):
        import cv2
        import numpy as np
        im=np.zeros((1032,1920,3),np.uint8)
        cyan=(250,232,174)
        self.assertIsNone(hud_offset(im))
        cv2.ellipse(im,(771,514),(11,16),0,0,360,cyan,4)
        for a,b in [((721,570),(721,600)),((744,570),(744,600)),((721,570),(744,600))]:
            cv2.line(im,a,b,cyan,6)
        shift=hud_offset(im)
        self.assertEqual(shift,(9,32))
        self.assertTrue(neutral(im,shift))
        self.assertEqual(speed_band(im,shift),'zero')
        self.assertFalse(neutral(im))

    def test_direction_needs_ordered_gates(self):
        points=[(4.75,79),(4.21,116),(4.58,161),(4.82,191),(5.01,229)]
        for order, direction in [(points,'outbound'),(points[::-1],'return')]:
            bridge=Bridge()
            for i,(height,yaw) in enumerate(order):
                result=bridge.observe(5*i,height,(yaw+180*(direction=='return'))%360)
                self.assertEqual(result, direction if i==4 else None)
        bridge=Bridge()
        for i,(height,yaw) in enumerate(points):
            self.assertIsNone(bridge.observe(i*40,height,yaw))

    def test_distance_excludes_gaps(self):
        rows=[dict(t=t,stamp=t,yaw=90,height=15,kmh=speed,cmd='w',rays={},stopped=False)
              for t,speed in [(0,36),(.1,36),(.2,None),(.3,36),(1,36)]]
        self.assertEqual(summary(dict(samples=rows))['estimated_metres'],1)
        self.assertEqual(list(path(rows))[-1][:2],[1,0])

    def test_descent_wide_section_is_not_a_left_turn(self):
        import numpy as np
        road=np.full((173,750,3),(110,99,88),np.uint8)
        lane=Lane()
        self.assertFalse(lane.road(road,dict(root_y=46,camera_yaw=264)))
        lane.descent=Descent()
        pose=dict(root_y=46,camera_yaw=264,tick=1,valid=True)
        points=lane.road(road,pose)
        self.assertEqual(lookahead(points,{}),0)
        self.assertEqual(lane.decide(pose,1,1,points,dict(SEAT,Front=1.8),'single',1,8),('s',''))
        self.assertFalse(lane.road(road,dict(root_y=46,camera_yaw=80)))
        self.assertFalse(lane.road(np.zeros_like(road),pose))

    def test_descent_is_one_way(self):
        descent=Descent()
        self.assertIsNone(descent.heading(74))
        self.assertEqual(descent.heading(47.5),299)
        self.assertIsNone(descent.heading(49))
        self.assertIsNone(descent.heading(47))
        descent=Descent()
        self.assertEqual(descent.heading(20),104)
        self.assertIsNone(descent.heading(10))
        self.assertIsNone(descent.heading(20))

    def test_tight_turn_requires_history_and_rays(self):
        lane=Lane()
        lane.uphill=Uphill()
        def decide(t,width,**extra):
            pose=dict(valid=True,camera_yaw=105,tick=round(t*10),root_y=22.5)
            return lane.decide(pose,t,t,[(154,290,width)],dict(SEAT,**extra),'single',t,9)[0]
        self.assertEqual(decide(1,72),'s')
        self.assertEqual(decide(1.1,109),'aw')
        self.assertEqual(decide(1.2,72),'aw')
        self.assertEqual(decide(1.3,72,Front=1.6),'s')
        for t in range(14,20):
            self.assertEqual(decide(t/10,72),'aw')
        self.assertEqual(decide(2,72),'s')

    def test_uphill_outside_segment(self):
        slope=Uphill()
        self.assertIsNone(slope.heading(10))
        self.assertEqual(slope.heading(22.5),100.5)
        lane=Lane()
        lane.uphill=slope
        self.assertEqual(lane.decide(dict(camera_yaw=300,root_y=22),1,1,[],SEAT,'zero',0),
                         ('s','off route'))

    def test_uphill_wall_cannot_replace_left_lane(self):
        lane=Lane()
        lane.uphill=Uphill()
        def drive_at(t,x):
            pose=dict(valid=True,camera_yaw=142,tick=round(t*10),root_y=20.67)
            return lane.decide(pose,t,t,[(154,x,128)],SEAT,'single',t,9)
        self.assertIn('w',drive_at(1,304)[0])
        for i,x in enumerate([586,608,442,558],11):
            self.assertEqual(drive_at(i/10,x),('s',''))
        self.assertEqual(drive_at(1.5,554),('s','lost'))
        self.assertEqual(lane.anchor,304)

    def test_honda_leaves_room_on_inside_of_bend(self):
        slope=Uphill()
        self.assertGreaterEqual(slope.target(19,-190),180)
        self.assertLess(slope.target(22,200),120)
        self.assertTrue(all(a[1]>b[1] for a,b in zip(slope.refs,slope.refs[1:])))

    def test_subaru_reduces_speed_before_support_loss(self):
        lane=Lane()
        lane.descent=Descent()
        pose=dict(valid=True,tick=5,camera_yaw=271,root_y=25.82)
        key,reason=lane.decide(pose,1,1,[(154,468,415)],SEAT,'double',4,15)
        self.assertEqual((key,reason),('s',''))
