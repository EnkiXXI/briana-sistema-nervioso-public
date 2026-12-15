import math
import pytest
from brujula.control import Pilot,Observation,packet_allowed

def obs(now=10,x=400,y=150,w=160,h=180,score=.9):return Observation((x,y,w,h),score,now,960,540)

def test_stale_observation_cannot_walk():
    p=Pilot();assert p.tick(obs(),10)[0]>0
    assert p.tick(obs(),10.5)[0]==0

def test_occlusion_cancels_walk_immediately():
    p=Pilot();p.tick(obs(x=500),10)
    assert p.tick(obs(now=10.03,x=500,score=.1),10.03)[0]==0
    assert p.tick(None,11)==(0,0,0)

def test_arrival_hysteresis_prevents_micropulses():
    p=Pilot();p.target_height=.4
    for i,h in enumerate([216,214,210,213,209,211,213]):
        axes=p.tick(obs(now=10+i*.05,h=h),10+i*.05)
        assert axes[0]==0
    assert p.tick(obs(now=11,h=160),11)[0]>0

def test_approach_finishes_until_explicit_restart():
    p=Pilot();p.mode='Acercarse';p.target_height=.3
    assert p.tick(obs(),10)[0]==0;assert p.finished
    axes=p.tick(obs(now=11,h=50,x=650),11)
    assert axes[0]==0 and axes[1]>p.camera_floor
    p.reset();assert not p.finished

def test_dead_zone_compensation_and_camera_stop():
    p=Pilot();p.mode='Mirar'
    o=Observation((440,240,100,60),.99,10,960,540,(.5,.5))
    # 10 px is inside the entry deadband, 30 px must cross stick dead zone.
    assert p.tick(o,10)==(0,0,0)
    o.box=(460,240,100,60);o.stamp=10.025
    assert p.tick(o,10.025)[1]>.22
    o.box=(430,240,100,60);o.stamp=10.05
    assert p.tick(o,10.05)==(0,0,0)

def test_run_far_walk_near_stop_arrival():
    p=Pilot();p.target_height=.5
    for i in range(25):a=p.tick(obs(now=10+i*.025,h=90),10+i*.025)
    assert p.running and a[0]==1.
    a=p.tick(obs(now=11,h=205),11)
    assert not p.running and .30<=a[0]<=p.speed
    a=p.tick(obs(now=11.025,h=270),11.025)
    assert a[0]==0 and not p.running

def test_run_hysteresis_and_opt_out():
    p=Pilot();p.target_height=.5
    for h in (100,160,175):p.tick(obs(h=h),10);assert p.running
    p.tick(obs(h=195),10);assert not p.running
    p.tick(obs(h=160),10);assert not p.running
    p.auto_run=False;p.tick(obs(h=80),10);assert not p.running

def test_moderate_lateral_target_turns_while_walking():
    p=Pilot();a=p.tick(obs(x=600,h=80),10)
    assert a[0]>0 and a[1]>.55 and a[2]==0 and p.running

def test_extreme_visible_lateral_target_turns_while_running():
    p=Pilot();a=p.tick(obs(x=790,h=80),10)
    assert a[0]>0 and a[1]>.55 and p.running

def test_close_lateral_target_still_looks():
    p=Pilot();a=p.tick(obs(x=650,h=280),10)
    assert p.arrived and a[0]==0 and a[1]>.22

def test_low_confidence_or_aged_observation_never_runs():
    for o in (obs(h=70,score=.5),obs(now=9.75,h=70)):
        p=Pilot();p.tick(o,10);assert not p.running

def test_full_forward_lease_allowed_but_camera_bounded():
    assert packet_allowed(dict(stamp=10,axes=[1.,.65,-.65]),10,True,True,.1,.1)
    assert packet_allowed(dict(stamp=10,axes=[0.,.90,0.]),10,True,True,.1,.1)
    assert not packet_allowed(dict(stamp=10,axes=[0.,1.01,0.]),10,True,True,.1,.1)
    assert not packet_allowed(dict(stamp=10,axes=[0.,0.,.66]),10,True,True,.1,.1)

def test_look_never_walks():
    p=Pilot();p.mode='Mirar'
    for x in (0,200,400,700):assert p.tick(obs(x=x),10)[0]==0

def test_nan_and_future_inputs_neutral():
    p=Pilot();assert p.tick(obs(score=float('nan')),10)==(0,0,0)
    assert p.tick(obs(now=11),10)==(0,0,0)

def test_pause_cancels_all_axes():
    p=Pilot();p.tick(obs(x=600),10)
    assert p.tick(obs(x=600),10.02,False)==(0,0,0)

@pytest.mark.parametrize('field,value',[('focused',False),('isolated',False),('evidence_age',.41),('ui_age',.8)])
def test_driver_gate(field,value):
    args=dict(now=10,focused=True,isolated=True,evidence_age=.1,ui_age=.1);args[field]=value
    assert not packet_allowed(dict(stamp=9.95,axes=[.2,.1,0]),**args)

@pytest.mark.parametrize('packet',[{},dict(stamp=11,axes=[.1,0,0]),dict(stamp=9,axes=[.1,0,0]),
    dict(stamp=10,axes=[float('nan'),0,0]),dict(stamp=10,axes=[2,0,0]),dict(stamp=10,axes=[0])])
def test_invalid_packets(packet):assert not packet_allowed(packet,10,True,True,.1,.1)

def test_valid_lease():assert packet_allowed(dict(stamp=9.9,axes=[.2,.1,-.1]),10,True,True,.1,.1)
