"""Local unit tests. No GPU, VRChat control or network needed."""

import time, unittest
from unittest.mock import Mock, patch

import numpy as np
import cabina
from reflex import Profile, Evidence, in_path
from supervisor import Supervisor, Behavior, Presence, Overload
from test_trials import observation


def strong():
    eyes = Mock()
    eyes.benchmark.return_value = 26
    return eyes


def local(_="auto"):
    return Profile("auto", strong, lambda: (6000, 5000))


class Adaptive(unittest.TestCase):
    def test_forced_codex_skips_hardware(self):
        fail = Mock(side_effect=AssertionError)
        self.assertEqual(Profile("codex", fail, fail).info["mode"], "codex")
        fail.assert_not_called()

    def test_local_cli(self):
        import mission

        with self.assertRaises(RuntimeError):
            mission.run("explore", 10, "auto", False)
        with self.assertRaises(RuntimeError):
            mission.run("excursion", 5, "auto", True)
        self.assertEqual(mission.run("observe", 10, "codex", False)["next"], "sna_view")

    def test_wait_limit(self):
        supervisor = Supervisor("codex")
        for wait in (-1, 21, True):
            with self.assertRaises(RuntimeError):
                supervisor.wait(wait)
        self.assertFalse(supervisor.wait(0)["active"])

    def test_resource_floor(self):
        for ram, vram in [(1024, 8192), (4096, 512), (8000, None)]:
            factory = Mock(side_effect=AssertionError)
            self.assertEqual(Profile("auto", factory, lambda: (ram, vram)).info["mode"], "codex")
            self.assertEqual(Profile("local", factory, lambda: (ram, vram)).info["mode"], "hold")
            factory.assert_not_called()

    def test_inference_failure(self):
        probe = lambda: (9000, 8000)
        for budget in (80.0, float("nan"), 0):
            eyes = strong()
            eyes.benchmark.return_value = budget
            self.assertEqual(Profile("auto", lambda: eyes, probe).info["mode"], "codex")
        self.assertEqual(Profile("auto", Mock(side_effect=ImportError), probe).info["mode"], "codex")
        self.assertEqual(local().info["mode"], "local")

    def test_central_and_peripheral(self):
        self.assertFalse(in_path((347, 232, 23, 45, 0.37)))
        self.assertTrue(in_path((425, 260, 75, 80, 0.45)))
        self.assertFalse(in_path((453, 230, 20, 56, 0.71)))
        self.assertTrue(in_path((120, 150, 150, 190, 0.72)))

    def test_presence_expiry(self):
        monitor = object.__new__(Presence)
        monitor.failed = False
        monitor.latest = (time.monotonic() - 0.22, Evidence(0, "empty"), 20.0)
        self.assertIsNone(monitor.read())
        monitor.failed = True
        with self.assertRaises(Overload):
            monitor.read()

    def test_stale_or_present_never_moves(self):
        for sample in (None, (time.monotonic(), Evidence(1, "presence"), 22.0)):
            ctrl = Behavior("explore", strong())
            ctrl.monitor = Mock(brake_until=-1)
            ctrl.monitor.read.return_value = sample
            obs = observation()
            with patch("roam.scene", return_value=(np.ones(6), np.zeros(6), 1.0)):
                self.assertEqual(ctrl.decide(obs, 0.1, 1.0)[:2], (0, 0))

    def test_lock_loss_stops_before_reacquiring(self):
        ctrl = Behavior("follow", strong())
        e = Evidence(1, "reference", (0.42, 0.25, 0.16, 0.34), 0.93)
        self.assertEqual(ctrl.follow(e, 0.6, 0.0)[:2], (0, 0))
        self.assertGreater(ctrl.follow(e, 0.7, 0.0)[0], 0)
        for sample in (Evidence(0, "empty"), Evidence(2, "multiple"), Evidence(1, "unmatched")):
            self.assertEqual(ctrl.follow(sample, 0.8, 0.5)[:2], (0, 0))
            self.assertEqual(ctrl.follow(e, 0.9, 0)[:2], (0, 0))
        with self.assertRaises(RuntimeError):
            ctrl.follow(Evidence(0, "empty"), 8, 0)

    def test_look_only(self):
        ctrl = Behavior("look", strong())
        for x in [0.44, 0.44, 0.28, 0.28]:
            f, r, _ = ctrl.follow(
                Evidence(1, "reference", (x, 0.22, 0.12, 0.34)), time.perf_counter(), 0
            )
            self.assertEqual(f, 0)

    def test_occupants(self):
        ctrl = Behavior("follow", strong())
        with patch("supervisor.occupants", side_effect=[{"local"}, {"local", "one"}, {"local", "two"}]):
            with self.assertRaises(RuntimeError):
                ctrl.guard(Mock())
            ctrl.guard(Mock())
            with self.assertRaises(RuntimeError):
                ctrl.guard(Mock())

    def test_no_implicit_authority(self):
        s = Supervisor(factory=local)
        for grant in [None, {}, dict(autonomy=False), dict(autonomy=True, until=time.time() + 1)]:
            with self.assertRaises(RuntimeError):
                s.start("follow", 15, "a", grant, lambda: None)
        self.assertFalse(s.busy())

    def test_budget_exhaustion_stops(self):
        s = Supervisor(factory=local)

        class Pilot:
            ident = (1, 2, 3)
            room = "one"

            def status(self):
                return None, None, {"speed_m_s": 0.0}, {}

            def close(self):
                pass

        with (
            patch("supervisor.Mutex"),
            patch("supervisor.RoamingPilot", Pilot),
            patch("supervisor.live", side_effect=Overload("late")),
            patch("supervisor.stop", return_value=False),
        ):
            grant = dict(autonomy=True, room="one", binding=[1, 2, 3], until=time.time() + 60)
            s.start("explore", 10, "first", grant, lambda: None)
            s.job.join(2)
            self.assertEqual(s.status()["state"], "stopped")
            self.assertEqual(s.inspect()["mode"], "codex")
            self.assertFalse(s.start("explore", 10, "other", grant, lambda: None)["started"])

    def test_goal_idempotency(self):
        s = Supervisor(factory=local)
        grant = dict(autonomy=True, until=time.time() + 30)

        def wait(*args):
            s.cancel.wait(2)

        with patch.object(s, "_run", side_effect=wait) as work:
            s.start("observe", 5, "one", grant, lambda: None)
            self.assertTrue(s.start("observe", 5, "one", grant, lambda: None)["replayed"])
            with self.assertRaises(RuntimeError):
                s.start("explore", 5, "two", grant, lambda: None)
            with self.assertRaises(RuntimeError):
                s.start("explore", 5, "one", grant, lambda: None)
            s.halt()
            self.assertFalse(s.busy())
            work.assert_called_once()

    def test_tool_permissions(self):
        with patch.object(cabina, "read_grant", return_value=None):
            client = cabina.Session()
            self.assertFalse(client.run("sna_state", {})[0]["active"])
            with self.assertRaises(RuntimeError):
                client.run("sna_goal", dict(goal="follow", seconds=5, request_id="one"))
            self.assertFalse(client.run("sna_stop", {})[0]["active"])


class ReturnChecks(unittest.TestCase):
    def test_round_trip(self):
        from homeward import ReturnPath

        ctrl = ReturnPath(40)
        obs = observation()
        ctrl.begin(obs[0], 0.0)
        ctrl.max_range = 4.0
        pts = [np.zeros(2), np.array([0.0, 3.0])]
        blocked = (0.0, 0.56, "obstacle")
        self.assertEqual(ctrl.control(obs, pts[1], pts, 8.0, blocked), blocked)
        ok = (0.65, 0.0, "walk")
        self.assertEqual(ctrl.control(obs, pts[1], pts, 9.0, ok)[2], "turn_back")
        obs[1]["camera_yaw"] = 180.0
        self.assertEqual(ctrl.control(obs, pts[1], pts, 11.0, ok)[2], "return")
        self.assertEqual(ctrl.control(obs, np.array([0.0, 0.3]), pts, 15.0, ok)[2], "restore_heading")
        obs[1]["camera_yaw"] = 0.0
        for i in range(4):
            self.assertEqual(ctrl.control(obs, pts[0], pts, 21.0 + i * 0.1, ok)[:2], (0, 0))
        self.assertTrue(ctrl.done)
        self.assertFalse(ctrl.report["view"]["similar"])

    def test_landmark(self):
        from homeward import landmark, compare

        rng = np.random.default_rng(22)
        a = landmark(rng.integers(0, 256, (1032, 1920, 3), dtype=np.uint8))
        b = landmark(rng.integers(0, 256, (1032, 1920, 3), dtype=np.uint8))
        self.assertTrue(compare(a, a)["similar"])
        self.assertFalse(compare(a, b)["similar"])


if __name__ == "__main__":
    unittest.main()
