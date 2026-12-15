import threading,time
from types import SimpleNamespace as NS
import numpy as np
import pytest
from brujula.anonymous import AnonymousLock,people,can_acquire
from brujula.automatic import AutomaticPilot
from brujula.control import Observation

BOX=(210,60,180,220)
C=(*BOX,.9)
def frame(color=(40,70,210)):
    f=np.zeros((360,640,3),np.uint8);f[60:280,210:390]=color
    return f
def locked():
    lock=AnonymousLock();f=frame()
    for t in [10,10.41,10.82]:assert lock.acquire(f,[C],t) is None
    assert lock.acquire(f,[C],11.23)==BOX
    return lock

def test_unseen_person_acquired_after_distinct_timed_frames():
    a=AnonymousLock();f=frame()
    for _ in range(10):assert a.acquire(f,[C],10) is None
    assert a.count==1
    for t in [10.01,10.02,10.03]:assert a.acquire(f,[C],t) is None
    assert a.acquire(f,[C],10.9)==BOX
    assert a.acquire(f,[C],11.4) is None  # Cannot choose a second owner.

def test_disappearance_or_large_time_gap_restarts_confirmation():
    a=AnonymousLock();f=frame();a.acquire(f,[C],10);a.acquire(f,[],10.4)
    assert a.acquire(f,[C],11) is None and a.count==1
    a.acquire(f,[C],13);assert a.count==1

def test_two_equally_salient_people_abstain():
    a=AnonymousLock();f=frame()
    for t in np.arange(10,15,.41):
        assert a.acquire(f,[(130,60,150,220,.9),(360,60,150,220,.9)],t) is None
    assert a.reference is None and not a.pending

def test_center_foreground_wins_over_small_edge_bystander():
    a=AnonymousLock();f=frame();out=None
    for t in [10,10.41,10.82,11.23]:out=a.acquire(f,[C,(20,50,40,80,.85)],t)
    assert out==BOX

def test_malformed_small_and_nonfinite_candidates_rejected():
    assert people([(0,0,10,30,.99),(1,1,90,100,float('nan')),(1,2),(-1,1,90,200,.9),(1,1,100,200,.59)],frame().shape)==[]

def test_crossing_stops_and_original_can_return_without_reference_drift():
    a=locked();original=a.reference.copy()
    assert a.check(frame(),BOX,[C],11.4)
    assert not a.check(frame(),BOX,[C,(300,60,180,220,.9)],11.8)
    assert not a.check(frame((210,70,40)),BOX,[C],12.2)
    assert np.array_equal(original,a.reference)
    assert a.check(frame(),BOX,[C],12.6)
    assert not a.recent(frame(),BOX,13.6)

@pytest.mark.parametrize('kwargs',[{'enabled':False},{'mode':'Seguir'},{'opt_in':False},{'has_session':True},{'profile_search':True},{'strict_profile':True}])
def test_manual_session_strict_profile_and_pause_block_new_owner(kwargs):
    args=dict(enabled=True,mode='Automático',opt_in=True,has_session=False,profile_search=False,strict_profile=False)
    assert can_acquire(**args)
    args.update(kwargs);assert not can_acquire(**args)

def test_identity_hold_overrides_confident_tracker_and_search_never_walks():
    p=AutomaticPilot();p.mode='Automático';p.identity_hold_until=101;p.search_walk_allowed=False
    p.view_live=True;p.view_stamp=100
    obs=Observation((300,100,80,100),.99,100,640,360)
    assert p.tick(obs,100,True)==(0.,0.,0.)
    turns=0
    for n in range(2500):
        t=102+n*.02;p.view_stamp=t;axes=p.tick(None,t,True)
        assert axes[0]==0 and not p.jump
        turns+=bool(axes[1])
    assert turns>0

@pytest.mark.parametrize('interrupt',[None,'pause','source'])
def test_actual_engine_pipeline_acquires_without_manual_seed_and_rechecks_interrupt(tmp_path,monkeypatch,interrupt):
    from brujula import engine as m,vision
    # Run the real vision loop, without capture/control/audio threads or devices.
    monkeypatch.setattr(threading.Thread,'start',lambda self:None)
    monkeypatch.setattr(m,'ROOT',tmp_path)
    e=m.Engine();e.enabled=True;e.auto_acquire=True;e.pilot.mode='Automático';e.head_assist=False
    e.source=('video','fixture');e.frame=frame();calls=[];selections=[]
    class Tracker:
        provider='fixture';ms=0;net=None
        def __init__(self,*a,**k):self.box=None
        def select(self,f,b):self.box=b;selections.append(b)
        def update(self,f):return self.box,.95
    class Detector:
        def __init__(self,*a,**k):pass
        def detect(self,f):
            calls.append(1)
            if len(calls)==4:
                if interrupt=='pause':e.pause()
                if interrupt=='source':e.set_source(('video','replacement'))
            return [C]
    monkeypatch.setattr(vision,'Tracker',Tracker);monkeypatch.setattr(vision,'Detector',Detector)
    clock=[100.]
    monkeypatch.setattr(m.time,'monotonic',lambda:clock[0])
    class Stop:
        def is_set(self):return clock[0]>104
        def wait(self,seconds):
            clock[0]+=.41;e.frame_stamp=clock[0];e.frame_id+=1
    e.shutdown=Stop();e.frame_stamp=100.;e.vision_loop()
    assert not e.error
    if interrupt is None:
        assert e.target_origin=='anonymous' and len(selections)==1 and e.obs
        assert e.pilot.search_walk_allowed  # delayed observed search is now requested
    else:assert not selections and e.target_origin is None

