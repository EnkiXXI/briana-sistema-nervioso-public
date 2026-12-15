"""Tests for the altitude-aware aerial tour. No live OSC or video capture."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import sky
from roam_motor import valid_order


class SkyTests(unittest.TestCase):
    def test_worker_envelope(self):
        for high in (True, False):
            for tick in range(1351):
                f, r = sky.course(tick / 10, 135, 3, high)
                self.assertTrue(valid_order([f, r, 10.23], 10))
                if tick in (0, 1350):
                    self.assertEqual(f, 0)

    def test_no_travel_without_clearance(self):
        for t in (1.6, 2, 3, 10, 57, 92):
            self.assertEqual(sky.course(t, 120, 0.28)[0], 0)
            self.assertGreater(sky.course(t, 120, 1.4)[0], 0)

    def test_alternating_and_panoramic_curves(self):
        low = [sky.course(t, 122, 4)[1] for t in range(122)]
        high = [sky.course(t, 134, 10, True)[1] for t in range(134)]
        self.assertLess(min(low), 0)
        self.assertGreater(max(low), max(high))
        self.assertEqual(min(high), 0)

    def test_pulse_budget_rolls_over(self):
        with tempfile.TemporaryDirectory() as root, patch("sky.time.time", return_value=100):
            path = Path(root) / "window.json"
            self.assertTrue(sky.available(path))
            path.write_text(json.dumps([95] * sky.PULSES_PER_MIN))
            self.assertFalse(sky.available(path))
            path.write_text(json.dumps([38] + [95] * (sky.PULSES_PER_MIN - 1)))
            self.assertTrue(sky.available(path))

    def test_expired_frames_cannot_renew_axes(self):
        driver = object.__new__(sky.Stream)
        driver.p = Mock()
        driver.write = Mock()
        with patch("sky.clock", return_value=20), self.assertRaises(RuntimeError):
            driver.update(0.6, 0.5, 19.6)
        driver.write.assert_not_called()

    def test_elevated_landing_uses_ground_and_scale(self):
        flight = sky.Tour(None, None)
        flight.base = {"floor": 0.38, "scale": 1.25, "y": 1.7}
        row = {"floor": 0.38, "scale": 1.25, "y": 5, "ahead": 1.9, "ground": True, "speed": 0}
        self.assertTrue(flight.supported(row))
        for key, val in [
            ("ground", False),
            ("floor", None),
            ("floor", 0.68),
            ("ahead", 3.6),
            ("speed", 1),
            ("scale", 0.75),
        ]:
            self.assertFalse(flight.supported({**row, key: val}))

    def test_incomplete_landing_keeps_wings(self):
        flight = sky.Tour(None, None)
        flight.base = {"floor": 0.38, "scale": 1.25}
        flight.sample = Mock(return_value={"ground": False})
        flight.posture = Mock()
        with patch("sky.clock", side_effect=[0, 1, 150]), self.assertRaises(RuntimeError):
            flight.land()
        flight.posture.assert_not_called()
