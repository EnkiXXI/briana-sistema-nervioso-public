"""Synthetic sensors; no game, microphone, movement or model calls."""
import json
from types import SimpleNamespace as S
import pytest
from brujula.native_embodied import packet, current
from brujula.body_report import body_report


def state(now=1000.):
    return dict(timestamp=now, source_type='vrchat', movement_enabled=False,
        state='En pausa', mode='Automático', touch_fresh=True,
        touch_age_s=.02, touch_flip_age_s=.04, touch_values=[True]+[False]*30,
        target_confirmed=True, target_age_s=.02, target_name='PRIVATE_PERSON',
        flow_context=dict(schema='capture_context/1', flow_epoch='public-hash',
                          frame_bound=True, frame_fresh=True, frame_age_s=.01,transport='vrchat'),
        pose=dict(valid=True,age_s=.02,tick_age_s=.02,
                  values=dict(root_y=4.,camera_y=5.,pitch_deg=10.),
                  vertical_motion=dict(state='ascending',age_s=.02,delta_root_y=1.,speed_y=.5,span_s=2.)),
        wings=dict(fresh=True,age_s=.02,heartbeat_age_s=.04,armed=True,prepared=True,grounded=False,mode=1),
        grip=dict(fresh=True,age_s=.02,heartbeat_age_s=.04,enabled=True,left=True,right=False),
        collider_sensors=dict(Front=dict(state='hit',age_s=.02,distance_min=1.,distance_max=1.5)),
        unrelated_private='PRIVATE_REPLY', settings=dict(secret='PRIVATE_SECRET'))


def test_same_common_report_measurements_and_model_not_a_second_sensor():
    s=state();out=packet(s,now=1000.,voice_actions=False);r=out['body']
    common=body_report(dict(s,target_name='referencia visual seleccionada; identidad no confirmada'),now=1000.)
    for key in ('tacto_vigente','zonas_activas','alas','agarre','pose_medida',
                'movimiento_vertical_medido','colisionadores_medidos','percepción_integrada'):
        assert r[key]==common[key]
    assert r['en_directo'] is True
    assert out['automodelo_operativo']['sensores']['alas']=='vigente'
    assert 'controlador_apagado_y_movimiento_vertical_medido' in out['automodelo_operativo']['conflictos']
    assert not out['continuous_perception'] and out['image_attached'] is False


@pytest.mark.parametrize('change',[
    {'timestamp':970.}, {'timestamp':1001.},
    {'flow_context':dict(schema='capture_context/1',flow_epoch='public-hash',frame_bound=False,frame_fresh=True,frame_age_s=.01)},
    {'flow_context':dict(schema='capture_context/1',flow_epoch='public-hash',frame_bound=True,frame_fresh=True,frame_age_s=4.)},
])
def test_old_future_wrong_binding_or_stale_capture_is_not_live(change):
    s=state();s.update(change);out=packet(s,now=1000.)
    assert out['body']['en_directo'] is False
    assert out['body']['zonas_activas']==[]
    assert out['automodelo_operativo']['sensores']['tacto']=='sin_directo'


@pytest.mark.parametrize('change',[
    {'touch_age_s':4.}, {'touch_flip_age_s':4.}, {'touch_age_s':float('nan')},
    {'touch_age_s':-.1}, {'touch_age_s':None}])
def test_sensor_age_not_rejuvenated_by_new_report(change):
    s=state();s.update(change);out=packet(s,now=1000.)
    assert out['body']['tacto_vigente'] is False
    assert out['body']['zonas_activas']==[]
    json.dumps(out,allow_nan=False)


def test_public_projection_no_profile_names_raw_status_or_paths():
    s=state();s['state']='D:/PRIVATE_FILE';out=packet(s,now=1000.)
    text=json.dumps(out,ensure_ascii=False)
    assert 'PRIVATE_' not in text
    assert out['contact_author']=='unknown'
    assert out['body']['referencia_elegida'].startswith('referencia visual')
    assert 'settings' not in text


def test_constructing_again_expires_old_sensors_instead_of_restamping():
    s=state()
    assert packet(s,now=1000.)['body']['tacto_vigente']
    assert not packet(s,now=1000.3)['body']['tacto_vigente']
    assert 'alas' not in packet(s,now=1000.3)['body']


def test_unknown_is_not_an_invented_negative_measurement():
    out=packet({},now=1000.)
    assert out['body']['en_directo'] is False
    assert out['automodelo_operativo']['controlador_y_permisos']['controlador_habilitado']=='desconocido'
    assert out['body']['resultado_físico']=='desconocido'


def test_current_does_not_export_private_contact_history_or_act():
    calls=[]
    service=S(source='private_pc',state_provider=lambda:state(),allow_voice_actions=False,
        recent_contacts=lambda:calls.append('PRIVATE_READ') or [],
        agency_store=lambda:S(snapshot=lambda: {'ready':False}))
    result=current(S(conversation=S(service=service),engine=object()),state_factory=lambda e:state())
    assert not calls
    assert result['schema']=='briana.native_embodied/1'
    assert service.allow_voice_actions is False


def test_common_producer_does_not_call_active_manual_executor_paused(monkeypatch,tmp_path):
    import threading,time
    from brujula import engine as em
    from brujula.ui import conversation_state
    monkeypatch.setattr(threading.Thread,'start',lambda self:None)
    monkeypatch.setattr(em,'ROOT',tmp_path)
    e=em.Engine();now=time.monotonic()
    e.native_control.submit(dict(action='turn_left',request_id='test-yaw',frame_id=1,seconds=.2),now)
    e.axes=(0.,.25,0.);e.pilot.state='Control nativo MCP'
    active=conversation_state(e)
    assert active['movement_enabled'] is True and active['autonomous_enabled'] is False
    assert active['state']=='Control nativo MCP' and active['motor_command']==[0.,.25,0.]
    e.native_control.cancel(now+.3)
    stopped=conversation_state(e)
    assert stopped['movement_enabled'] is False and stopped['state']=='En pausa'
    assert stopped['motor_command']==[0.,0.,0.]
