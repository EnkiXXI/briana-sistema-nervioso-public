import time
import numpy as np
import pytest
from brujula.automatic import AutomaticPilot
from brujula.control import Observation
from brujula.profiles import ProfileMatcher,Confirmation

def tick(p,t,obs=None,enabled=True):
    p.view_stamp=t;p.view_live=True
    return p.tick(obs,t,enabled)

def test_search_walks_in_short_leases_then_looks_again():
    p=AutomaticPilot();p.mode='Automático';p._random.seed(9)
    phases=[];walking=[];segment=0.;last=False
    for n in range(4000):
        t=100+n*.02;axes=tick(p,t);phases.append(p.search_phase)
        assert not p.jump and not p.running
        assert axes[0]<=min(.6,p.speed)
        if axes[0]:segment+=.02
        elif last:walking.append(segment);segment=0.
        last=bool(axes[0])
    assert len(walking)>3 and max(walking)<=1.53
    assert p.search_cycle>=3 and {'caminar','girar','revisar','observar'}<=set(phases)

@pytest.mark.parametrize('stop',['pause','stale','not_live','contact'])
def test_search_cancelled_without_retaining_walk_lease(stop):
    p=AutomaticPilot();p.mode='Automático'
    p.search_phase='caminar';p.search_until=200;p.search_active=True
    assert tick(p,100)[0]>0
    if stop=='pause':axes=p.tick(None,100,False)
    elif stop=='stale':axes=p.tick(None,101,True)
    elif stop=='not_live':p.view_live=False;axes=p.tick(None,100,True)
    else:axes=p.neutral('Contacto')
    assert axes==(0.,0.,0.) and not p.search_active and not p.search_phase
    assert tick(p,102)==(0.,0.,0.) and p.search_phase=='observar'

def test_reacquisition_exits_search_and_obeys_conversation_distance():
    p=AutomaticPilot();p.mode='Automático';p.search_phase='caminar';p.search_until=200
    far=Observation((400,200,100,100),.95,100,960,540)
    tick(p,100,far)
    assert not p.search_active
    near=Observation((400,100,100,300),.95,101,960,540)
    assert tick(p,101,near)[0]==0

def test_other_modes_do_not_roam_without_target():
    p=AutomaticPilot()
    for mode in ['Seguir','Mirar','Conversar','Huir · experimental','Perseguir · juego']:
        p.mode=mode
        assert tick(p,100)==(0.,0.,0.) and not p.search_active

def test_candidate_confirmation_pauses_search_but_cannot_hold_forever():
    p=AutomaticPilot();p.mode='Automático'
    p.search_phase='caminar';p.search_until=200
    p.examine_candidate(100)
    assert tick(p,100)==(0.,0.,0.)
    p.examine_candidate(101)
    assert p.candidate_until==101.9
    tick(p,102)
    assert p.search_phase=='girar'

def test_session_reference_reacquires_only_selected_visual_and_requires_three_frames():
    rng=np.random.default_rng(2);crop=rng.integers(0,255,(80,60,3),dtype=np.uint8)
    frame=np.zeros((300,500,3),np.uint8);frame[20:100,30:90]=crop
    matcher=ProfileMatcher.from_frame(frame,(30,20,60,80),.48)
    new=np.zeros_like(frame);new[150:230,250:310]=crop
    match=matcher.find(new)
    assert match is not None and abs(match.box[0]-250)<2
    c=Confirmation()
    assert c.update(match,1) is None and c.update(match,2) is None
    assert c.update(match,2) is None and c.update(match,3) is match
    assert matcher.find(np.zeros_like(frame)) is None
    new[20:100,30:90]=crop
    assert matcher.find(new) is None  # ambiguous identical people do not change lock

def test_live_body_updates_latest_only_without_audio_reconfiguration():
    from brujula.realtime import LiveSession
    from brujula.providers import Config
    s=LiveSession(Config(),'identity',lambda *a:None,lambda *a:None);events=[]
    s.send=events.append;s.connected=True
    s.queue_body('old');s.queue_body('current');s.flush_body()
    assert events==[{'type':'session.update','session':{'instructions':'identity\ncurrent'}}]
    s.queue_body('next');s.flush_body();assert len(events)==1
    s.body_sent_at=0;s.flush_body();assert events[-1]['session']['instructions'].endswith('next')
    assert s.mic is None and not s.response_active

def test_body_drops_stale_contact_and_never_claims_actor():
    from brujula.embodiment import body_context
    text=body_context({'touch_fresh':False,'touch_values':[True]*20,'source_type':'gfn'})
    assert '"zonas_activas": []' in text and 'no identificado' in text

def test_extended_back_turn_requires_live_marker_throughout():
    from brujula.touch import TouchSense,render_panel
    s=TouchSense();s.enabled=s.allow_turn=True;began=None
    for n in range(90):
        t=100+n*.04;values=tuple(i==3 and n>=30 for i in range(20))
        s.feed(render_panel(values,bool(n//4%2)),t,True,True)
        if s.events and began is None:began=s.events[-1].stamp
        if began and .8<t-began<1.4:assert s.axes(t,True)==(0.,-.65,0.)
    assert s.axes(t,True) is None
