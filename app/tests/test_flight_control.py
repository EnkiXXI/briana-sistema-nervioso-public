from brujula.manual import NativeControl,make_command
from brujula.control import FlightLease,JumpLease,packet_allowed
from brujula.mcp_contract import validate_call

def packet(now=10,key='a',start=10,end=12):
    return dict(stamp=now,axes=(0,0,0),flight=True,manual_id=key,manual_started=start,manual_until=end,jump=False)

def test_burst_duty_cycle_and_expiry():
    g=FlightLease();p=packet()
    assert g.tick(p,True,10.01)
    assert not g.tick(p,True,10.2)
    assert g.tick(p,True,10.42)
    assert not g.tick(p,True,12)
    assert not g.tick(p,True,13)

def test_burst_guard_loss_cannot_resume_same_request():
    g=FlightLease();p=packet()
    assert g.tick(p,True,10.01)
    assert not g.tick(p,False,10.02)
    assert not g.tick(p,True,10.42)
    assert g.tick(packet(11,'b',11,12),True,11.01)

def test_burst_deadline_cannot_be_extended():
    g=FlightLease();p=packet(end=11)
    assert g.tick(p,True,10)
    assert not g.tick(dict(p,manual_until=12),True,10.41)
    assert not g.tick(p,True,10.42)

def test_flight_packets_require_explicit_finite_lease_and_freshness():
    p=packet()
    assert packet_allowed(p,10.01,True,True,.05,.05)
    for change in ({'manual_id':None},{'manual_started':float('nan')},{'manual_until':13},{'jump':True},{'buttons':['circle']},{'flight':'yes'},{'manual_started':11}):
        assert not packet_allowed(dict(p,**change),10.01,True,True,.05,.05)
    assert not packet_allowed(p,10.01,False,True,.05,.05)
    assert not packet_allowed(p,10.01,True,False,.05,.05)
    assert not packet_allowed(p,10.01,True,True,1,.05)

def test_request_retry_and_cancel_cannot_repeat_burst():
    c=NativeControl();a=dict(request_id='flight',frame_id=1,action='ascend',seconds=1.2)
    validate_call('briana_act',a);c.submit(a,10)
    cmd=c.tick(10.02,True,{})
    assert cmd['flight'] and cmd['manual_started']==10 and cmd['manual_until']==11.2
    c.cancel(10.1)
    assert c.submit(a,20)['state']=='cancelled'
    assert c.tick(20,True,{}) is None

def test_normal_jumps_unchanged_and_flight_forward_limited():
    g=JumpLease()
    assert g.tick(True,True,10)
    assert not g.tick(False,True,10.2)
    assert not g.tick(True,True,10.4)
    g.tick(False,True,14)
    assert g.tick(True,True,15.1)
    cmd=make_command(dict(action='ascend_forward',seconds=2,strength=1))
    assert cmd['flight'] and not cmd['jump'] and cmd['axes']==(.45,0,0)
