"""Synthetic executor/GUI. Driver pulse tests run pure policy, never send OSC."""
import threading,time
from types import SimpleNamespace as S
import pytest
from brujula import native_body as nb
from brujula.manual import NativeControl
from brujula.control import FlightLease,TAKEOFF_SECONDS,packet_allowed
from brujula.mcp_contract import validate_call


def window():
    calls=[];remote=NativeControl()
    e=S(lock=threading.RLock(),frame_stamp=time.monotonic(),metrics={'resource_ok':True},
        native_control=remote,driver_status={'state':'ready'},enabled=False,pilot=S(mode='Automático'))
    e.pause=lambda: (remote.cancel(time.monotonic()),setattr(e,'enabled',False))
    sample=S(prepared=True,mode=3)
    e.wing_flight=S(sample=sample,fresh=lambda now:True)
    e.hand_hold=S(sample=S(prepared=True),fresh=lambda now:True)
    service=S(allow_voice_actions=True,external_voice=True,live=None,speaker=None,mic_thread=None)
    w=S(engine=e,start_pending=None,conversation=S(service=service),native_audio=S(enabled=lambda:True),
        native_body_engaged=False)
    w.companion_voice=S(pending_api=False,claim_pending=False,guard_target=lambda:calls.append('account_guard'),
        pause_body=lambda:(calls.append('pause_body'),e.pause()),command=lambda a:dict(accepted=True))
    def dispatch(name,args):
        calls.append((name,dict(args)))
        if name=='briana_view':return {'_image':'jpeg-test','frame_id':4,'width':640,'height':480,'age_s':.01,'PRIVATE':'not exported'}
        if name=='briana_act':return remote.submit(args,time.monotonic())
        return {}
    w.mcp_panel=S(cabina=S(dispatch=dispatch,native_guard=lambda args,locomotion:calls.append('frame_guard')))
    return w,calls


def test_unarmed_commands_never_reach_executor():
    w,calls=window();w.conversation.service.allow_voice_actions=False
    for kind,args in [('prepare',{}),('move',dict(request_id='x',frame_id=4,action='forward')),
                      ('flight',dict(action='takeoff',request_id='x',frame_id=4)),('companion',dict(mode='chat'))]:
        with pytest.raises(ValueError,match='permiso'):nb.dispatch(w,kind,args)
    assert not calls and not w.engine.native_control.active


@pytest.mark.parametrize('block',['voice','transition','frame','resources','account'])
def test_guard_blocks_wrong_owner_transition_stale_frame_resource_or_wrong_account(block):
    w,calls=window()
    if block=='voice':w.conversation.service.external_voice=False
    if block=='transition':w.companion_voice.claim_pending=True
    if block=='frame':w.engine.frame_stamp-=5
    if block=='resources':w.engine.metrics['resource_ok']=False
    if block=='account':
        def wrong():raise ValueError('wrong account')
        w.companion_voice.guard_target=wrong
    with pytest.raises(ValueError):nb.dispatch(w,'prepare',{})
    assert not any(isinstance(c,tuple) for c in calls)


def test_passive_view_works_without_motor_permission_and_drops_raw_fields(monkeypatch):
    w,calls=window();w.conversation.service.allow_voice_actions=False
    monkeypatch.setattr(nb,'current',lambda w:{'schema':'briana.native_embodied/1'})
    out=nb.dispatch(w,'view',{})
    assert out['_image']=='jpeg-test' and out['frame_id']==4 and 'PRIVATE' not in out
    assert not w.engine.native_control.active


def test_move_uses_existing_executor_and_does_not_change_audio_owner():
    w,calls=window();args=dict(request_id='move-1',frame_id=4,action='turn_left',seconds=.2)
    out=nb.dispatch(w,'move',args)
    assert out['state']=='accepted' and out['effect_verified'] is False
    assert ('briana_act',args) in calls and w.native_body_engaged
    assert w.conversation.service.external_voice and w.native_audio.enabled()


def test_request_replay_is_not_another_move():
    w,calls=window();args=dict(request_id='move-1',frame_id=4,action='turn_left',seconds=.2)
    one=nb.dispatch(w,'move',args);two=nb.dispatch(w,'move',args)
    assert one['accepted_at']==two['accepted_at'] and len(w.engine.native_control.receipts)==1


def test_new_body_vocabulary_rejects_raw_axes_permissions_audio_and_long_turn():
    w,calls=window()
    for kind,args in [('move',dict(action='pad',request_id='x',frame_id=4)),
                      ('move',dict(action='forward',request_id='x',frame_id=4,permission=True)),
                      ('prepare',dict(audio=True)),('flight',dict(action='takeoff',takeoff='hand'))]:
        with pytest.raises(ValueError):nb.dispatch(w,kind,args)
    assert not calls
    with pytest.raises(ValueError):nb.dispatch(w,'move',dict(action='turn_left',request_id='x',frame_id=4,seconds=10))


@pytest.mark.parametrize('bad',['wing_stale','grip_stale','wing_unprepared','grip_unprepared','wrong_mode'])
def test_full_takeoff_refuses_missing_real_preparation(bad):
    w,calls=window()
    if bad=='wing_stale':w.engine.wing_flight.fresh=lambda now:False
    if bad=='grip_stale':w.engine.hand_hold.fresh=lambda now:False
    if bad=='wing_unprepared':w.engine.wing_flight.sample.prepared=False
    if bad=='grip_unprepared':w.engine.hand_hold.sample.prepared=False
    if bad=='wrong_mode':w.engine.wing_flight.sample.mode=1
    with pytest.raises(ValueError,match='preparado'):nb.dispatch(w,'flight',dict(action='takeoff',request_id='flight-1',frame_id=4))
    assert not w.engine.native_control.active


def test_voice_takeoff_reuses_learned_train_and_replay_never_restarts():
    w,calls=window();args=dict(action='takeoff',request_id='flight-1',frame_id=4)
    one=nb.dispatch(w,'flight',args);two=nb.dispatch(w,'flight',args)
    row=w.engine.native_control.receipts['flight-1'];cmd=row['command']
    assert cmd['takeoff']=='voice' and not cmd['hand_takeoff'] and cmd['seconds']==TAKEOFF_SECONDS==28
    assert one['pulses_max']==70 and two['replayed_receipt'] and len(w.engine.native_control.receipts)==1
    assert not one['effect_verified']
    # Pure driver policy: exactly the same 70-pulse cap as the learned hand path.
    start=row['accepted_at'];lease=FlightLease()
    p=dict(cmd,stamp=start,manual_id='flight-1',manual_started=start,manual_until=start+28)
    assert packet_allowed(p,start+.01,True,True,.01,.01)
    for tick in range(1401):
        now=start+tick*.02
        lease.tick(dict(p,stamp=now),True,now)
    assert lease.pulses==70 and not lease.tick(dict(p,stamp=start+29),True,start+29)
    assert not lease.tick(dict(p,stamp=start+29,manual_until=start+40),True,start+29)


def test_raw_motor_schema_cannot_forge_long_flight_cause():
    with pytest.raises(ValueError):validate_call('briana_act',dict(action='ascend',request_id='x',frame_id=1,seconds=28,takeoff='voice'))


def test_permission_withdrawal_and_stop_cancel_body_without_changing_maple():
    w,calls=window();nb.dispatch(w,'flight',dict(action='takeoff',request_id='flight-1',frame_id=4))
    nb.permission_changed(w,False)
    assert not w.engine.native_control.active and 'pause_body' in calls
    assert w.conversation.service.external_voice
    w.conversation.service.allow_voice_actions=False
    assert nb.dispatch(w,'flight',{'action':'stop'})['accepted']
    assert nb.dispatch(w,'companion',{'mode':'pause'})['accepted']


def test_follow_requires_visual_mark_and_preserves_selected_reference():
    w,calls=window()
    with pytest.raises(ValueError,match='referencia'):nb.dispatch(w,'companion',dict(mode='follow'))
    for mode in ('follow','approach','look'):
        args=dict(mode=mode,frame_id=4,box=[50,50,100,200])
        out=nb.dispatch(w,'companion',args)
        assert out['accepted'] and ('briana_companion',args) in calls
