import numpy as np
import pytest
from brujula.wing_flight import WingFlight,WingSample,decode,ROI,SIGNATURE
from brujula.touch import ZONES
from brujula.control import FlightLease,packet_allowed

def frame(armed=False,prepared=False,mode=0,grounded=True,heartbeat=False):
    im=np.zeros((540,960,3),np.uint8);x,y,w,h=ROI
    data=[armed,prepared,bool(mode&1),bool(mode&2),grounded]+[bool(i%2) for i in range(5,16)]
    header=[heartbeat,not heartbeat,True,False,True,True,False,True]
    for r in range(3):
        for c in range(16):
            color=SIGNATURE[c][::-1] if r==0 and c<8 else np.full(3,255*int(header[c-8] if r==0 else data[c] if r==1 else not data[c]))
            im[round((y+h*r/3)*540):round((y+h*(r+1)/3)*540),round((x+w*c/16)*960):round((x+w*(c+1)/16)*960)]=color
    return im

def tick(w,t,armed=False,prepared=True,mode=3,right=False,left=False,guard=True,pilot='Automático',fresh=True,busy=False):
    w.observe(WingSample(t,bool(int(t*4)%2),armed,prepared,mode,True),t)
    values=[False]*len(ZONES);values[5]=left;values[6]=right
    return w.tick(t,guard,values,fresh,{'neutral':True,'reported_at':t},pilot,busy)

def warm(w):
    for t in np.arange(1.,2.,.025):tick(w,float(t))
    for t in np.arange(2.,2.3,.025):tick(w,float(t),armed=True)

def test_decode_all_states_and_complements():
    for mode in range(4):
        s=decode(frame(True,True,mode,False,True),1.)
        assert s==WingSample(1.,True,True,True,mode,False)
    im=frame();im[100:125,30:235]=128
    assert decode(im,1.) is None
    assert decode(np.zeros((540,960,3),np.uint8),1.) is None

def test_one_short_burst_held_hand_never_repeats():
    w=WingFlight();warm(w);packets=[]
    for t in np.arange(2.3,6.,.025):
        p=tick(w,float(t),armed=True,right=True)
        if p:packets.append(p)
    assert len({p['manual_id'] for p in packets})==1
    assert all(p['flight'] and p['manual_until']-p['manual_started']==pytest.approx(.6) for p in packets)
    assert len(packets)>10
    for t in np.arange(6.,6.19,.025):tick(w,float(t),armed=True)
    for t in np.arange(6.225,7.,.025):tick(w,float(t),armed=True,right=True)
    assert w.counter==2

@pytest.mark.parametrize('kind',['release','stop','focus','sensor','mode','busy','pause'])
def test_all_cancellations_burn_burst(kind):
    w=WingFlight();warm(w)
    for t in np.arange(2.3,2.85,.025):tick(w,float(t),armed=True,right=True)
    assert w.control.active
    args=dict(armed=True,right=True)
    if kind=='release':args['right']=False
    elif kind=='stop':args['left']=True
    elif kind=='focus':args['guard']=False
    elif kind=='sensor':args['fresh']=False
    elif kind=='mode':args['pilot']='MCP'
    elif kind=='busy':args['busy']=True
    elif kind=='pause':w.cancel(2.86)
    assert tick(w,2.875,**args) is None
    assert not w.control.active
    if kind!='release':
        for t in np.arange(2.9,4.,.025):assert tick(w,float(t),armed=True,right=True) is None

def test_starting_with_arm_or_hand_held_cannot_ascend():
    w=WingFlight()
    for t in np.arange(1.,4.,.025):assert tick(w,float(t),armed=True,right=True) is None
    assert w.counter==0

def test_preparation_is_not_ascent_and_requires_hand_release():
    w=WingFlight();warm(w)
    for t in np.arange(2.3,4.,.025):assert tick(w,float(t),armed=True) is None
    assert w.latched and w.counter==0
    assert all('subiendo' not in e.phrase for e in w.events)

def test_frozen_or_corrupt_telemetry_disarms():
    w=WingFlight();warm(w)
    w.observe(None,2.31)
    assert w.tick(2.31,True,[False]*37,True,{},'Automático') is None
    assert w.need_off and not w.latched

def test_driver_packet_passes_only_current_immutable_lease():
    w=WingFlight();warm(w);p=None
    for t in np.arange(2.3,2.85,.025):p=tick(w,float(t),armed=True,right=True)
    assert p
    p.update(stamp=float(t),jump=False)
    assert packet_allowed(p,float(t),True,True,0,0)
    lease=FlightLease();lease.tick(p,True,float(t))
    lease.tick(None,False,float(t)+.01)
    assert not lease.tick(p,True,float(t)+.02)

def test_voice_stop_exact_not_narrative_and_no_movement_start():
    from brujula.wing_flight import voice_stop
    assert voice_stop('Briana, ¡detente!')
    assert voice_stop('Detén el ascenso.')
    assert not voice_stop('No digas Briana para el vuelo')
    assert not voice_stop('para que se vean mejor las alas')
    assert not voice_stop('Briana sube')

def test_pose_loss_requires_disarm_before_any_new_burst():
    w=WingFlight();warm(w)
    for t in np.arange(2.3,2.85,.025):tick(w,float(t),armed=True,right=True)
    assert w.control.active
    assert tick(w,2.875,armed=True,right=True,prepared=False) is None
    assert not w.owns_motion and w.need_off
    for t in np.arange(2.9,4.,.025):assert tick(w,float(t),armed=True,right=True) is None
