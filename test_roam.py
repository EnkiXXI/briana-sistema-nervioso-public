"""Offline regression checks for the local roaming experiment."""

from unittest.mock import Mock
import unittest
from unittest.mock import patch
import numpy as np
from app.brujula import pose_v2
from roam import Navigator, transitional, RoamingPilot
from roam_motor import valid_order
from test_trials import observation


class Roaming(unittest.TestCase):
    def test_limits(self):
        self.assertTrue(valid_order([0.77, -0.53, 1.18], 1.0))
        for row in [
            [],
            [0.9, 0, 1.1],
            [0.1, 0.6, 1.1],
            [0, 0, 1.3],
            [0, 0, 1.0],
            [-0.3, 0, 1.1],
            [0, float("nan"), 1.2],
            [True, 0, 1.1],
        ]:
            self.assertFalse(valid_order(row, 1.0))

    def test_coherent_hud_samples(self):
        rng = np.random.default_rng(7)
        for h, w in [(720, 1280), (1032, 1920), (1080, 1920)]:
            for nr, nc in [(5, 72), (7, 48)]:
                img = rng.integers(0, 256, size=(h, w, 3), dtype=np.uint8)
                x, y, rw, rh = pose_v2.ROI
                cells = pose_v2._cells(img, pose_v2.ROI, nr, nc)
                for r in range(nr):
                    for c in range(nc):
                        left, right = [int((x + rw * (c + t) / nc) * w) for t in (0.25, 0.75)]
                        top, bottom = [int((y + rh * (r + t) / nr) * h) for t in (0.25, 0.75)]
                        expected = np.median(img[top:bottom, left:right].reshape(-1, 3), axis=0)[::-1]
                        self.assertTrue(np.array_equal(cells[r, c], expected))

    def test_invalid_sensors(self):
        for reason in ["speed", "contact", "ground", "expired"]:
            obs = observation(
                speed=3.5 if reason == "speed" else 0.0, age=0.4 if reason == "expired" else 0.0
            )
            if reason == "contact":
                obs[3]["contacts"] = ["head"]
            if reason == "ground":
                obs[3]["grounded"] = False
            with self.assertRaises(RuntimeError):
                Navigator().decide(obs, 0.1, 1.0)

    @patch("roam.scene", return_value=(np.ones(6), np.zeros(6), 1.0))
    def test_obstacle_before_steering(self, _):
        nav = Navigator()
        start = observation()
        self.assertGreater(nav.decide(start, 0.1, 1.0)[0], 0)
        blocked = observation(speed=1.2)
        blocked[3]["ray_length_m"]["Front"] = 1.4
        self.assertEqual(nav.decide(blocked, 0.1, 1.1)[:2], (0, 0))
        blocked[3]["speed_m_s"] = 0.0
        f, r, _ = nav.decide(blocked, 0.1, 1.2)
        self.assertEqual(f, 0.0)
        self.assertGreater(abs(r), 0.5)
        self.assertGreater(nav.distance, 0.0)

    def test_phase_alignment_never_assumes_floor(self):
        from app.brujula.body_link import encode_value

        _, _, _, d, raw = observation()
        d["ray_length_m"]["AheadFloor"] = None
        head = "SNA_Space_AheadFloor_"
        raw[head + "Hit"] = True
        raw[head + "Ratio"] = 0.36
        raw[head + "Distance"] = 1.84
        raw[head + "Packet"] = encode_value(3, 0.356)
        self.assertTrue(transitional(d, raw, 1.83))
        self.assertFalse(transitional(d, raw, 1.58))
        d["ray_length_m"]["FrontLeft"] = 1.5
        self.assertFalse(transitional(d, raw, 1.83))
        d["ray_length_m"]["FrontLeft"] = None
        raw[head + "Hit"] = False
        self.assertFalse(transitional(d, raw, 1.83))

    @patch("roam.http.client.HTTPConnection")
    def test_graceful_server_reconnect(self, conn):
        p = object.__new__(RoamingPilot)
        p.ident = (42, 2.0, 9000)
        r = Mock(status=200, will_close=False)
        r.read.return_value = b"{}"
        conn.return_value.getresponse.return_value = r
        p.fetch_avatar()
        r.will_close = True
        p.fetch_avatar()
        self.assertEqual(conn.call_count, 1)
        self.assertIsNone(p.channel)
        p.fetch_avatar()
        self.assertEqual(conn.call_count, 2)
        r.status = 500
        with self.assertRaises(RuntimeError):
            p.fetch_avatar()

    def test_missing_floor(self):
        nav = Navigator()
        obs = observation()
        obs[3]["ray_length_m"]["Floor"] = None
        self.assertEqual(nav.decide(obs, 0.1, 0.1)[:2], (0, 0))
        with self.assertRaises(RuntimeError):
            nav.decide(obs, 0.1, 0.9)


if __name__ == "__main__":
    unittest.main()
