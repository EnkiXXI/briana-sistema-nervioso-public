"""Flight control with synthetic readings, no live input."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import wings as w

BASE = {
    "y": 3,
    "cam": 4.6,
    "scale": 1.25,
    "ground": True,
    "speed": 0,
    "floor": 0.38,
    "ahead": 1.9,
    "support": None,
    "mode": 3,
    "cmd": 3,
    "pose": 123,
    "wing": True,
    "grip": True,
    "free": True,
    "pitch": 1,
    "yaw": 10,
    "alignment": 0,
    "open": True,
}


class FlightTests(unittest.TestCase):
    def test_pose_requires_body_echo_and_ceiling(self):
        self.assertTrue(w.ready(BASE))
        for key in ("free", "mode", "wing", "grip", "cmd", "pose"):
            self.assertFalse(w.ready({**BASE, key: 0}))

    def test_grounded_alone_is_not_landing(self):
        self.assertTrue(w.grounded(BASE, BASE))
        for key, value in [
            ("floor", 0.48),
            ("ahead", 2.1),
            ("ground", False),
            ("support", "stance"),
            ("speed", 0.1),
        ]:
            self.assertFalse(w.grounded({**BASE, key: value}, BASE))
        self.assertFalse(w.grounded(dict(BASE, y=4, cam=5.6), BASE))

    def test_camera_or_scale_jump(self):
        for key, value in [("scale", 1.75), ("cam", 6), ("y", 42)]:
            with self.assertRaises(RuntimeError):
                w.height({**BASE, key: value}, BASE)

    def test_no_pulses_before_feedback(self):
        ctrl = w.Hover(1, 4)
        self.assertEqual(ctrl.decide(0, 0), "lift")
        self.assertEqual(ctrl.decide(0.36, 0.01), "wait")
        with self.assertRaises(RuntimeError):
            ctrl.decide(0.5, 0.01)
        self.assertEqual(ctrl.count, 1)

    def test_expired_or_outsize_response(self):
        for t, h in [(1, 0.33), (0.46, 0.6)]:
            ctrl = w.Hover(1, 4)
            ctrl.decide(0, 0)
            with self.assertRaises(RuntimeError):
                ctrl.decide(t, h)

    def test_varying_gain_closed_loop(self):
        for target in [0.6, 0.8, 1.15, 1.35, 1.5]:
            for gain in [0.32, 0.39, 0.43]:
                ctrl = w.Hover(target, 6)
                h = 0
                cruise = []
                for tick in range(130):
                    action = ctrl.decide(tick * 0.1, h)
                    if action == "return":
                        break
                    if ctrl.hold is not None:
                        cruise.append(h)
                    h = max(0, h + gain * (action == "lift") - 0.016)
                self.assertEqual(action, "return")
                self.assertGreaterEqual(len(cruise), 59)
                self.assertLess(abs(sum(cruise) / len(cruise) - target), 0.08)
                self.assertLessEqual(ctrl.count, 12)

    def test_no_blind_glide(self):
        a = dict(BASE, y=4, cam=5.6, floor=1.38, ahead=3.32)
        self.assertTrue(w.corridor(a, BASE))
        for key, v in [
            ("open", False),
            ("pitch", 21),
            ("speed", 2.1),
            ("ahead", None),
            ("floor", None),
            ("ahead", 4),
            ("yaw", 30),
        ]:
            self.assertFalse(w.corridor({**a, key: v}, BASE))

    def test_brake_and_release_on_obstacle(self):
        a = dict(BASE, y=4, cam=5.6, floor=1.38, ahead=3.32)
        p = Mock()
        p.worker.stdout.readline.return_value = "released"
        f = w.Flight(p, None)
        f.base = BASE
        with (
            patch.object(f, "check"),
            patch.object(f, "sample", return_value=dict(a, open=False)),
            self.assertRaises(RuntimeError),
        ):
            f.glide(a)
        self.assertEqual(p.command.call_count, 2)
        p.command.assert_called_with("stop")

    def test_persistent_budget(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "test.json"
            for _ in range(w.PULSES_PER_MIN):
                w.reserve(path, 0)
            with self.assertRaises(RuntimeError):
                w.reserve(path, 59)
            w.reserve(path, 60)

    def test_throttle(self):
        self.assertLess(w.throttle(0.24, 1.8), 0.24)
        self.assertGreater(w.throttle(0.24, 1.2), 0.24)
        self.assertAlmostEqual(w.throttle(0.27, 0), 0.27)

    def test_landing_needs_five_seconds_of_unbroken_support(self):
        f = w.Flight(None, None)
        f.base = BASE

        def sample():
            i = len(f.trace)
            row = dict(BASE, t=i * 0.2, support="stance" if i == 22 else None)
            f.trace.append(row)
            return row

        with (
            patch.object(f, "sample", side_effect=sample),
            patch.object(
                f, "posture", return_value=dict(BASE, pose=0, mode=0, wing=False, grip=False)
            ) as post,
        ):
            f.land()
        self.assertGreaterEqual(f.trace[-1]["t"], 9.6)
        self.assertEqual([c.args for c in post.call_args_list], [(w.POSE, 0), (w.MODE, 1), (w.MODE, 0)])
