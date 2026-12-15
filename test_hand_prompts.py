import unittest

import numpy as np

from hand_prompts import checked_button, letters, permit, recognize, result


class TestPrompts(unittest.TestCase):
    def test_lease(self):
        for s, ok in (
            ({"grab"}, "grab"),
            ({"place", "drop"}, "use"),
            ({"drop"}, "drop"),
            ({"use"}, "use"),
        ):
            self.assertTrue(permit(ok, [s] * 3))
            self.assertFalse(permit(ok, [s] * 2))
            self.assertFalse(permit(ok, [s, set(), s]))
        for a in ["grab", "drop", "use", "unknown"]:
            for s in [set(), {"blocked"}, {"grab", "drop"}, {"blocked", "use"}]:
                self.assertFalse(permit(a, [s] * 3))

    def test_stale_or_duplicated_frames(self):
        def test(times):
            return checked_button("grab", [({"grab"}, t) for t in times], 1.0)

        self.assertEqual(test([0.71, 0.84, 0.92]), "GrabRight")
        for times in (
            [0.71, 0.71, 0.92],
            [0.8, 0.75, 0.9],
            [0.9, 0.95, 1.01],
            [0.6, 0.7, 0.73],
            [0.4, 0.8, 0.9],
        ):
            self.assertIsNone(test(times))

    def test_postcondition(self):
        self.assertEqual(result("grab", [{"drop"}] * 2), "held")
        self.assertEqual(result("use", [{"blocked"}, set(), set()]), "blocked")
        self.assertEqual(result("use", [{"use"}] * 2), "use_available")
        self.assertEqual(result("drop", [set()] * 3), "unknown")
        self.assertEqual(result("grab", [{"drop"}, set()]), "unknown")

    def test_centered_drop(self):
        img = np.zeros((1032, 1920, 3), np.uint8)
        img[429:443, 1565:1578] = 255
        templates = {"single_drop": letters(img, "single_drop")}
        self.assertEqual(recognize(img, templates), {"drop"})
        self.assertEqual(
            recognize(img[34:862, 432:1904], templates, (432, 34)), {"drop"}
        )
        self.assertFalse(recognize(img * 0, templates))
        with self.assertRaises(ValueError):
            recognize(img[:360], templates)


if __name__ == "__main__":
    unittest.main()
