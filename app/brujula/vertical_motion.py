"""Measured recent vertical motion, not ground clearance or proof of flight."""
def recent_motion(rows, now):
    rows = [r for r in rows if 0 <= now-r['stamp'] <= 1.6]
    if len(rows) < 4 or now-rows[-1]['stamp'] > .4:
        return None
    first, last = rows[0], rows[-1]
    span = last['stamp']-first['stamp']
    if span < .6:
        return None
    delta = last['root_y']-first['root_y']
    speed = delta/span
    state = ('ascending' if delta > .08 and speed > .08 else
             'descending' if delta < -.08 and speed < -.08 else
             'stable_y' if max(r['root_y'] for r in rows)-min(r['root_y'] for r in rows) <= .06 else 'variable')
    return dict(state=state, delta_root_y=round(delta, 3), speed_y=round(speed, 3),
                span_s=round(span, 3), samples=len(rows), age_s=round(now-last['stamp'], 3),
                delta_camera_y=round(last['camera_y']-first['camera_y'], 3))
