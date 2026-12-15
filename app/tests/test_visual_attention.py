import numpy as np
import cv2
import pytest
from brujula.attention import VisualAttention
from brujula.automatic import AutomaticPilot
from brujula.control import Observation
from brujula.anonymous import AnonymousLock
from test_anonymous_022 import frame, C, BOX


def scene(x=210):
    f=np.random.default_rng(20).integers(20,50,(360,640,3),dtype=np.uint8)
    f[100:260,x:x+50]=(100,120,240)
    return f


def test_local_moving_region_attracts_attention_but_is_not_a_person():
    a=VisualAttention();assert a.observe(scene(210),10,[]) is None
    assert a.observe(scene(220),10.15,[]) is None
    hint=a.observe(scene(230),10.30,[])
    assert hint is not None and hint.confidence==.5
    assert 'no identificado' in a.reason
    lock=AnonymousLock()
    for t in (10,10.2,10.4,10.6):assert lock.acquire(scene(),[],t) is None
    assert lock.reference is None


@pytest.mark.parametrize('kind',['static','camera','brightness','command','hud','two'])
def test_nonlocal_or_ambiguous_motion_does_not_attract(kind):
    a=VisualAttention();f=scene();results=[]
    for i in range(5):
        g=f.copy()
        if kind=='camera':g=cv2.warpAffine(f,np.float32([[1,0,5*i],[0,1,0]]),(640,360))
        if kind=='brightness':g=cv2.convertScaleAbs(f,alpha=1,beta=i*30)
        if kind=='command':g=scene(210+i*10)
        if kind=='hud':g[:28,40+i*10:90+i*10]=240
        if kind=='two':
            g=scene(210+i*10);g[100:260,450+i*10:480+i*10]=230
        results.append(a.observe(g,10+i*.15,[],moving=kind=='command'))
    assert all(r is None for r in results)


def test_low_confidence_figure_can_be_looked_at_but_not_acquired():
    a=VisualAttention();low=(*BOX,.45);lock=AnonymousLock()
    for t in (10,10.2,10.4,10.6):
        hint=a.observe(frame(),t,[low]);assert lock.acquire(frame(),[low],t) is None
    assert hint is not None and lock.reference is None
    assert a.observe(frame(),10.8,[C,(400,60,140,220,.9)]) is None
    assert a.observe(frame(),10.8,[low]) is None


@pytest.mark.parametrize('mode',['Seguir','Mirar','Control por MCP','Conversar'])
def test_attention_cannot_move_other_modes(mode):
    p=AutomaticPilot();p.mode=mode;p.view_live=True;p.view_stamp=10
    p.attention=Observation((450,60,120,200),.5,10,640,360)
    assert p.tick(None,10)==(0.,0.,0.)


def test_attention_turns_without_walking_then_confirmed_target_takes_over():
    p=AutomaticPilot();p.mode='Automático';p.view_live=True;p.view_stamp=10
    p.attention=Observation((450,60,120,200),.5,10,640,360)
    axes=p.tick(None,10)
    assert axes[0]==0 and axes[1]>0 and not p.running and not p.jump
    p.view_stamp=10.1
    obs=Observation((400,60,80,100),.95,10.1,640,360)
    assert p.tick(obs,10.1)[0]>0 and p.attention is None


@pytest.mark.parametrize('guard',['paused','stale','frozen','hold'])
def test_attention_respects_guards(guard):
    p=AutomaticPilot();p.mode='Automático';p.view_live=True;p.view_stamp=10
    p.attention=Observation((450,60,120,200),.5,10,640,360)
    if guard=='hold':p.identity_hold_until=11
    if guard=='frozen':p.view_live=False
    if guard=='stale':p.view_stamp=9
    assert p.tick(None,10,guard!='paused')==(0.,0.,0.)


def test_attention_expires_and_has_bounded_dwell():
    p=AutomaticPilot();p.mode='Automático';p.view_live=True
    for t in (10,10.4,10.8,11.2,11.6):
        p.view_stamp=t;p.attention=Observation((450,60,120,200),.5,t,640,360)
        assert p.tick(None,t)[0]==0
    p.view_stamp=12;p.attention=Observation((450,60,120,200),.5,12,640,360)
    p.tick(None,12);assert p.attention_cooldown>12
    p.view_stamp=13;p.attention=None;p.tick(None,13)
    assert p.attention_started is None


def test_four_distinct_observations_in_half_second_not_one_motion_blob():
    a=AnonymousLock();f=frame()
    for t in (10,10.17,10.34):assert a.acquire(f,[C],t) is None
    assert a.acquire(f,[C],10.51)==BOX
    b=AnonymousLock()
    for t in (10,10.01,10.02,10.03):assert b.acquire(f,[C],t) is None


def test_motion_after_own_command_settles_before_looking_again():
    a=VisualAttention();a.observe(scene(210),10,[],moving=True)
    assert a.observe(scene(220),10.15,[]) is None
    assert a.observe(scene(230),10.30,[]) is None
    # A real detector figure can still attract attention during settling.
    a.observe(frame(),10.35,[C],moving=True)
    assert a.observe(frame(),10.50,[C],moving=True) is not None


@pytest.mark.parametrize('policy',['automatic','manual','strict','paused','mcp'])
def test_engine_separates_attention_from_selection_and_permissions(tmp_path,monkeypatch,policy):
    import threading
    from brujula import engine as m,vision
    monkeypatch.setattr(threading.Thread,'start',lambda self:None)
    monkeypatch.setattr(m,'ROOT',tmp_path)
    e=m.Engine();e.enabled=policy!='paused';e.auto_acquire=True;e.pilot.mode='Automático'
    if policy=='mcp':e.pilot.mode='Control por MCP'
    e.source=('video','fixture');e.frame=frame();clock=[100.];samples=[]
    if policy=='manual':e.pending_box=BOX;e.target_origin='manual'
    if policy=='strict':e.profile_search=True
    class Tracker:
        provider='fixture';ms=0;net=None
        def __init__(self,*a,**k):self.box=None
        def select(self,f,b):self.box=b
        def update(self,f):return self.box,.95
    class Detector:
        def __init__(self,*a,**k):pass
        def detect(self,f):return [(*BOX,.45)]
    monkeypatch.setattr(vision,'Tracker',Tracker);monkeypatch.setattr(vision,'Detector',Detector)
    monkeypatch.setattr(m.time,'monotonic',lambda:clock[0])
    class Stop:
        def is_set(self):return clock[0]>101
        def wait(self,s):
            samples.append((e.pilot.attention,e.obs))
            clock[0]+=.13;e.frame_stamp=clock[0];e.frame_id+=1
    e.shutdown=Stop();e.frame_stamp=100;e.vision_loop()
    assert not e.error
    if policy=='automatic':
        assert any(h for h,o in samples) and all(o is None for h,o in samples)
        assert e.target_origin is None
    else:assert all(h is None for h,o in samples)
