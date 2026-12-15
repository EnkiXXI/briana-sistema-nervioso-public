"""Own DS4 subprocess. Independent of UI/model hangs. Leases expire to neutral."""
import time,sys,threading,json
from pathlib import Path
from .control import packet_allowed,JumpLease,FlightLease,TravelLease


def apply_buttons(pad,vg,buttons,dpad):
    names={'circle':'CIRCLE','square':'SQUARE','triangle':'TRIANGLE',
           'l1':'SHOULDER_LEFT','r1':'SHOULDER_RIGHT','l3':'THUMB_LEFT',
           'r3':'THUMB_RIGHT','options':'OPTIONS','share':'SHARE'}
    for name in buttons:
        if name in names:pad.press_button(button=getattr(vg.DS4_BUTTONS,'DS4_BUTTON_'+names[name]))
        elif name=='touchpad':pad.press_special_button(special_button=vg.DS4_SPECIAL_BUTTONS.DS4_SPECIAL_BUTTON_TOUCHPAD)
        elif name=='l2':pad.left_trigger_float(1.)
        elif name=='r2':pad.right_trigger_float(1.)
    directions={'none':'NONE','up':'NORTH','right':'EAST','down':'SOUTH','left':'WEST'}
    pad.directional_pad(direction=getattr(vg.DS4_DPAD_DIRECTIONS,'DS4_BUTTON_DPAD_'+directions[dpad]))

def worker(pipe,hwnd,parent_pid):
    from . import native as n
    from .game_target import SOURCE_KIND
    if SOURCE_KIND=='vrchat':
        from .instance_osc import worker as osc_worker
        return osc_worker(pipe,hwnd,parent_pid)
    import psutil
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'vendor'))
    pad=None;lock=None;stop=threading.Event()
    try:
        lock=n.Mutex('Local\\BrianaGFNVirtualPad')
        baseline,hidden=n.isolation_config()
        before={d['id'] for d in n.devices()}
        import vgamepad as vg
        pad=vg.VDS4Gamepad();pad.reset();pad.update()
        new=[d for d in n.devices() if d['id'] not in before and d['virtual']]
        if len(new)!=1:raise RuntimeError('No se pudo identificar un único mando ViGEm nuevo')
        device=new[0]['id']
        root=Path(__file__).resolve().parents[1]/'data';root.mkdir(exist_ok=True)
        (root/('hidhide-before-'+str(time.time_ns())+'.txt')).write_text(baseline,encoding='utf8')
        if device.upper() not in hidden:n.hidden([n.HID,'--dev-hide',device])
        _,hidden=n.isolation_config()
        if device.upper() not in hidden or not n.denied(device):raise RuntimeError('No se confirmó el aislamiento del mando')
        guard={'ok':True,'stamp':time.monotonic()}
        def watch():
            while not stop.wait(.45):
                try:
                    _,ids=n.isolation_config()
                    guard.update(ok=device.upper() in ids and n.denied(device),stamp=time.monotonic())
                except Exception:guard['ok']=False
        threading.Thread(target=watch,daemon=True).start()
        pipe.send({'state':'ready','neutral':True,'device':device})
        packet=None;last_report=0.;last_seq=-1;jump_gate=JumpLease();flight_gate=FlightLease();travel_gate=TravelLease();manual_seen=None
        while psutil.pid_exists(parent_pid):
            if n.U.GetAsyncKeyState(0x77)&0x8000:raise RuntimeError('F8 · mando liberado')
            for _ in range(64):
                if not pipe.poll():break
                msg=pipe.recv()
                if msg.get('kind')=='stop':return
                if msg.get('kind')=='neutral':packet=None
                elif msg.get('kind')=='drive':
                    seq=msg.get('seq',-1)
                    if type(seq)==int and seq>last_seq:packet=msg;last_seq=seq
                    else:packet=None
            now=time.monotonic()
            isolated=guard['ok'] and 0<=now-guard['stamp']<1.5
            focused=n.foreground(hwnd)
            allowed=packet_allowed(packet,now,focused,isolated,
                now-packet.get('evidence',0) if packet else 99,now-packet.get('ui',0) if packet else 99)
            allowed=travel_gate.tick(packet,allowed,now)
            axes=packet['axes'] if allowed else (0.,0.,0.)
            flight_jump=flight_gate.tick(packet,allowed,now)
            jump=jump_gate.tick(bool(packet and packet.get('jump',False)),allowed,now) or flight_jump
            strafe=packet.get('strafe',0.) if allowed else 0.
            buttons=packet.get('buttons',[]) if allowed else [];dpad=packet.get('dpad','none') if allowed else 'none'
            manual_id=packet.get('manual_id') if allowed else None
            action_changed=bool(manual_id and manual_id!=manual_seen)
            if manual_id:manual_seen=manual_id
            pad.reset();pad.left_joystick_float(strafe,-axes[0]);pad.right_joystick_float(axes[1],axes[2])
            apply_buttons(pad,vg,buttons,dpad)
            if jump:pad.press_button(button=vg.DS4_BUTTONS.DS4_BUTTON_CROSS)
            pad.update()
            if now-last_report>.25 or action_changed:
                # Report the last pulse train after pad.update succeeded. This is
                # emitted input, not proof that the game jumped or gained height.
                pipe.send({'state':'ready','neutral':not any(axes) and not jump and not strafe and not buttons and dpad=='none','axes':axes,'strafe':strafe,'jump':jump,'buttons':buttons,'dpad':dpad,'focused':focused,'isolated':isolated,'manual_id':manual_seen,'reported_at':now,
                           'flight_trace':{'request_id':flight_gate.key,'pulses_emitted':flight_gate.pulses,
                                           'pulse_cap':flight_gate.cap,'started':flight_gate.start,
                                           'until':flight_gate.until,'closed':bool(flight_gate.burned or now>=flight_gate.until),
                                           'effect_verified':False}})
                last_report=now
            time.sleep(.02)
    except Exception as exc:
        try:pipe.send({'state':'error','message':str(exc),'neutral':True})
        except Exception:pass
    finally:
        stop.set()
        if pad:
            pad.reset();pad.update();del pad
        if lock:lock.close()
        pipe.close()
