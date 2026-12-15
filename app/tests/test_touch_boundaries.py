import random
from pathlib import Path
import runpy
import cv2
import pytest
from brujula.touch import ZONES,PHRASES,TouchSense,decode,render_panel,Reaction
from brujula.touch_reflex import TouchReflex,INTIMATE,INTIMATE_FRONT,INTIMATE_REAR
from brujula.touch_context import phrase_zone

@pytest.mark.parametrize('count',[8,20,32,37])
def test_versioned_transport_never_relabels_legacy_channels(count):
 for i in range(count):
  values=tuple(n==i for n in range(count))
  frame=render_panel(values,True,1920,1080)
  ok,jpg=cv2.imencode('.jpg',frame,[cv2.IMWRITE_JPEG_QUALITY,55]);assert ok
  sample=decode(cv2.resize(cv2.imdecode(jpg,1),(960,540)),100.)
  assert sample and sample.values==values

def stream(active,live=True,control=True):
 s=TouchSense(random.Random(2));s.enabled=s.allow_turn=s.allow_reflex=True
 for j in range(38):
  t=100+j*.04
  s.feed(render_panel(tuple(z in active and j>=32 for z in ZONES),bool(j//5%2)),t,live,control)
 return s,t

@pytest.mark.parametrize('zone',sorted(INTIMATE))
def test_private_contact_generates_exact_zone_and_strong_boundary(zone):
 s,t=stream((zone,));e=s.events[-1]
 assert e.zone==zone and e.gesture=='boundary' and e.clip.startswith('v5_'+zone)
 assert e.phrase.startswith(('¡Hey!','¡Alto!','¡Espera!','¡Basta!'))
 r=s.reflex.output(t,True);assert r is not None and not r.jump
 assert r.forward==(-.9 if zone in INTIMATE_FRONT else .8)
 if zone in INTIMATE_FRONT:assert s.axes(t,True) is None
 else:
  assert s.axes(t,True)==(0.,0.,0.)
  # Feed fresh heartbeat after the forward escape, then only yaw may occur.
  for j in range(38,48):
   t=100+j*.04;s.feed(render_panel(tuple(z==zone for z in ZONES),bool(j//5%2)),t,True,True)
  assert s.axes(t,True)[1]!=0 and s.reflex.output(t,True).forward==0
 assert s.reflex.output(e.stamp+4.01,True) is None

@pytest.mark.parametrize('zone',sorted(INTIMATE))
def test_simulation_pause_signal_and_replay_cannot_actuate(zone):
 s,t=stream((zone,),live=False);assert s.events[-1].source=='replay'
 assert s.axes(t,True) is None and s.reflex.output(t,True) is None
 s,t=stream((zone,),control=False);assert s.reflex.output(t,True) is None
 s,t=stream((zone,));assert s.reflex.output(t,False) is None
 assert s.reflex.output(t+.01,True) is None

def test_simultaneous_private_front_rear_holds_instead_of_guessing_escape():
 s,t=stream(('pelvis_front','buttock_left'))
 assert s.axes(t,True) is None
 r=s.reflex.output(t,True);assert (r.forward,r.strafe,r.jump)==(0,0,False)

def test_chest_remains_priority_and_identical_even_with_private_contact():
 s,t=stream(('chest_left','pelvis_front','buttock_right'))
 assert s.events[-1].zone=='chest_left' and s.reflex.output(t,True).forward==-.9
 assert s.axes(t,True) is None

def event(zone,t):return Reaction(zone,zone,'test','x.wav',0,t,'avatar-hud',(zone,))
def test_private_zones_share_cooldown_and_cannot_extend_retreat():
 r=TouchReflex();assert r.arm(event('pelvis_front',100),True)
 assert not r.arm(event('buttock_left',101),True)
 assert r.start==100
 assert r.arm(event('buttock_right',106.01),True)
 assert r.arm(event('chest_right',106.02),True)
 assert not r.arm(event('pelvis_front',112),True)

def test_protocol_switch_does_not_invent_held_contact():
 s,t=stream(())
 for j in range(30):
  t+=.04;s.feed(render_panel((False,)*32,bool(j//5%2)),t,True,True)
 for j in range(30):
  t+=.04;s.feed(render_panel(tuple(z=='pelvis_front' for z in ZONES),bool(j//5%2)),t,True,True)
 assert not s.events

def test_portable_phrases_cover_current_channels():
 assert len(ZONES)==37
 assert set(PHRASES)==set(ZONES)|{'multiple'}
 assert all(lines and all(lines) for lines in PHRASES.values())
