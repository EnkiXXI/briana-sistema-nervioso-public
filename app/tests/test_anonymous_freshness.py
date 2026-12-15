import numpy as np
import pytest
from test_anonymous_022 import locked, frame, BOX, C

def test_rejected_detection_revokes_recent_until_new_corroboration():
    lock = locked()
    assert lock.check(frame(), BOX, [C], 11.4)
    assert not lock.check(frame(), BOX, [], 11.5)
    assert not lock.recent(frame(), BOX, 11.6)
    assert lock.check(frame(), BOX, [C], 11.8)
    assert lock.recent(frame(), BOX, 11.9)

@pytest.mark.parametrize('stamp', [11.23, 11.0])
def test_duplicate_or_older_capture_cannot_corroborate(stamp):
    lock = locked()
    original = lock.reference.copy()
    assert not lock.check(frame(), BOX, [C], stamp)
    assert not lock.recent(frame(), BOX, 11.3)
    assert np.array_equal(lock.reference, original)
    assert lock.check(frame(), BOX, [C], 11.5)

def test_rejected_capture_cannot_be_replayed_to_restore_validity():
    lock = locked()
    assert not lock.check(frame(), BOX, [], 11.7)
    assert not lock.check(frame(), BOX, [C], 11.7)
    assert not lock.check(frame(), BOX, [C], 11.6)
    assert not lock.recent(frame(), BOX, 11.8)
    assert lock.check(frame(), BOX, [C], 11.9)

@pytest.mark.parametrize('stamp', [float('nan'), float('inf'), -float('inf')])
def test_invalid_capture_revokes_but_does_not_poison_clock(stamp):
    lock = locked()
    assert not lock.check(frame(), BOX, [C], stamp)
    assert not lock.recent(frame(), BOX, 11.4)
    assert lock.check(frame(), BOX, [C], 11.5)
