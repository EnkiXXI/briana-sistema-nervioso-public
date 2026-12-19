"""Offline checks. No local profile, game or network needed."""

import json
import unittest
from unittest.mock import patch
import sense
from app.brujula.body_link import encode_value


def frame(phase):
    data = {}
    for field in sense.CONTRACT.fields:
        value = 2 if field["id"] == "Contract" else 1 if field["id"] == "T5" else 0
        ratio = (value - field["min"]) / (field["max"] - field["min"])
        data[field["packet"]] = encode_value(phase, ratio)
    for key in sense.RANGES:
        prefix = "SNA_Space_" + key
        data[prefix + "_Packet"] = encode_value(phase, 0.5)
        data[prefix + "_Hit"] = True
        data[prefix + "_Ratio"] = 0.5
        data[prefix + "_Distance"] = 1.9
    return data


def response(phase, av="avtr_fixture"):
    return {
        "CONTENTS": {
            "change": {"VALUE": [av]},
            "parameters": {
                "CONTENTS": {
                    k: {"FULL_PATH": "/avatar/parameters/" + k, "VALUE": [v]}
                    for k, v in frame(phase).items()
                }
            },
        }
    }


class Tests(unittest.TestCase):
    def test_tactile_map(self):
        phase, status = sense.decode(frame(7))
        self.assertEqual(phase, 7)
        self.assertEqual(status["contacts"], ["hand_left"])
        self.assertFalse(status["motor_authority"])
        self.assertFalse(status["route_verified"])

    def test_sensor_is_not_permission(self):
        for key, value in [
            ("Hit", False),
            ("Distance", -1),
            ("Ratio", 0.1),
            ("Ratio", float("nan")),
            ("Distance", float("inf")),
        ]:
            data = frame(4)
            data["SNA_Space_Front_" + key] = value
            self.assertIsNone(sense.decode(data)[1]["ray_length_m"]["Front"])

    def test_max_range_unknown(self):
        data = frame(3)
        data["SNA_Space_Front_Packet"] = encode_value(3, 1.0)
        data["SNA_Space_Front_Ratio"] = 1.0
        self.assertIsNone(sense.decode(data)[1]["ray_length_m"]["Front"])

    def test_frame_rejection(self):
        for key, val in [
            ("SNA2_T0_Packet", -1),
            ("SNA2_T0_Packet", float("nan")),
            ("SNA2_Contract_Packet", encode_value(5, 0)),
            ("SNA2_T1_Packet", encode_value(6, 0)),
            ("SNA_Space_Floor_Packet", None),
        ]:
            data = frame(5)
            data[key] = val
            with self.assertRaises(sense.Unavailable):
                sense.decode(data)

    def test_phase_wrap(self):
        sense.verify((15, 0), (0, 0.1))
        for second in [(15, 0.01), (14, 0.1), (0, 0.36), (7, 0.01), (0, -0.1)]:
            with self.assertRaises(sense.Unavailable):
                sense.verify((15, 0), second)

    def test_rebind_fails_closed(self):
        pin, _ = sense.unpack(response(1))
        cfg = dict(port=1234, profile=9, exe="test", avatar_sha256=pin)
        for avatar, next_pid, error in [
            ("avtr_other", 1, "avatar_changed"),
            ("avtr_fixture", 2, "process_changed"),
            ("avtr_fixture", 1, None),
        ]:
            identities = iter([(1, 3, 4), (next_pid, 3, 4)])
            replies = iter([response(1), response(2, avatar)])

            def run():
                return sense.sample(cfg, lambda *_: next(identities), lambda *_: next(replies))

            if error:
                with self.assertRaisesRegex(sense.Unavailable, error):
                    run()
            else:
                status = run()
                self.assertTrue(status["live"])
                self.assertNotIn("avtr_", json.dumps(status))

    def test_mcp_allowlist(self):
        tools = sense.rpc("tools/list", {})["tools"]
        self.assertEqual([t["name"] for t in tools], ["sna_sense", "sna_guide"])
        with patch.object(sense, "observe") as read:
            for params in [dict(name="move"), dict(name="sna_sense", arguments={"profile": 2})]:
                with self.assertRaises(ValueError):
                    sense.rpc("tools/call", params)
            read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
