"""Offline regression tests for bounded steering and stale observations."""

import unittest
from unittest.mock import patch
import tempfile
import cabina
from pilot import angle, support, check_raw, bound, Path
from explore import choose
from accompany import decision
from close_in import alignment, plan
from test_sense import frame
from app.brujula.body_link import encode_value


class Navigation(unittest.TestCase):
    def setUp(self):
        self.data = dict(
            grounded=True,
            speed_m_s=0.0,
            contacts=[],
            ray_length_m=dict(
                Floor=0.379, AheadFloor=1.89, FrontLeft=None, FrontRight=None, Front=None, FrontLow=None
            ),
        )

    def test_support(self):
        self.assertIsNone(support(self.data))
        for key, value in [
            ("Floor", None),
            ("Floor", 1.3),
            ("AheadFloor", None),
            ("AheadFloor", 2.8),
            ("AheadFloor", 0.5),
            ("FrontLeft", 0.3),
            ("FrontLow", 1.6),
            ("FrontRight", 1.5),
        ]:
            changed = {**self.data, "ray_length_m": {**self.data["ray_length_m"], key: value}}
            self.assertTrue(support(changed))

    def test_ground_and_contact(self):
        for k, v in [
            ("grounded", False),
            ("grounded", None),
            ("contacts", ["head"]),
            ("speed_m_s", None),
        ]:
            self.assertTrue(support({**self.data, k: v}))

    def test_bad_ray_is_not_a_miss(self):
        raw = frame(7)
        with self.assertRaises(RuntimeError):
            check_raw(raw, self.data)
        for k in ("Front", "FrontLeft", "FrontRight", "FrontLow"):
            prefix = "SNA_Space_" + k
            raw[prefix + "_Ratio"] = 1.0
            raw[prefix + "_Hit"] = False
            raw[prefix + "_Packet"] = encode_value(7, 1.0)
        check_raw(raw, self.data)
        raw["SNA_Space_Front_Ratio"] = 0.23
        with self.assertRaises(RuntimeError):
            check_raw(raw, self.data)

    def test_turn_wrap(self):
        self.assertEqual(angle(1 - 359), 2)
        self.assertEqual(angle(359 - 1), -2)

    def test_conversation(self):
        self.assertEqual(plan((0.87, 0.97, 0.50, 0.48))[0], "arrived")
        self.assertEqual(plan((0.77, 0.47, 0.47, 0.55))[0], "forward")
        self.assertEqual(plan((0.79, 0.71, 0.40, 0.51))[0], "uncertain")
        for bad in [
            None,
            (0.30, 0.44, 0.50, 0.55),
            (0.86, 0.34, 0.50, 0.15),
            (0.92, 0.34, 0.9, 0.55),
            (0.90, float("nan"), 0.5, 0.55),
            (0.82, 0.15, 0.50, 0.61),
        ]:
            self.assertIsNone(alignment(bad))
            self.assertNotEqual(plan(bad)[0], "forward")
        self.assertLess(alignment((0.76, 0.41, 0.38, 0.56)), 0)
        self.assertGreater(alignment((0.76, 0.41, 0.62, 0.56)), 0)
        self.assertEqual(alignment((0.76, 0.41, 0.51, 0.56)), 0)
        self.assertEqual(plan((0.8, 0.36, 0.50, 0.56), (0.8, 0.7, 0.50, 0.5))[0], "changed")
        self.assertEqual(plan((0.85, 0.103, 0.49, 0.615), sprint=True)[0], "forward")
        self.assertEqual(plan((0.73, 0.103, 0.49, 0.615), sprint=True)[0], "uncertain")

    def test_choose(self):
        good = dict(score=0.7, blocked=None, yaw=355.0)
        blocked = dict(score=1.0, blocked="ledge", yaw=0.0)
        self.assertEqual(choose([good, blocked], 3.0, []), good)
        with self.assertRaises(RuntimeError):
            choose([blocked], 0.0, [])

    def test_follow(self):
        self.assertEqual(decision((0.42, 0.27, 0.12, 0.33), "follow")[0], "walk")
        self.assertEqual(decision((0.42, 0.27, 0.12, 0.33), "look")[0], "hold")
        self.assertEqual(decision((0.42, 0.18, 0.12, 0.73), "follow")[0], "hold")
        self.assertEqual(decision((0.85, 0.27, 0.12, 0.33), "follow")[0], "look")
        self.assertEqual(decision((0.08, 0.27, 0.12, 0.33), "follow")[0], "look")

    def test_room_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "game.log"
            base = '[Behaviour] Joining wrld_demo:1~private(example)\n[Behaviour] Initialized PlayerAPI "Example" is local\n'
            p.write_text(base)
            self.assertTrue(bound(p, "Example"))
            with self.assertRaises(RuntimeError):
                bound(p, "Other")
            for text in (
                base.replace("~private(example)", ""),
                base + "[Behaviour] OnLeftRoom\n",
                base + "[Behaviour] Destination set: other\n",
            ):
                p.write_text(text)
                with self.assertRaises(RuntimeError):
                    bound(p, "Example")

    def test_no_implicit_action(self):
        with (
            patch.object(cabina, "read_grant", return_value=None),
            patch.object(cabina, "Pilot") as client,
        ):
            m = cabina.Session()
            for request in (
                {"action": "step", "request_id": "r", "view_id": "v"},
                {"action": "go_forever"},
                {},
            ):
                self.assertTrue(
                    m.handle("tools/call", dict(name="sna_pulse", arguments=request))["isError"]
                )
            client.assert_not_called()

    def test_receipt(self):
        with (
            patch.object(cabina, "read_grant", return_value=None),
            patch.object(cabina, "Pilot") as client,
        ):
            m = cabina.Session()
            args = dict(action="step", request_id="r1", view_id="v1")
            m.results["r1"] = (args, dict(state="observed"))
            self.assertTrue(m.run("sna_pulse", args)[0]["replayed"])
            with self.assertRaises(RuntimeError):
                m.run("sna_pulse", {**args, "action": "turn_left"})
            client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
