"""Offline checks. No VRChat, input devices, or network required."""

import unittest

import cv2
import numpy as np

from kart_eye import observe
from kart_nav import Race, wrap


class KartTests(unittest.TestCase):
    def test_split_lane_and_decoy(self):
        f = np.zeros((1032, 1920, 3), np.uint8)
        cv2.line(f, (1550, 600), (1690, 730), (248, 85, 0), 12)
        cv2.circle(f, (1560, 700), 8, (0, 0, 220), -1)
        self.assertIsNone(observe(f))
        cv2.circle(f, (1620, 665), 12, (105, 196, 0), 3)
        cv2.fillPoly(
            f, [np.array([(1612, 657), (1629, 664), (1620, 673)])], (0, 0, 250)
        )
        x, y, *_ = observe(f)
        self.assertLess(np.hypot(x - 140, y - 170), 2)

    def test_crossing(self):
        for position in [852, 1181]:
            r = Race()
            r.i = position
            r.step(1.0, *r.road[position], 180.0)
            self.assertLessEqual(r.i - position, 1)

    def test_loss(self):
        r = Race()
        self.assertEqual(r.step(0.0, None, None, None), (0, 0, 0))
        for i in range(30):
            v = r.step(i, None, None, None)
        self.assertIsNone(v)
        self.assertIsNone(r.step(31, 10, 10, 200))

    def test_bad_observations_remove_power(self):
        r = Race()
        self.assertIsNone(observe(None))
        self.assertIsNone(observe(np.zeros((720, 1280, 3), np.uint8)))
        r.step(0.1, *r.road[0], 180)
        for bad in [None, np.nan, np.inf]:
            self.assertEqual(r.step(0.2, 79, bad, 180)[1], 0)
            self.assertEqual(r.step(0.3, 79, 161, bad)[1], 0)
        self.assertGreater(r.step(0.4, *r.road[1], 180)[1], 0)
        self.assertEqual(r.miss, 0)

    def test_beach(self):
        r = Race()
        r.i = 235
        target = r.road[248] - r.road[235]
        yaw = np.degrees(np.arctan2(target[1] * 1.12, target[0])) - 54
        self.assertLessEqual(r.step(1, *r.road[235], yaw)[1], 0.22)

    def test_audit(self):
        from kart_benchmark import analyze

        r = Race()
        rows = []
        for i in range(10):
            point = (0.03 * i, *r.road[i], 180.0)
            act = r.step(*point)
            rows.append([point[0], *point, *act, 11, 3, [], r.i, r.deviation])
        self.assertEqual(analyze(rows, True)["mismatches"], 0)
        rows[4][5] += 0.1
        self.assertEqual(analyze(rows, True)["first_mismatch"], 4)
        with self.assertRaises(ValueError):
            analyze(rows[::-1])

    def test_wrap(self):
        self.assertEqual(wrap(1 - 359), 2)
        r = Race()
        r.i = r.laplen - 1
        r.step(1.0, *r.road[1], 180.0)
        self.assertEqual(r.i, r.laplen + 1)


if __name__ == "__main__":
    unittest.main()
