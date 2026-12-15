"""Offline regression scenarios. Never open the live client, devices or sockets."""

import io
import json
import struct
import tempfile
from pathlib import Path
from unittest.mock import MagicMock
import motor
import unittest
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

import cabina
import close_in
import escort
import voice_link
from calibrate import crop
from rear_trial import patch_score
from test_sense import frame
from app.brujula.body_link import encode_value


def observation(speed=0.0, contacts=(), age=0.0):
    params = frame(3)
    for name in ("Front", "FrontLeft", "FrontRight", "FrontLow"):
        prefix = "SNA_Space_" + name
        params[prefix + "_Ratio"] = 1
        params[prefix + "_Hit"] = False
        params[prefix + "_Packet"] = encode_value(3, 1.0)
    body = dict(
        grounded=True,
        contacts=contacts,
        speed_m_s=speed,
        ray_length_m=dict(
            Front=None, FrontLeft=None, FrontRight=None, FrontLow=None, Floor=0.37, AheadFloor=1.89
        ),
    )
    img = np.zeros((1032, 1920, 3), dtype=np.uint8)
    return img, dict(pitch=8.0, camera_yaw=4.0, body_yaw=4.0), time.monotonic() - age, body, params


def fake_pilot():
    p = Mock(port=9999)
    p.worker.stdout = io.StringIO("released\n")
    return p


class TrialTests(unittest.TestCase):
    def test_arbitrary_capture(self):
        image = observation()[0]
        for region in [(-1, 0, 344, 396), (100, 100, 2, 2), (0, 0, 344, 396), (1800, 520, 344, 396)]:
            with self.assertRaises(ValueError):
                crop(image, region, False)
        image[200:400, 200:400] = 255
        self.assertEqual(crop(image, (100, 100, 344, 396), False).shape, (396, 344, 3))

    def test_rear_duplicates(self):
        rng = np.random.default_rng(83)
        marker = rng.integers(0, 255, (50, 36), dtype=np.uint8)
        image = np.zeros((220, 320), np.uint8)
        image[50:100, 60:96] = marker
        self.assertGreater(patch_score(image, marker, [1.0])[0], 0.98)
        image[50:100, 220:256] = marker
        self.assertEqual(patch_score(image, marker, [1.0])[0], 0.0)

    def test_rear_hysteresis(self):
        rule = escort.Escort()

        def see(t, size, center=0.50):
            return rule.decide((0.90, size, center, 0.5), t, t + 0.02)[0]

        actions = [see(1 + i / 10, s) for i, s in enumerate([0.71, 0.71, 0.73, 0.84, 0.96, 0.87, 0.78])]
        self.assertEqual(actions, ["confirm", "confirm", "walk", "walk", "hold", "hold", "walk"])
        self.assertEqual(see(1.8, 0.72, 0.66), "discontinuity")
        self.assertEqual(see(1.9, 0.73, 0.66), "confirm")
        self.assertEqual(see(2.0, 0.73, 0.66), "confirm")
        self.assertEqual(see(2.1, 0.73, 0.66), "turn")

    def test_rear_bad_samples(self):
        for row, t, now in [
            (None, 1.0, 1.0),
            ((0.87, 0.70, 0.5, 0.5), 0.0, 0.4),
            ((0.99, 0.4, 0.5, 0.5), 1.0, 1.0),
            ((0.91, 0.7, float("nan"), 0.5), 1.0, 1.0),
            ((0.6, 0.7, 0.5, 0.5), 1.0, 1.0),
        ]:
            rule = escort.Escort()
            for n in range(3):
                rule.decide((0.92, 0.68, 0.5, 0.5), 0.1 * n, 0.1 * n + 0.01)
            self.assertTrue(rule.moving)
            self.assertEqual(rule.decide(row, t, now)[1], 0.0)
            self.assertFalse(rule.moving)

    def test_no_grant_for_approach(self):
        with (
            patch.object(cabina, "read_grant", return_value=dict(until=time.time() + 60)),
            patch.object(cabina, "Pilot") as p,
        ):
            session = cabina.Session()
            with self.assertRaisesRegex(RuntimeError, "not enabled"):
                session.run("sna_pulse", dict(action="approach", request_id="test", view_id="v"))
            p.assert_not_called()

    def test_stop_on_stale_frame(self):
        p = fake_pilot()
        p.observe.side_effect = lambda: observation(age=0.5)
        model = Mock()
        model.estimate.return_value = (0.93, 0.44, 0.5, 0.55)
        with patch.object(close_in, "unique", return_value=9999):
            r = close_in.continuous(p, model)
        self.assertFalse(r["started"])
        p.command.assert_not_called()

    def test_obstacle_or_contact_neutral(self):
        for cause in ("contact", "ledge", "obstacle", "grounded"):
            p = fake_pilot()

            def read():
                obs = observation()
                if p.observe.call_count == 3:
                    if cause == "contact":
                        obs[3]["contacts"] = ["hand_right"]
                    if cause == "ledge":
                        obs[3]["ray_length_m"]["AheadFloor"] = None
                    if cause == "obstacle":
                        obs[3]["ray_length_m"]["FrontLeft"] = 0.8
                    if cause == "grounded":
                        obs[3]["grounded"] = False
                return obs

            p.observe.side_effect = read
            model = Mock()
            model.estimate.return_value = (0.86, 0.38, 0.5, 0.56)
            with patch.object(close_in, "unique", return_value=9999), self.assertRaises(RuntimeError):
                close_in.continuous(p, model)
            self.assertEqual(p.command.call_count, 2)
            self.assertEqual(p.command.call_args.args, ("stop",))

    def test_run_then_walk_then_stop(self):
        p = fake_pilot()
        p.observe.side_effect = lambda: observation()
        model = Mock()
        scales = [0.18, 0.18, 0.21, 0.27, 0.32, 0.42, 0.55, 0.71, 0.83, 0.90, 0.99]
        model.estimate.side_effect = [(0.89, s, 0.5, 0.63 - 0.165 * s) for s in scales]
        with patch.object(close_in, "unique", return_value=9999):
            result = close_in.continuous(p, model, True)
        issued = [c.args[0] for c in p.command.call_args_list]
        self.assertEqual(issued[0][-1], "run")
        self.assertTrue(issued[1]["run"])
        self.assertFalse(issued[-2]["run"])
        self.assertLess(issued[-2]["renew"], issued[1]["renew"])
        self.assertEqual(issued[-1], "stop")
        self.assertEqual(result["reason"], "arrived")

    def test_worker_neutral_on_disconnect_and_pause(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "observer.local.json").write_text(json.dumps(dict(exe="game", port=9999, profile=7)))
            proc = Mock(pid=70)
            proc.create_time.return_value = 1.0
            proc.exe.return_value = "game"
            proc.cmdline.return_value = ["--no-vr", "--profile=7", "--osc=9999:127.0.0.1:9998"]
            user = Mock()
            user.GetAsyncKeyState.return_value = 0
            row = SimpleNamespace(pid=70, laddr=SimpleNamespace(port=9999, ip="127.0.0.1"))
            for paused in (False, True):
                if paused:
                    (root / "STOP.local.flag").touch()
                sock = MagicMock()
                lines = [dict(pid=70, birth=1.0), ["Vertical", 0.74, time.monotonic() + 0.4, "run"]]
                stream = io.StringIO("\n".join(map(json.dumps, lines)) + "\n")
                with (
                    patch.object(motor, "ROOT", root),
                    patch("sys.stdin", stream),
                    patch.object(motor.psutil, "Process", return_value=proc),
                    patch.object(motor.psutil, "net_connections", return_value=[row]),
                    patch.object(motor.socket, "socket", return_value=sock),
                    patch.object(motor.C, "WinDLL", return_value=user),
                ):
                    motor.main()
                calls = [c.args[0] for c in sock.__enter__.return_value.sendto.call_args_list]
                self.assertEqual(
                    calls[-6:], [motor.packet("Vertical", 0), motor.packet("Run", 0, True)] * 3
                )
                self.assertEqual(motor.packet("Run", 1, True) in calls, not paused)
                self.assertEqual(motor.packet("Vertical", 0.95) in calls, not paused)

    def test_public_pcm_decoder(self):
        from app.external_audio import gfn_vban_bridge as pcm
        from brujula.process_loopback import ProcessLoopback

        self.assertTrue(callable(ProcessLoopback.read))
        fmt = pcm.describe_format(struct.pack("<HHIIHHH", 1, 2, 48000, 192000, 4, 16, 0))
        result = pcm.decode_stereo(struct.pack("<hh", 16384, -16384), 1, fmt, False)
        np.testing.assert_array_equal(result, [[0.5, -0.5]])

    def test_voice_com_failure_terminates_monitor(self):
        import comtypes

        with (
            patch.object(comtypes, "CoInitializeEx", side_effect=OSError("COM failure")),
            self.assertRaisesRegex(OSError, "COM failure"),
        ):
            voice_link.stream_audio(None, 0, 0, lambda: True, Mock(), 1)

    def test_rear_simulation_does_not_arm(self):
        p = fake_pilot()
        p.observe.side_effect = [observation(), observation(), observation(), observation(1.0)]
        model = Mock()
        model.estimate.return_value = (0.9, 0.68, 0.5, 0.5)
        with (
            patch.object(escort, "Pilot", return_value=p),
            patch.object(escort, "Rear", return_value=model),
            patch.object(escort, "Mutex"),
        ):
            escort.simulate(1)
        p.prepare.assert_not_called()
        p.command.assert_not_called()
        p.pulse.assert_not_called()
        p.close.assert_called_once()

    def test_mcp_approach_uses_one_view(self):
        p = fake_pilot()
        p.room = "room"
        p.ident = (42, 1.0, 8888)
        p.observe.side_effect = lambda: observation()
        grant = dict(until=time.time() + 40, approach=True, binding=list(p.ident), room=p.room)
        args = dict(action="approach", request_id="one", view_id="current")
        front = Mock()
        front.estimate.return_value = (0.91, 0.5, 0.5, 0.55)
        with (
            patch.object(cabina, "read_grant", return_value=grant),
            patch.object(cabina, "Mutex"),
            patch.object(cabina, "Pilot", return_value=p),
            patch.object(close_in, "Front", return_value=front),
            patch.object(close_in, "continuous", return_value=dict(started=True)) as move,
        ):
            session = cabina.Session()
            session.last = ("current", time.monotonic(), 4.0, p.room, p.ident)
            self.assertEqual(session.run("sna_pulse", args)[0]["state"], "observed")
            self.assertTrue(session.run("sna_pulse", args)[0]["replayed"])
            with self.assertRaisesRegex(RuntimeError, "fresh view"):
                session.run("sna_pulse", {**args, "request_id": "next"})
            move.assert_called_once_with(p, front, False, front.estimate.return_value)

    def test_voice_lifetime(self):
        with self.assertRaises(RuntimeError):
            voice_link.run(None, False)
        with self.assertRaises(RuntimeError):
            voice_link.run(None, True, wait=30, receive_only=True)
        with self.assertRaises(RuntimeError):
            voice_link.run(None, True, receive_only=False)

    def test_voice_loss_and_no_pcm_files(self):
        out = Mock()
        out.write.return_value = False
        stream = Mock()
        stream.__enter__ = Mock(return_value=out)
        stream.__exit__ = Mock(return_value=False)
        capture = Mock()

        def next_block():
            time.sleep(0.01)
            return np.arange(960, dtype="<i2").tobytes()

        capture.read.side_effect = next_block
        modules = {
            "brujula.process_loopback": SimpleNamespace(ProcessLoopback=Mock(return_value=capture))
        }
        with (
            patch.dict("sys.modules", modules),
            patch.object(voice_link.sd, "RawOutputStream", return_value=stream),
            self.assertRaisesRegex(RuntimeError, "call closed"),
        ):
            voice_link.stream_audio(
                None, 0, 0, lambda: True, Mock(side_effect=RuntimeError("call closed")), None
            )
        capture.close.assert_called_once()
        out.abort.assert_called_once()
        self.assertGreater(out.write.call_count, 4)
        block = np.frombuffer(out.write.call_args.args[0], dtype="<i2").reshape(-1, 2)
        self.assertTrue(np.array_equal(block[:, 0], block[:, 1]))


if __name__ == "__main__":
    unittest.main()
