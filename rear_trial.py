"""Read-only check of one manually selected rear avatar patch."""

from pilot import Pilot, ROOT, np, cv2, time, require


def patch_score(image, model, scales):
    hits = []
    for s in scales:
        tile = cv2.resize(model, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        h, w = tile.shape
        scores = cv2.matchTemplate(image, tile, cv2.TM_CCOEFF_NORMED)
        _, score, _, (x, y) = cv2.minMaxLoc(scores)
        hits.append((round(score, 3), s, x + w / 2, y + h / 2))
        scores[max(0, y - h // 2) : y + h // 2, max(0, x - w) : x + w] = 0
        hits.append((float(scores.max()), s, 0, 0))
    best = max(hits)
    if any(best[0] - r[0] < 0.06 and abs(best[2] - r[2]) > 35 for r in hits):
        return 0.0, 0.0, 0.0, 0.0
    return best


class Rear:
    def __init__(self):
        with np.load(ROOT / "back.local.npz", allow_pickle=False) as data:
            self.model = cv2.cvtColor(data["crown"], cv2.COLOR_BGR2GRAY)

    def estimate(self, im, prior=1.0):
        require(im.shape[:2] == (1032, 1920), "unexpected frame size")
        g = cv2.cvtColor(cv2.resize(im, (960, 516), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        roi = g[115:433, 125:835]
        scales = np.geomspace(max(0.45, prior * 0.72), min(2.35, prior * 1.38), 13) / 2
        score, s, x, y = patch_score(roi, self.model, scales)
        if score < 0.68:
            return None
        return score, round(float(2 * s), 3), round((x + 125) / 960, 3), round((y + 115) / 516, 3)


def watch(seconds):
    p = Pilot()
    try:
        model = Rear()
        prior = 1.0
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            im, po, ts, d, _ = p.observe()
            hit = model.estimate(im, prior)
            if hit:
                prior = hit[1]
            print(round(end - time.monotonic(), 2), hit, round(time.monotonic() - ts, 3), flush=True)
    finally:
        p.close()


if __name__ == "__main__":
    import sys

    watch(min(120, max(1, int(sys.argv[1]))))
