import numpy as np
import pytest
from brujula.tracking_continuity import TrackContinuity,tracked_people
from brujula.anonymous import people
from test_anonymous_022 import locked,frame,BOX,C

def prepared():
    a=locked();t=TrackContinuity();t.seed(BOX,11.23);return a,t

def test_strong_current_track_does_not_expire_only_because_detector_misses():
    a,t=prepared()
    for stamp in np.arange(11.4,20.,.1):
        assert t.evaluate(a,frame(),BOX,.99,[],float(stamp))==.99
    assert t.evaluate(a,frame(),BOX,.6,[],20.1)==0
    assert not a.views

def test_moderate_tracker_still_needs_periodic_corroboration():
    a,t=prepared()
    for stamp in np.arange(11.4,13.2,.1):
        assert .35<=t.evaluate(a,frame(),BOX,.8,[],float(stamp))<.7
    assert t.evaluate(a,frame(),BOX,.8,[],13.3)==0

def test_medium_confidence_can_walk_briefly_without_promoting_to_sprint():
    a,t=prepared()
    assert t.evaluate(a,frame(),BOX,.42,[],11.4)==.42
    assert t.evaluate(a,frame(),BOX,.42,[],11.8)==.42
    assert t.evaluate(a,frame(),BOX,.42,[],12.)==0

def test_frozen_low_score_box_is_not_movement_evidence():
    a,t=prepared()
    assert t.evaluate(a,frame(),BOX,.2,[],11.4)==0
    assert t.reseed is None

def test_fresh_strong_detection_repairs_failed_tracker_explicitly():
    a,t=prepared();c=(215,60,180,220,.9)
    assert t.evaluate(a,frame(),BOX,.2,[c],11.4)==.6
    assert t.reseed==c[:4]

def test_crossing_revokes_dropout_lease_until_clear_corroboration():
    a,t=prepared()
    assert t.evaluate(a,frame(),BOX,.99,[C,(300,60,180,220,.9)],11.4)==0
    assert t.evaluate(a,frame(),BOX,.99,None,11.5)==0
    assert t.evaluate(a,frame(),BOX,.99,[C],11.6)==.99

def test_wrong_appearance_and_position_jump_stop():
    a,t=prepared()
    assert t.evaluate(a,frame((210,70,40)),BOX,.99,[C],11.4)==0
    a,t=prepared()
    assert t.evaluate(a,frame(),(450,60,180,220),.99,[],11.4)==0

@pytest.mark.parametrize('stamp',[11.23,11.,float('nan'),float('inf')])
def test_old_invalid_capture_cannot_renew_continuity(stamp):
    a,t=prepared()
    assert t.evaluate(a,frame(),BOX,.99,[C],stamp)==0
    assert t.evaluate(a,frame(),BOX,.99,None,11.4)==0

def test_known_person_shrinks_below_initial_acquisition_size():
    a,t=prepared()
    stamp=11.23
    for h in (180,145,110,85,65,48,32):
        stamp+=.2;w=max(12,round(h*.5));b=(300-w/2,100,w,h)
        f=np.zeros((360,640,3),np.uint8)
        x,y,w,h=map(int,b);b=(x,y,w,h);f[y:y+h,x:x+w]=(40,70,210)
        assert t.evaluate(a,f,b,.9,[(*b,.45)],stamp)==.9
    assert people([(*b,.45)],f.shape)==[]
    assert tracked_people([(*b,.45)],f.shape)

def test_lower_confidence_current_detection_does_not_acquire_stranger():
    a=locked();original=a.reference.copy()
    a,t=prepared()
    assert t.evaluate(a,frame(),BOX,.8,[(*BOX,.4)],11.4)==.8
    assert np.array_equal(a.reference,original)

def test_gap_never_extrapolates_walk():
    a,t=prepared()
    assert t.evaluate(a,frame(),BOX,.99,[C],13.)==0

def test_sprint_confidence_does_not_oscillate_between_detector_frames():
    a,t=prepared()
    assert t.evaluate(a,frame(),BOX,.98,[C],11.4)==.98
    for stamp in (11.45,11.5,11.6,11.7):
        assert t.evaluate(a,frame(),BOX,.98,None,stamp)==.98
    assert t.evaluate(a,frame(),BOX,.98,[],11.8)==.98

def test_strong_turn_lease_does_not_promote_mediocre_tracker_or_learn():
    a,t=prepared()
    assert t.evaluate(a,frame(),BOX,.8,[],11.4)==.69
    assert t.evaluate(a,frame(),BOX,.99,[],11.5)==.99
    assert not a.views
    assert t.evaluate(a,frame(),BOX,.2,[],11.6)==0

def test_recovery_of_small_known_person_still_needs_three_confirmations():
    a=locked();f=np.zeros((360,640,3),np.uint8)
    b=(400,180,16,32);f[180:212,400:416]=(40,70,210);c=(*b,.45)
    assert people([c],f.shape)==[]
    assert a.recover(f,[c],12.) is None
    assert a.recover(f,[c],12.4) is None
    assert a.recover(f,[c],12.8)==b

def test_single_weak_duplicate_does_not_stop_but_repeated_ambiguity_does():
    a,t=prepared();ambiguous=[C,(300,60,180,220,.4)]
    assert t.evaluate(a,frame(),BOX,.99,ambiguous,11.4)==.55
    assert not a.views
    assert t.evaluate(a,frame(),BOX,.99,ambiguous,11.8)==0
    assert t.evaluate(a,frame(),BOX,.99,None,11.9)==0
    assert t.evaluate(a,frame(),BOX,.99,[C],12.)==.99

def test_weak_ambiguity_cannot_override_failed_or_old_track():
    a,t=prepared()
    assert t.evaluate(a,frame(),BOX,.2,[C,(300,60,180,220,.4)],11.4)==0

def turning_frame(fraction):
    f=frame();x,y,w,h=BOX
    f[y:y+int(h*fraction),x:x+w]=(210,70,40)
    return f

def test_gradual_back_view_uses_adjacent_track_not_initial_palette():
    a,t=prepared();initial=a.reference.copy()
    for i in range(21):
        assert t.evaluate(a,turning_frame(i/20),BOX,.99,[C],11.4+i*.15)==.99
    assert a.similarity(turning_frame(1.),BOX)[0]<.5
    assert np.array_equal(a.reference,initial)

def test_gradual_turn_cannot_cross_people_or_renew_without_detection():
    a,t=prepared()
    for i in range(15):
        assert t.evaluate(a,turning_frame(i/20),BOX,.99,[C],11.4+i*.15)==.99
    assert t.evaluate(a,turning_frame(.75),BOX,.99,[C,(300,60,180,220,.9)],13.6)==0
    assert t.evaluate(a,turning_frame(.75),BOX,.99,None,13.7)==0
    a,t=prepared()
    for i in range(20):t.evaluate(a,turning_frame(i/20),BOX,.99,[],11.4+i*.15)
    assert t.evaluate(a,turning_frame(1.),BOX,.99,[],14.5)==0
