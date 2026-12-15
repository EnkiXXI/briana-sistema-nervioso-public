"""Read-only frontal avatar scale experiment. No motion or audio recording."""

from pilot import Pilot, ROOT, cv2, np, time


class Front:
    def __init__(self):
        with np.load(ROOT / "shape.local.npz", allow_pickle=False) as source:
            self.crown = source["crown"]
        self.roll = 0
        self.models = {}
        h, w = self.crown.shape[:2]
        gray = cv2.cvtColor(self.crown, cv2.COLOR_BGR2GRAY)
        for r in (0, 16, -16):
            self.models[r] = cv2.warpAffine(
                gray,
                cv2.getRotationMatrix2D((w / 2, h / 2), r, 1),
                (w, h),
                borderMode=cv2.BORDER_REPLICATE,
            )

    def estimate(self, crop, prior=None):
        row = self._match(crop, prior, self.models[self.roll])
        if row and row[0] >= 0.68:
            return row
        if not row:
            return None
        options = [(row, self.roll)]
        for r, t in self.models.items():
            if r == self.roll:
                continue
            hit = self._match(crop, row[1], t)
            if hit and abs(hit[2] - row[2]) < 0.035:
                options.append((hit, r))
        best, r = max(options)
        if best[0] >= 0.68:
            self.roll = r
        return best

    def _match(self, crop, prior, template):
        # Only the central strip, excluding the HUD. Measure relative scale.
        f = cv2.resize(crop, (382, 358), interpolation=cv2.INTER_AREA)
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        options = []
        scales = np.r_[0.088, 0.095, 0.103, 0.112, 0.121, 0.13, np.geomspace(0.14, 1.24, 28)]
        if prior is not None:
            scales = scales[(scales >= prior * 0.79) & (scales <= prior * 1.55)]
        for s in scales:
            t = cv2.resize(template, None, fx=s * 0.5, fy=s * 0.5, interpolation=cv2.INTER_AREA)
            h, w = t.shape
            _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(g, t, cv2.TM_CCOEFF_NORMED))
            if score < 0.49 or y + h * 1.19 > g.shape[0]:
                continue

            def sample(l, r, a, b):
                return g[y + int(a * h) : y + int(b * h), max(0, x + int(l * w)) : x + int(r * w)]

            # Check contrast inside the same proposal and the garment directly below.
            chin = sample(0.39, 0.61, 0.72, 0.86).mean()
            hair = sample(0.35, 0.65, 0.33, 0.48).mean()
            torso = sample(0.26, 0.74, 1.03, 1.18).mean()
            if chin < 156 or hair > 110 or torso > 115 or chin - max(hair, torso) < 80:
                continue
            # Cross-check the inner patch when the background around horns changes.
            inside = np.s_[int(0.31 * h) : int(0.90 * h), int(0.26 * w) : int(0.74 * w)]
            center = cv2.matchTemplate(g[y : y + h, x : x + w][inside], t[inside], cv2.TM_CCOEFF_NORMED)[
                0, 0
            ]
            if score >= 0.60 and center > 0.78:
                score = 0.55 * score + 0.45 * float(center)
            options.append(
                (
                    round(score, 3),
                    round(float(s), 3),
                    round((x + w * 0.5 + 289) / 960, 3),
                    round((y + 0.625 * h + 85) / 516, 3),
                )
            )
        if not options:
            return None
        best = max(options)
        if any(best[0] - p[0] < 0.055 and abs(best[2] - p[2]) > 0.05 for p in options):
            return None
        return best


def watch(seconds):
    monitor = Front()
    p = Pilot()
    try:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            im, pose, ts, data, _ = p.observe()
            row = monitor.estimate(im[170:885, 578:1342]) if im.shape[:2] == (1032, 1920) else None
            print(round(end - time.monotonic(), 1), row, round(time.monotonic() - ts, 3), flush=True)
    finally:
        p.close()


if __name__ == "__main__":
    import sys

    watch(min(120, max(1, int(sys.argv[1]))))
