import pytest
from brujula.touch import Reaction,TouchSense
from brujula.touch_reflex import TouchReflex
from brujula.control import packet_allowed,JumpLease

def event(zone='abdomen',stamp=100,source='avatar-hud',zones=None):
    return Reaction(zone,zone,'test','test.wav',0,stamp,source,zones or (zone,))

@pytest.mark.parametrize('source',['simulation','replay'])
def test_non_live_sources_never_move(source):
    r=TouchReflex();assert not r.arm(event(source=source),True);assert r.output(100,True) is None

def test_opt_in_and_multiple_contacts_do_not_move():
    r=TouchReflex();assert not r.arm(event(),False)
    assert not r.arm(event(zones=('abdomen','back_left')),True)
    assert r.output(100,True) is None

def test_abdomen_has_no_invented_side_and_jump_is_released():
    r=TouchReflex();r.arm(event(),True)
    x=r.output(100.02,True);assert x.forward==x.strafe==0 and x.jump
    assert not r.output(100.12,True).jump
    assert r.output(100.19,True) is None

@pytest.mark.parametrize('zone,forward,strafe',[('back_left',.20,.22),('back_right',.20,-.22),('chest_left',-.90,0),('chest_right',-.90,0),('thigh_left',0,.22),('thigh_right',0,-.22)])
def test_steps_are_away_from_known_contact_quadrants(zone,forward,strafe):
    r=TouchReflex();assert r.arm(event(zone),True)
    x=r.output(100.02,True);assert (x.forward,x.strafe)==(forward,strafe)

def test_pause_focus_or_signal_loss_cancels_without_delayed_resume():
    r=TouchReflex();r.arm(event(),True)
    assert r.output(100.04,False) is None
    assert r.output(100.05,True) is None

def test_jump_preference_is_respected():
    r=TouchReflex();r.arm(event(),True)
    assert not r.output(100.04,True,jumps=False).jump

def test_global_cooldown_prevents_pogo_and_survives_clear():
    r=TouchReflex();r.arm(event(),True);r.clear()
    assert not r.arm(event('back_left',101),True)
    assert r.arm(event('back_left',112),True)

def test_packet_reuses_native_evidence_focus_and_isolation_guards():
    r=TouchReflex();r.arm(event('back_right'),True);x=r.output(100.03,True)
    packet={'kind':'drive','seq':1,'stamp':100.03,'axes':(x.forward,0.,0.),'strafe':x.strafe,'jump':x.jump,'lease_until':x.until}
    assert packet_allowed(packet,100.04,True,True,.03,.02)
    assert not packet_allowed(packet,100.04,False,True,.03,.02)
    assert not packet_allowed(packet,100.04,True,False,.03,.02)
    assert not packet_allowed(packet,100.30,True,True,.30,.02)

def test_expired_and_negative_timestamps_cannot_actuate():
    r=TouchReflex();r.arm(event(),True)
    assert r.output(99.9,True) is None
    r.arm(event(stamp=113),True)
    assert r.output(114,True) is None

def test_sensor_reset_clears_active_reflex():
    s=TouchSense();s.reflex.arm(event(),True);s.reset()
    assert s.reflex.output(100.01,True) is None
