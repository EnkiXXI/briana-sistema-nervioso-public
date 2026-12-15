import math
import unittest
from flight_replay import Director, Pose, segment, replay


class FlightReplay(unittest.TestCase):
    def test_climb_and_pitch_cooldown(self):
        d=Director()
        self.assertEqual(d.step(Pose(0,0,0),0,100),"wait")
        self.assertEqual(d.step(Pose(.2,0,0),.2,100),"pitch_up")
        self.assertEqual(d.step(Pose(.25,0,0),.25,100),"wait")
        self.assertEqual(d.step(Pose(.4,0,11),.4,11),"pitch_down")

    def test_roll_priority_and_direction(self):
        for bank,action in [(10,"bank_right"),(-10,"bank_left")]:
            rows=[Pose(0,0,0),Pose(.1,bank,0),Pose(.2,bank,0)]
            self.assertEqual(replay(rows,0),{"wait":2,action:1})

    def test_stop_latches(self):
        for p,now in [(Pose(0,0,2),.3),(Pose(.2,0,0),.1),
                      (Pose(.1,0,1,False),.1),(Pose(.1,0,math.nan),.1)]:
            d=Director()
            self.assertEqual(d.step(p,now,2),"stop")
            self.assertEqual(d.step(Pose(.2,0,0),.2,0),"stop")

    def test_continuity(self):
        for t in [0,-.1,.31]:
            rows=[Pose(0,0,0),Pose(t,0,1)]
            with self.assertRaises(ValueError):
                segment(rows)
            self.assertEqual(replay(rows,0)["stop"],1)

    def test_return_only_after_rise_and_stable_end(self):
        rows=[Pose(i/10,0,2.57) for i in range(70)]
        self.assertEqual(segment(rows)["stable_return_s"],0)
        rows[3]=Pose(.3,0,27.97)
        self.assertEqual(segment(rows),dict(rise_m=25.4,stable_return_s=6.5))
        rows[-1]=Pose(6.9,14,2.57)
        self.assertEqual(segment(rows)["stable_return_s"],0)
        rows[-1]=Pose(6.9,0,2.57,False)
        with self.assertRaises(ValueError):
            segment(rows)
