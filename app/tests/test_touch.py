import random
import cv2
import numpy as np
import pytest
from brujula.touch import TouchSense, decode, render_panel, ZONES

OFF=(False,)*8

class Stream:
    def __init__(self, live=True, control=True):
        self.sensor=TouchSense(random.Random(1));self.sensor.enabled=True
        self.sensor.allow_turn=True;self.t=100.;self.live=live;self.control=control
    def run(self, seconds, active=(), frozen=False):
        values=tuple(i in active for i in range(8))
        for _ in range(round(seconds/.04)):
            self.t+=.04
            frame=render_panel(values,False if frozen else bool(int((self.t-100)*4)%2))
            self.sensor.feed(frame,self.t,self.live,self.control)
        return self.sensor

@pytest.mark.parametrize('zone',range(8))
def test_realistic_compressed_frames_decode(zone):
    values=tuple(i==zone for i in range(8))
    frame=render_panel(values,True,1920,1080)
    ok,jpg=cv2.imencode('.jpg',frame,[cv2.IMWRITE_JPEG_QUALITY,55]);assert ok
    decoded=decode(cv2.resize(cv2.imdecode(jpg,1),(960,540)),3.)
    assert decoded and decoded.values==values and decoded.heartbeat

def test_absent_corrupt_and_bad_timestamp_abstain():
    assert decode(np.zeros((540,960,3),np.uint8),1) is None
    assert decode(render_panel(OFF),float('nan')) is None
    frame=render_panel(OFF);frame[27:45,24:60]=0
    assert decode(frame,1) is None

def test_startup_held_contact_is_not_a_new_touch():
    stream=Stream();s=stream.run(2,(3,))
    assert s.fresh(stream.t) and not s.events
    stream.run(.2);stream.run(.2,(3,))
    assert len(s.events)==1 and s.events[0].zone=='back_left'

def test_debounce_sustained_contact_and_cooldown():
    stream=Stream();s=stream.run(1)
    stream.run(.04,(1,));stream.run(.12)
    assert not s.events
    stream.run(.2,(1,));stream.run(15,(1,))
    assert len(s.events)==1
    stream.run(.2);stream.run(.2,(1,))
    assert len(s.events)==2 and s.events[0].clip!=s.events[1].clip

def test_simultaneous_contacts_are_grouped_without_directional_guess():
    stream=Stream();s=stream.run(1);stream.run(.16,(0,3,4))
    assert len(s.events)==1 and s.events[0].zones==('head','back_left','back_right')
    assert s.events[0].clip=='v5_multiple_0.wav'
    assert s.axes(stream.t,True) is None
    assert s.axes(stream.t+.3,True) is None

@pytest.mark.parametrize('live,control',[(False,True),(True,False)])
def test_replay_or_disarmed_never_turns(live,control):
    stream=Stream(live,control);s=stream.run(1);stream.run(.2,(4,))
    assert s.events and s.axes(stream.t,True) is None

def test_demo_cannot_enqueue_or_actuate():
    stream=Stream();s=stream.run(1)
    assert s.demo('back_right').source=='simulation'
    assert not s.events and s.axes(stream.t,True) is None

def test_stale_signal_focus_loss_and_frozen_marker_cancel_turn():
    stream=Stream();s=stream.run(1);stream.run(.16,(4,))
    assert s.axes(stream.t,False) is None
    assert s.axes(stream.t,True) is None
    assert not s.fresh(stream.t+.3)
    stream.run(2,(),frozen=True)
    assert not s.fresh(stream.t)
    stream.run(.3,(1,),frozen=True)
    assert len(s.events)==1

def test_source_reset_discards_pending_events_and_rearms_on_release():
    stream=Stream();s=stream.run(1);stream.run(.16,(4,));s.reset()
    assert not s.events and not s.fresh(stream.t)
    stream.run(2,(4,))
    assert not s.events

def test_local_clip_refuses_competing_voice_and_live(tmp_path,monkeypatch):
    import queue,threading,time,wave
    from types import SimpleNamespace
    from brujula import conversation as module
    c=object.__new__(module.Conversation)
    c.audio_transition=False;c.output_mode='all';c.receipts=[]
    c.lock=threading.RLock();c.closed=False;c.external_voice=False;c.config=SimpleNamespace(speak=True,output_device=7)
    c.live=None;c.busy=False;c.queue=queue.Queue();c.user_voice_stamp=-100;c.speaker=None
    c.begin=lambda:'test';records=[];c.record=lambda *args:records.append(args)
    played=[]
    class Speaker:
        def __init__(self,device):assert device==7
        def start(self):return self
        def put(self,pcm,rate):played.append((len(pcm),rate))
        def pending(self):return bool(played)
    monkeypatch.setattr(module,'Speaker',Speaker)
    monkeypatch.setattr(module,'Client',lambda *a:pytest.fail('No cloud call allowed'))
    path=tmp_path/'clip.wav'
    with wave.open(str(path),'wb') as w:
        w.setnchannels(1);w.setsampwidth(2);w.setframerate(24000);w.writeframes(bytes(4800))
    for field,value in [('busy',True),('external_voice',True),('live',object()),('user_voice_stamp',time.monotonic())]:
        old=getattr(c,field);setattr(c,field,value)
        assert not c.try_cached(path,'Hola');setattr(c,field,old)
    c.queue.put('busy');assert not c.try_cached(path,'Hola');c.queue.get()
    assert c.try_cached(path,'Hola') and played==[(4800,24000)]
    assert not c.try_cached(path,'Hola')
    assert records[0][-1]=='virtual-contact-phrase-queued'
    c.speaker.clear=lambda:played.clear()
    c.cancel_cached();assert not played and not c.cached_active
    played.append('unrelated conversation');c.cancel_cached();assert played
    played.clear();c.busy=True
    assert c.try_cached(path,'Mientras prepara respuesta',allow_thinking=True)
    assert not c.try_cached(path,'Sin solapar audio',allow_thinking=True)
    c.cancel_cached();c.user_voice_stamp=time.monotonic()
    assert not c.try_cached(path,'No interrumpir al usuario',allow_thinking=True)

def test_memory_distinguishes_observed_contact_from_simulation(tmp_path,monkeypatch):
    from brujula.conversation import Conversation
    from brujula.touch import Reaction
    c=Conversation(tmp_path,lambda *a:None)
    monkeypatch.setattr(c,'queue_summary',lambda *a:None)
    try:
        event=Reaction('back_left','Espalda izquierda','Hola','back_left_0.wav',-1,1.,'replay')
        assert not c.observe_contact(event) and c.sid is None
        from dataclasses import replace
        assert c.observe_contact(replace(event,source='avatar-hud'))
        record=c.memory.events(c.sid)[0]
        assert record['role']=='experience' and record['source']=='avatar-contact-hud'
        assert 'Persona no identificada' in record['text']
        assert 'Espalda izquierda' in c.memory.context('¿Quién me tocó?')
    finally:c.close();c.worker.join(2);c.summary_worker.join(2)

def test_brief_corrupt_frame_stops_actions_without_erasing_held_edge():
    stream=Stream();s=stream.run(1);stream.run(.16,(4,))
    count=len(s.events)
    stream.t+=.04;s.feed(None,stream.t,True,True)
    assert not s.fresh(stream.t) and s.axes(stream.t,True) is None
    assert s.transport_alive(stream.t) and not s.transport_alive(stream.t+.3)
    stream.run(.24,(4,))
    assert s.fresh(stream.t) and len(s.events)==count
    stream.run(1);stream.run(.16,(4,))
    assert len(s.events)==count+1

def test_other_zone_is_not_silenced_for_six_seconds():
    stream=Stream();s=stream.run(1);stream.run(.16,(0,));stream.run(.4)
    stream.run(.16,(4,))
    assert [e.zone for e in s.events]==['head','back_right']
    assert s.axes(stream.t,True)==(0.,.65,0.)

@pytest.mark.parametrize('mode',['Conversar','Seguir','Mirar','Acercarse','Perseguir · juego','Huir · experimental'])
def test_touch_yields_back_to_every_mode_and_never_walks_during_turn(mode):
    from brujula.touch import arbitrate
    from brujula.games import GamePilot
    stream=Stream();s=stream.run(1);stream.run(.16,(4,))
    p=GamePilot();p.mode=mode;p.caught=True
    axes,turning=arbitrate(p,s,None,stream.t,True,True,False)
    assert axes==(0.,.65,0.) and turning and not p.jump
    axes,turning=arbitrate(p,s,None,stream.t+.3,True,True,True)
    assert axes==(0.,0.,0.) and not turning and p.mode==mode and p.caught
    calls=[]
    p.tick=lambda obs,now,enabled:(calls.append(enabled) or (.1,.2,.3))
    assert arbitrate(p,s,None,stream.t+.4,True,True,False)==((.1,.2,.3),False)
    assert calls==[True]

def test_contact_voice_fifo_retry_expiry_and_pause():
    from brujula.touch import VoiceReactionQueue,Reaction
    from dataclasses import replace
    q=VoiceReactionQueue();e=Reaction('head','Cabeza','Hola','head_0.wav',0,10)
    q.offer(e)
    assert not q.tick(10,True,lambda e:False) and q.pending
    played=[]
    assert q.tick(11,True,lambda e:played.append(e.zone) or True)
    assert played==['head'] and q.pending is None
    q.offer(replace(e,stamp=12,zone='back_left'));q.offer(replace(e,stamp=13,zone='back_right'))
    assert not q.tick(14,True,lambda e:False)  # a phrase is still playing
    assert q.tick(15,True,lambda e:played.append(e.zone) or True)
    assert q.tick(16,True,lambda e:played.append(e.zone) or True)
    assert played==['head','back_left','back_right']
    q.offer(replace(e,stamp=20));assert not q.tick(33,True,lambda e:pytest.fail('expired'))
    q.offer(replace(e,stamp=25));q.tick(25,False,lambda e:pytest.fail('paused'));assert q.pending is None
    q.offer(replace(e,source='simulation'));assert q.pending is None

@pytest.mark.parametrize('zone',range(20))
def test_v2_compressed_channels_do_not_alias_old_back_channels(zone):
    values=tuple(i==zone for i in range(20))
    frame=render_panel(values,True,1920,1080)
    ok,jpg=cv2.imencode('.jpg',frame,[cv2.IMWRITE_JPEG_QUALITY,55]);assert ok
    sample=decode(cv2.resize(cv2.imdecode(jpg,1),(960,540)),3.)
    assert sample and sample.values==values

def test_version_change_requires_new_heartbeat_and_release():
    stream=Stream();s=stream.run(1)
    for i in range(30):
        stream.t+=.04
        s.feed(render_panel(tuple(n==12 for n in range(20)),bool(i//6%2)),stream.t,True,True)
    assert s.fresh(stream.t) and not s.events and s.format_count==20

def test_fifo_is_bounded_and_duplicate_contacts_do_not_replace_oldest():
    from brujula.touch import VoiceReactionQueue,Reaction
    q=VoiceReactionQueue()
    for i in range(5):q.offer(Reaction(ZONES[i],str(i),'x','x.wav',0,1))
    assert len(q.items)==3 and q.pending.zone=='head'
    q.offer(Reaction('head','head','x','x.wav',0,2))
    assert len(q.items)==3 and q.pending.stamp==1
