from brujula.targeting import Acquisition,head_seed,head_anchor
from brujula.control import Pilot,Observation,JumpLease,packet_allowed

def test_acquisition_requires_unique_temporally_stable_candidate():
    a=Acquisition();c=(300,100,90,200,.85)
    assert a.update([c],(540,960),1) is None
    assert a.update([c],(540,960),1) is None # repeated frame cannot confirm
    assert a.update([c],(540,960),1.3) is None
    assert a.update([c],(540,960),1.6)==c[:4]
    assert a.update([c,(600,100,90,200,.75)],(540,960),1.9) is None
    assert a.update([c],(540,960),2.2) is None

def test_acquisition_does_not_confirm_a_discontinuous_or_cropped_person():
    a=Acquisition();c=(300,100,90,200,.85)
    a.update([c],(540,960),1);a.update([c],(540,960),1.3)
    assert a.update([(700,100,90,200,.9)],(540,960),1.6) is None
    assert a.update([(930,100,90,200,.9)],(540,960),1.9) is None

def test_head_assist_accepts_associated_patch_rejects_drift():
    body=(100,50,160,350)
    assert head_anchor(body,head_seed(body),.95) is not None
    assert head_anchor(body,(500,50,80,80),.99) is None
    assert head_anchor(body,(140,280,80,80),.99) is None
    assert head_anchor(body,head_seed(body),.4) is None

def test_pitch_deadband_and_reversal_settling():
    p=Pilot()
    assert p.camera_axis(.04,1,0)==0
    assert 0<p.camera_axis(.06,1,.1)<=.4
    assert p.camera_axis(-.06,1,.15)==0
    assert p.camera_axis(-.06,1,.30)==0
    assert p.camera_axis(-.06,1,.36)<0
    assert p.camera_axis(.06,0,1)>.55

def test_small_yaw_correction_waits_for_feedback_without_stopping_forward():
    p=Pilot()
    a=p.tick(running_obs(10,ex=.06),10)
    assert a[0]>0 and a[1]>=.65
    a=p.tick(running_obs(10.08,ex=.06),10.08)
    assert a[0]>0 and a[1]==0
    a=p.tick(running_obs(10.23,ex=.06),10.23)
    assert a[0]>0 and a[1]>=.65

def running_obs(t,ex=0,score=.99):
    return Observation((430+960*ex,225,100,90),score,t,960,540,(.5,.5))

def test_random_jumps_only_after_sustained_running_and_cancel_immediately():
    p=Pilot();p._random.seed(7);starts=[];previous=False
    for i in range(1600):
        t=i*.025;p.tick(running_obs(t),t)
        if p.jump and not previous:starts.append(t)
        previous=p.jump
    assert len(starts)>=3 and starts[0]>=6
    assert all(6<=b-a<=11.1 for a,b in zip(starts,starts[1:]))
    p._jump_until=100;p.jump=True
    p.tick(running_obs(40),40,False);assert not p.jump
    p.reset();p.mode='Mirar'
    for t in range(20):p.tick(running_obs(t),t);assert not p.jump

def test_no_jump_after_occlusion_or_during_large_turn():
    p=Pilot();p._next_jump=0;p._run_since=0
    p.tick(running_obs(10,ex=.24),10);assert not p.jump
    p.tick(running_obs(11,score=.1),11);assert not p.jump and p._next_jump is None

def test_driver_jump_expires_even_if_producer_keeps_renewing():
    g=JumpLease();assert g.tick(True,True,10)
    assert not g.tick(True,True,10.16)
    assert not g.tick(True,True,16) # held does not repeat
    g.tick(False,True,16.1);assert g.tick(True,True,16.2)
    assert not g.tick(True,False,16.21)
    assert not g.tick(True,True,16.22) # cooldown survives focus loss
    assert not packet_allowed(dict(stamp=10,axes=[0,0,0],jump=1),10,True,True,.1,.1)
