import threading,time,json,os,multiprocessing as mp,subprocess,traceback
from dataclasses import asdict
from pathlib import Path
from .game_target import live_source, SOURCE_KIND, GAME_LABEL

import cv2,numpy as np
from .control import Pilot,Observation
from .automatic import AutomaticPilot
from .vision import ROOT
from .profiles import ProfileStore,ProfileMatcher,Confirmation
from .touch import TouchSense,arbitrate
from .manual import NativeControl
from .wing_flight import WingFlight
from .hand_hold import HandHold
from .interaction import Interaction
from .expression import ExpressionCoordinator
from .priority import PriorityWorker,PriorityGate,eligible as priority_eligible
from .targeting import iou
from .visual_ascent import VisualAscent, target_supported
from .elevation import ElevationEstimator
from .target_belief import body_geometry, distance_usable, SemanticEvents
from .close_view import close_partial, distance_guard, UpperFraming

class Engine:
    def __init__(self):
        self.lock=threading.RLock(); self.shutdown=threading.Event()
        self.source=None;self.generation=0;self.frame=None;self.frame_stamp=0.;self.frame_id=0
        self.obs=None;self.anchor=(.5,.22);self.pending_box=None;self.pending_anchor=None;self.selection_revision=0
        self.pending_frame=None
        self.pilot=AutomaticPilot();self.touch=TouchSense();self.touch_looking=False;self.touch_hold=False;self.enabled=False;self.ui_stamp=time.monotonic();self.status='Elige una instancia de VRChat, GFN o un vídeo de prueba'
        self.error='';self.model='MixFormerV2';self.cuda=True;self.model_revision=0;self.provider='Pendiente'
        self.inference_ms=0.;self.capture_ms=0.;self.capture_backend='uninitialized';self.suggestions=[];self.detect_request=False
        self.auto_acquire=False;self.auto_eligible=False;self.head_assist=True;self.manual_anchor=False
        self.target_origin=None;self.acquisition_state='Detección automática apagada'
        self.tracking_evidence={};self.acquisition_review={}
        self.priority_revision=0;self.priority_role=None;self.priority_state={}
        self.profile_store=ProfileStore(ROOT/'data/people');self.profile_id=None;self.profile_revision=0
        self.profile_search=False;self.profile_auto=False;self.profile_name='';self.profile_state='Selección manual'
        self.head_box=None;self.head_state='Cabeza: pendiente'
        self.pipe=None;self.driver=None;self.connect_request=False;self.disconnect_request=False
        self.driver_status={'state':'disconnected','neutral':True};self.seq=0
        self.metrics={'free_mb':None,'used_mb':None,'resource_ok':False,'stamp':0.}
        self.axes=(0.,0.,0.);self.last_change=0.;self.ready=False;self.fps=0.
        self.maneuver_until=0.;self.maneuver_strafe=0.;self.maneuver_after=0.
        self.native_control=NativeControl()
        from .native_flight import NativeFlight
        from .native_posture import PostureRequests
        self.native_flight=NativeFlight();self.native_posture=PostureRequests()
        self.native_body_permission=False
        self.native_stationary_lock=False
        self.expression=ExpressionCoordinator()
        self.wing_flight=WingFlight()
        self.hand_hold=HandHold()
        self.interaction=Interaction()
        # 0.1.9 (26603): hand-free bounded takeoff, camera-compensated elevation,
        # observed geometry separate from the matched reference role.
        self.visual_ascent=VisualAscent();self.elevation={};self.priority_acquisition=0
        self.priority_geometry='unknown';self.priority_role_changes=0
        self.semantic=SemanticEvents();self.frame_native=None;self.frame_scale=1.
        # 0.1.12: bounded history of STABLE owner transitions of the final packet
        # (observational; written after the send, read under self.lock).
        from collections import deque
        self.owner_history=deque(maxlen=16);self.motion_session=0;self._motion_active=False
        from .hud_layout import LayoutSelector
        self.hud_selector=LayoutSelector();self.hud_layout=None
        self.reflex_session=False
        # Field 26695: persistent session intent (suspend/resume on capture-class
        # faults only) and capture cadence/lock instrumentation.
        from .session_intent import SessionIntent,CaptureStats,AirSearch
        self.intent=SessionIntent();self.capture_stats=CaptureStats();self._last_packet_neutral=True
        self.air_search=AirSearch();self._active_seen=False;self._resumed_flag=False
        # 26704: target-free aerial initiative (permission OFF by default; own budget,
        # survives pauses/cancellations, never resumed or replayed).
        from .scenic_roam import ScenicRoam as AirExplorer
        self.air_explore=AirExplorer();self._explore_state='idle'
        # 26736: ONE persistent body budget for every autonomous upward order. Lives
        # for the whole process: no token, pause, suspension or Iniciar resets it.
        from .flight_budget import FlightBudget
        self.flight_budget=FlightBudget();self._budget_held=[]
        # 26736 addendum: explicit per-capture-session consent for AUTONOMOUS flight
        # (default OFF, never persisted). May stand in for the shoulder ARMED bit for
        # VisualAscent/ScenicRoam only; HandHold and WingFlight never see it.
        from .flight_consent import AutoFlightConsent
        self.auto_flight_consent=AutoFlightConsent()
        # 0.1.15 (experimental, passive): Pose v1 telemetry from the native frame
        # capture_loop already has. Never a control input.
        from .pose_telemetry import PoseTelemetry
        self.pose=PoseTelemetry();self.pose.control_enabled=True;self._pose_log_at=float('-inf')
        from .space_visual import SpaceVisual
        self.space_visual=SpaceVisual();self._space_visual_at=float('-inf');self.space_visual_ms=None
        self.spatial=None;self.spatial_status={}
        from .spatial_memory.runtime import SpatialMemory
        self.spatial_memory=SpatialMemory(ROOT/"data/spatial_calibration.json")
        self.spatial_memory_status={};self._spatial_memory_at=-float("inf")
        if SOURCE_KIND=='vrchat':
            from .spatial_receiver import SpatialReceiver
            self.spatial=SpatialReceiver(ROOT/'data/spatial_session.json',self.shutdown)
        # heading candidate: explicit world/instance/body token from the local log of the
        # VERIFIED VRChat process (handle proof). Own thread; never in capture/control loops.
        # The handle walk runs in a child process: psutil.open_files() holds the GIL for ~0.5 s.
        self.space_tokens=None;self.space_token_status=dict(known=False,reason='sin receptor espacial configurado')
        if self.spatial is not None and self.spatial.config is not None:
            from .space_token import SpaceTokenProvider,subprocess_probe
            log_dir=self.spatial.config.get('log_dir') or str(Path.home()/'AppData/LocalLow/VRChat/VRChat')
            self.space_tokens=SpaceTokenProvider(log_dir,probe=subprocess_probe)
        # 0.1.11: perception epoch. Every pause/F8/stop advances it; any detector
        # work started before (even without a selection change) is discarded.
        self.perception_epoch=0
        from .person_stream import PersonStream
        from .exploration import SceneExplorer
        self.people_stream=PersonStream();self.explorer=SceneExplorer()
        from .explore_progress import ExploreProgress
        from .spatial_receiver import FRONT_STOP_DISTANCE
        self.explore_progress=ExploreProgress(veto_m=FRONT_STOP_DISTANCE);self._explore_command=(0.,0.)
        self._candidate_command=(0.,0.,0.)
        self._progress_stamp=float('-inf');self.progress_status={}
        self.approach_status={};self._stall_until=0.
        # 26736 addendum: ONE shared filter for own layers fixed to the screen (facial or
        # personal mirror), recognised by observed camera turns, never a fixed-zone mask.
        from .screen_overlay import ScreenOverlay
        self.screen_overlay=ScreenOverlay();self.people_stream.overlay=self.screen_overlay
        self.pilot.scene_required=True;self.pilot.continuous_ground=True;self.person_stream_status={}
        self.pilot.feedback_yaw=SOURCE_KIND=='vrchat'
        self.data=ROOT/'data';self.data.mkdir(exist_ok=True)
        self.log_path=self.data/('session-'+time.strftime('%Y%m%d-%H%M%S')+'.jsonl')
        self.threads=[]
        loops=[self.capture_loop,self.vision_loop,self.control_loop,self.resource_loop]
        if getattr(self,'space_tokens',None) is not None:loops.append(self.space_token_loop)
        for target in loops:
            t=threading.Thread(target=target,daemon=True);t.start();self.threads.append(t)

    def _observe_spatial_memory(self,frame,image_stamp,gen,current):
        """Capture work outside the lock; every publication is context-guarded."""
        from .spatial_memory.runtime import current_context,live_epoch
        started=time.perf_counter()
        with self.lock:
            if gen!=self.generation or self.source!=current:return
            runtime=self.spatial_memory
            source,tokens=current_context(self)
            epoch=live_epoch(source,tokens)
            sensors=dict(self.spatial_status) if epoch and self.spatial_status.get('_context')==epoch else {}
        try:
            result=runtime.observe(frame,image_stamp,time.monotonic(),source,tokens,sensors)
        except Exception as exc:
            with self.lock:
                if (gen!=self.generation or self.source!=current or self.spatial_memory is not runtime
                        or current_context(self)[0]!=source):return
                runtime.invalidate('receiver_error_'+type(exc).__name__)
                self.spatial_memory_status=runtime.status()
                self.spatial_memory_ms=round((time.perf_counter()-started)*1000,2)
        else:
            with self.lock:
                if (gen!=self.generation or self.source!=current or self.spatial_memory is not runtime
                        or current_context(self)[0]!=source):return
                self.spatial_memory_status=result
                self.spatial_memory_ms=round((time.perf_counter()-started)*1000,2)

    def _spatial_telemetry(self):
        from .spatial_memory.runtime import telemetry_status
        return telemetry_status(self.spatial_memory_status)

    def event(self,kind,**fields):
        with self.lock:
            start=time.perf_counter()
            with self.log_path.open('a',encoding='utf8') as f:f.write(json.dumps(dict(time=time.time(),kind=kind,**fields),ensure_ascii=False)+'\n')
            stats=getattr(self,'capture_stats',None)
            if stats is not None:stats.log_write((time.perf_counter()-start)*1000)

    def accept_priority(self, tracker, match, frame, stamp, token):
        """Atomic, fresh handoff; never starts a paused session or authorizes a user."""
        with self.lock:
            held=time.perf_counter()
            expected=(self.generation,self.selection_revision,self.model_revision,self.priority_revision)
            if token!=expected or not priority_eligible(self) or not 0<=time.monotonic()-stamp<.4:
                return None
            reference=self.seed_visual_target(tracker,frame,match.box)
            self.target_origin='priority';self.priority_role=match.sample['role']
            self.priority_acquisition=getattr(self,'priority_acquisition',0)+1
            self.priority_geometry=body_geometry(match.box,frame.shape)
            if hasattr(self,'semantic'):self.semantic.add('target_confirmed','Companion (apariencia) · '+match.sample['outfit'])
            self.pilot.reset();self.pilot.identity_hold_until=0.;self.pilot.search_walk_allowed=True
            self.obs=Observation(match.box,match.score,stamp,frame.shape[1],frame.shape[0],self.anchor)
            self.status=self.profile_state='Prioridad visual Companion · '+match.sample['outfit']
            self.priority_state.update(status=self.status,appearance_only=True)
            # Instrumentation only: how long the capture/control lock was held by this handoff.
            self.event('priority_avatar_acquired',outfit=match.sample['outfit'],score=match.score,
                       role=self.priority_role,actor=None,authority=False,
                       lock_hold_ms=round((time.perf_counter()-held)*1000,2))
            return reference

    def gaze_locator(self):
        """Lazy head/eye locator; None (0.1.8 head template path) if assets are missing."""
        if getattr(self,'_gaze',None) is None:
            from .head_gaze import HeadModel,HeadLocator
            model=HeadModel(ROOT/'assets/head-gaze/head_model.npz')
            encoder=None
            if model.ok:
                try:
                    from .avatar_appearance import AppearanceEncoder
                    encoder=AppearanceEncoder(ROOT/'assets/companion-priority/dinov2-small.onnx',self.cuda)
                except Exception as exc:
                    self.event('gaze_unavailable',error=type(exc).__name__);model=HeadModel()
            self._gaze=HeadLocator(model,encoder)
        return self._gaze

    def seed_visual_target(self,tracker,frame,box):
        """Same one-shot MixFormer template for a mouse box or detector box."""
        tracker.select(frame,box)
        self.manual_anchor=False
        self.anchor=(.5,.5 if box[3]/max(1,box[2])<1.35 else .16)
        return ProfileMatcher.from_frame(frame,box,self.pilot.target_height)

    def set_source(self,source):
        self.pause()
        with self.lock:
            self.enabled=False;self.source=source;self.generation+=1;self.obs=None;self.pending_box=None
            self.touch.reset();self.touch_looking=False;self.touch_hold=False
            self.suggestions=[];self.frame=None;self.pilot.reset();self.disconnect_request=True
            self.error=self.intent.message if self.intent.state=='ended' else ''
            self.air_search.latched=False;self.air_search.ground_since=None;self.air_search.last_stamp=None
            self.pilot.air_search_only=False
            self.auto_eligible=False;self.manual_anchor=False;self.head_box=None
            self.profile_search=bool(self.profile_id and self.profile_auto)
            self.target_origin=None
        self.pose.invalidate('source_change')       # a new source never inherits a Pose baseline
        self.event('source',type=source[0] if source else None)

    def select(self,box,frame=None,anchor=None,preserve_flight=False):
        if not (preserve_flight and self.native_flight.active):self.pause(kind='reconfigure')
        with self.lock:
            self.enabled=False;self.pending_box=box;self.obs=None;self.pilot.reset()
            self.pending_frame=frame.copy() if frame is not None else None
            self.pending_anchor=anchor
            # A head-sized selection aims at its centre; a tall body selection
            # starts near the head. Right-click remains the precise face anchor.
            self.anchor=(.5,.5 if box[3]/max(1,box[2])<1.35 else .16);self.selection_revision+=1
            self.auto_eligible=False;self.manual_anchor=False;self.head_box=None
            self.profile_search=False
            self.target_origin='manual'
        self.event('selection',box=box)

    def clear_target(self):
        from .flight_compatibility import require_ground
        require_ground(self,'Cambiar objetivo')
        self.pause()
        with self.lock:
            self.enabled=False;self.pending_box=None;self.obs=None;self.selection_revision+=1;self.pilot.reset()
            self.auto_eligible=False;self.head_box=None
            self.profile_search=False
            self.target_origin=None

    def choose_profile(self,key):
        d=self.profile_store.load(key) if key else None
        self.clear_target()
        with self.lock:
            self.profile_id=key;self.profile_name=d['name'] if d else '';self.profile_revision+=1
            self.profile_search=bool(key and self.profile_auto)
            self.profile_state='Perfil: '+d['name'] if d else 'Selección manual'

    def search_again(self):
        from .flight_compatibility import require_ground
        require_ground(self,'Buscar otro objetivo')
        self.clear_target()
        with self.lock:self.profile_search=bool(self.profile_id);self.manual_anchor=False
        self.status='Buscando solo el perfil elegido · sin movimiento' if self.profile_id else 'Selecciona un perfil o marca el avatar'

    def pause(self,preserve_expression=False,reason=None,kind='stop'):
        """Explicit or terminal stop (API unchanged). Always discards the session
        intent: nothing paused here is ever resumed automatically."""
        if kind not in ('stop','reconfigure'):raise ValueError('Clase de pausa desconocida')
        if kind=='reconfigure':
            from .flight_compatibility import require_ground
            require_ground(self,'Reconfigurar cuerpo')
        if reason is None:
            import sys
            reason='call:'+sys._getframe(1).f_code.co_name
        # 26736: F8 and the urgent spoken stop also withdraw the autonomous-flight
        # consent; a plain Pausa/clear keeps it (Iniciar does not need a new grant).
        if reason in ('F8','call:urgent_stop'):
            self._revoke_auto_flight('F8' if reason=='F8' else 'parada hablada')
        with self.lock:
            if hasattr(self,'search_direction'):self.search_direction.clear()
            was_enabled,was_reflex=bool(self.enabled),bool(self.reflex_session)
            intent=getattr(self,'intent',None);was_suspended=bool(intent and intent.suspended)
        self._halt(preserve_expression,reason=reason)
        if intent is None:return
        with self.lock:
            if was_suspended:
                # The suspension message ("reanudaré…") must not outlive the intent.
                label=('parada explícita ('+reason[5:]+')' if reason.startswith('call:') else reason)
                intent.end(reason,'Sesión suspendida terminada: '+label+' · requiere Iniciar')
                self.error=intent.message
            elif was_enabled or was_reflex:intent.end(reason,'')
            else:intent.ended_reason=reason
        if was_enabled or was_reflex or was_suspended:
            self.event('pause',reason=reason,error=self.error,was_enabled=was_enabled,was_reflex_session=was_reflex,
                       was_suspended=was_suspended,mode=self.pilot.mode)
        if was_suspended:
            self.event('session_ended',reason=reason,error=self.error,state=intent.state)

    def _end_intent(self,reason,message):
        """Terminal fault outside pause() (driver/vision error): a suspension never resumes."""
        with self.lock:
            if hasattr(self,'search_direction'):self.search_direction.clear()
            if not self.intent.suspended:return
            self.intent.end(reason,message+' · requiere Iniciar')
        self.event('session_ended',reason=reason,error=message,state=self.intent.state)

    def suspend(self,now,reason_key,text):
        """Capture-class fault: neutral now, cancel every ephemeral order (as a
        pause), keep only the intent (mode + Automático/Quieta) for a fresh resume."""
        with self.lock:
            intent=dict(mode=self.pilot.mode,enabled=bool(self.enabled),reflex=bool(self.reflex_session),
                        generation=self.generation,selection=self.selection_revision,
                        soft_paused=bool(self.interaction.soft_paused))
            result,message=self.intent.suspend(now,reason_key,intent)
        self._halt()
        self.interaction.soft_paused=intent['soft_paused']
        self.error=message
        if result=='suspended':
            self.semantic.add('session_suspended',text)
            self.event('session_suspended',reason=reason_key,guard=text,mode=intent['mode'],
                       enabled=intent['enabled'],reflex_session=intent['reflex'],
                       generation=intent['generation'],selection=intent['selection'])
        else:
            self.event('session_ended',reason='inestable',guard=text,error=message,state=self.intent.state)

    def _resume(self,now):
        """Fresh, stable evidence: restore ONLY the intent. Old orders, targets'
        observations and pending perception jobs are invalidated, and walking
        waits for an observation newer than this moment."""
        with self.lock:
            intent=self.intent.intent or {}
            suspended_s=now-(self.intent.since or now);frames=self.intent.new_frames;reason=self.intent.reason
            if (intent.get('generation')!=self.generation or intent.get('selection')!=self.selection_revision
                    or intent.get('mode')!=self.pilot.mode):
                return False
            self.intent.resumed()
            self.perception_epoch=getattr(self,'perception_epoch',0)+1
            if hasattr(self,'people_stream'):self.people_stream.invalidate()
            self.priority_revision=getattr(self,'priority_revision',0)+1
            self.pilot.reset();self.interaction.handoff(now)
            self.interaction.soft_paused=bool(intent.get('soft_paused'))
            self.enabled=bool(intent.get('enabled'));self.reflex_session=bool(intent.get('reflex'))
            self.error='';self._resumed_flag=True    # not an explicit start: the budget is kept
        self.semantic.add('session_resumed',reason)
        self.event('session_resumed',reason=reason,suspended_s=round(suspended_s,3),new_frames=frames,
                   mode=intent.get('mode'),enabled=self.enabled,reflex_session=self.reflex_session,
                   resumes=self.intent.resumes)
        return True

    def _halt(self,preserve_expression=False,reason=None):
        self.reflex_session=False
        self.perception_epoch=getattr(self,'perception_epoch',0)+1
        if hasattr(self,'people_stream'):self.people_stream.invalidate()
        self.priority_revision=getattr(self,"priority_revision",0)+1
        if hasattr(self,'interaction'):
            with self.lock:self.interaction.reset()
        if hasattr(self,'expression') and not preserve_expression:
            with self.lock:self.expression.cancel(time.monotonic())
        if hasattr(self,'wing_flight'):
            with self.lock:self.wing_flight.cancel(time.monotonic(),'Pausa · rearmar mando táctil')
        if hasattr(self,'hand_hold'):
            with self.lock:self.hand_hold.cancel(time.monotonic(),'Pausa · liberar ambas manos')
        if hasattr(self,'native_control'):
            with self.lock:self.native_control.cancel(time.monotonic())
        if hasattr(self,'native_flight'):
            with self.lock:self.native_flight.cancel(time.monotonic(),'Pausa corporal: '+(reason or 'sin causa especificada'))
        if hasattr(self,'native_posture'):
            with self.lock:self.native_posture.cancel(time.monotonic())
        self.native_stationary_lock=False
        if hasattr(self,'visual_ascent'):
            with self.lock:self.visual_ascent.cancel(time.monotonic(),'Pausa · ascenso visual cancelado')
        if hasattr(self,'air_explore'):
            # Cancelled = consumed + cooldown; a pause/suspension never resumes it.
            with self.lock:self.air_explore.cancel(time.monotonic(),'Pausa o suspensión · exploración aérea cancelada')
        with self.lock:self.enabled=False;self.maneuver_until=0.;self.pilot.reset();self.touch.turn_until=0.;self.touch.reflex.clear();self.touch.events.clear();self.touch_looking=False;self.touch_hold=False

    def voice_notice(self,kind,text):
        # 0.1.9: same normalized phrases as the general stop ("Briana, para.").
        from .voice_commands import is_stop
        if kind=='stop_body' or (kind=='user' and is_stop(text)):
            self._revoke_auto_flight('parada hablada')
        if kind=='user' and is_stop(text):
            with self.lock:
                ascent=getattr(self,'visual_ascent',None)
                if (self.wing_flight.owns_motion or (hasattr(self,'hand_hold') and self.hand_hold.owns_motion)
                        or (ascent is not None and ascent.owns_motion)):
                    self.pause();self.wing_flight.say('stop',time.monotonic())
                    if hasattr(self,'semantic'):self.semantic.add('stop','voz')
                    self.event('wing_voice_stop',source='received-transcript',altitude_verified=False)

    def _revoke_auto_flight(self,reason):
        consent=getattr(self,'auto_flight_consent',None)
        if consent is None:return False
        now=time.monotonic()
        with self.lock:
            revoked=consent.revoke(now,reason);status=consent.status_dict(now)
        if revoked:self.event('auto_flight_consent',requested=None,error=None,**status)
        return revoked

    def authorize_auto_flight(self,enabled):
        """Local cabin UI only (not MCP, not voice): grant or withdraw the consent for
        autonomous flight for THIS capture session. Returns the status dict; a refused
        grant raises ValueError with the reason and leaves nothing armed."""
        now=time.monotonic();error=None
        with self.lock:
            consent=self.auto_flight_consent
            if not enabled:
                consent.revoke(now,'retirado en la cabina');status=consent.status_dict(now)
            else:
                ws=self.wing_flight.sample;gs=self.hand_hold.sample
                wing=dict(fresh=self.wing_flight.fresh(now),prepared=bool(ws and ws.prepared),mode=ws.mode if ws else None)
                grip=dict(fresh=self.hand_hold.fresh(now),prepared=bool(gs and gs.prepared))
                try:status=consent.grant(now,(self.source,self.generation),wing,grip)
                except ValueError as exc:status=consent.status_dict(now);error=str(exc)
        self.event('auto_flight_consent',requested=bool(enabled),error=error,**status)
        if error:raise ValueError(error)
        return status

    def calibrate(self):
        self.pause()
        with self.lock:
            if (not self.obs or not 0<=time.monotonic()-self.obs.stamp<=.35
                or not .35<=self.obs.confidence<=1.):raise ValueError('Señala primero un objetivo visible y confirmado')
            self.pilot.target_height=max(.1,min(.9,self.obs.box[3]/self.obs.height))
            self.pilot.look_y=.5
            self.enabled=False;self.pilot.reset()
        self.event('calibration',height=self.pilot.target_height,look_y=self.pilot.look_y)
        if self.profile_id:
            self.profile_store.calibrate(self.profile_id,self.pilot.target_height)
            self.profile_revision+=1

    def capture_loop(self):
        from . import native
        from .capture_context import flow_epoch
        current=None;cap=None;seq=-1;small=None
        while not self.shutdown.is_set():
            try:
                source=self.source;gen=self.generation
                if source is None:self.shutdown.wait(.1);continue
                if gen!=seq:
                    if cap:cap.release()
                    if getattr(native,'wgc_enabled',lambda:False)():native.close_wgc_capture()
                    cap=None;seq=gen;small=None
                    if source[0]=='video':
                        cap=cv2.VideoCapture(source[1])
                        if not cap.isOpened():raise RuntimeError('No se puede abrir ese vídeo')
                    current=source
                start=time.monotonic()
                capture_flow=flow_epoch(gen,current)
                source_stamp=None;source_start=start
                if live_source(current):
                    if getattr(native,'wgc_enabled',lambda:False)():
                        frame,source_stamp=native.capture_wgc(current[1]);source_start=source_stamp
                        self.capture_backend='windows-graphics-capture'
                    else:
                        frame=native.capture(current[1]);self.capture_backend='printwindow'
                else:
                    self.capture_backend='replay'
                    # Keep source time when a 60 fps recording is previewed at 30 fps.
                    steps=max(1,round(cap.get(cv2.CAP_PROP_FPS)/30))
                    for _ in range(steps):
                        ok,frame=cap.read()
                        if not ok:break
                    if not ok:
                        self.pause(reason='replay_end');self.status='Replay finalizado · abre de nuevo para repetir';self.shutdown.wait(.2);continue
                native_frame=None;scale=1.
                if frame.shape[1]>960:
                    native_frame=frame;scale=frame.shape[1]/960
                    frame=cv2.resize(frame,(960,round(frame.shape[0]*960/frame.shape[1])))
                tiny=cv2.resize(frame,(64,36));now=time.monotonic()
                image_stamp=now if source_stamp is None else source_stamp
                if small is None or np.mean(np.abs(tiny.astype(float)-small.astype(float)))>.12:self.last_change=now
                small=tiny
                waited=time.perf_counter();gap=None
                with self.lock:
                    lock_wait_ms=(time.perf_counter()-waited)*1000
                    if gen==self.generation:
                        gap=self.capture_stats.frame(now,(now-start)*1000,lock_wait_ms)
                        from .capture_context import frame_receipt
                        frame_receipt(self,capture_flow if capture_flow==flow_epoch(gen,current) else None,image_stamp,
                                      (native_frame if native_frame is not None else frame).shape)
                        self.frame=frame;self.frame_stamp=image_stamp;self.frame_id+=1;self.capture_ms=(now-start)*1000
                        self.frame_native=native_frame;self.frame_scale=scale
                        # 0.1.9: one HUD layout per frame (legacy or compact), never mixed.
                        from .touch import decode as touch_decode
                        from .wing_flight import decode as wing_decode
                        from .hand_hold import decode as grip_decode
                        hud_frame=native_frame if native_frame is not None else frame
                        layout,samples=self.hud_selector.choose(hud_frame,image_stamp,dict(touch=touch_decode,wing=wing_decode,grip=grip_decode))
                        self.hud_layout=layout if self.hud_selector.known else None
                        # 26803 briana-body/2: per group, OSC (validated, fresh, desired) or the HUD
                        # sample, or nothing (unknown). The HUD decode above always runs (shadow check).
                        visual_touch=samples['touch']
                        samples=self._body_route(None,image_stamp,samples,current)   # time taken under body.lock
                        contact_transport='visual' if samples['touch'] is visual_touch else 'osc'
                        self.touch.feed(frame,image_stamp,live_source(current),self.enabled or self.reflex_session,sample=samples['touch'])
                        # Label new contact events at capture, never retroactively at UI drain.
                        from dataclasses import replace
                        from .spatial_memory.runtime import current_context,live_epoch
                        contact_source,contact_tokens=current_context(self)
                        from .capture_context import snapshot as capture_snapshot
                        contact_flow=capture_snapshot(self,now)
                        contact_context=(self.frame_flow_epoch,live_epoch(contact_source,contact_tokens),contact_flow.get('capture_segment',0),contact_flow.get('pose_segment')) if self.frame_flow_epoch else None
                        self.touch.events=__import__('collections').deque(
                            (replace(ev,capture_context=contact_context,signal_transport=contact_transport) if ev.stamp==image_stamp else ev for ev in self.touch.events),maxlen=32)
                        self.wing_flight.feed(frame,image_stamp,sample=samples['wing'])
                        self.hand_hold.feed(frame,image_stamp,sample=samples['grip'])
                if gap is not None:
                    # Measured at the frame that ENDS the gap: interval, capture time, lock wait.
                    self.event('capture_gap',gap_s=round(gap,3),capture_ms=round((now-start)*1000,2),
                               lock_wait_ms=round(lock_wait_ms,2),enabled=self.enabled,suspended=self.intent.suspended)
                # 0.1.15 (experimental, passive): Pose v1 from the NATIVE frame already in hand,
                # at most 10 Hz, OUTSIDE self.lock, no extra capture/IPC/I/O. Published only if
                # the generation and source are still the ones this frame came from.
                if gen==self.generation and self.pose.due(time.monotonic()):
                    self.pose.sample(native_frame if native_frame is not None else frame,now,(gen,tuple(current)),
                        lambda g=gen,s=tuple(current):g==self.generation and self.source is not None and tuple(self.source)==s,
                        capture_started=source_start if live_source(current) else None)
                if gen==self.generation and time.monotonic()-self._space_visual_at>=.099:
                    self._space_visual_at=time.monotonic();t0=time.perf_counter()
                    self.space_visual.observe(native_frame if native_frame is not None else frame,image_stamp,(gen,tuple(current)))
                    self.space_visual_ms=round((time.perf_counter()-t0)*1000,2)
                if gen==self.generation and time.monotonic()-self._spatial_memory_at>=.099:
                    self._spatial_memory_at=time.monotonic()
                    self._observe_spatial_memory(native_frame if native_frame is not None else frame,image_stamp,gen,current)
                if (self.enabled and self.pilot.mode=='Automático' and self.auto_acquire
                        and self.target_origin is None and not self.profile_search
                        and not (self.profile_id and self.profile_auto)
                        and not self.native_control.chat and not self.native_control.active):
                    token=(gen,self.selection_revision,self.model_revision,self.profile_revision,self.perception_epoch)
                    self.people_stream.submit(frame,image_stamp,token,self.cuda,native=native_frame,scale=scale)
                rate=min(30,max(1,cap.get(cv2.CAP_PROP_FPS))) if cap else 25
                self.shutdown.wait(max(.002,1/rate-(time.monotonic()-start)))
            except Exception as exc:
                # A capture EXCEPTION is terminal (explicit cause); only a stale or frozen
                # image without exception is recoverable.
                with self.lock:
                    self.frame_flow_epoch=None
                    self.frame_capture_segment=getattr(self,'frame_capture_segment',0)+1
                self.error=str(exc);self.pause(reason='capture_exception: '+type(exc).__name__);self.shutdown.wait(.4)
        if cap:cap.release()
        if getattr(native,'wgc_enabled',lambda:False)():native.close_wgc_capture()

    def space_visual_status(self,now=None):
        sv=getattr(self,'space_visual',None)
        if sv is None:
            return {}
        now=time.monotonic() if now is None else now
        scale=((self.pose.status(now).get('values') or {}).get('scale') if hasattr(self,'pose') else None)
        st=sv.status(now,scale,context=(self.generation,tuple(self.source) if self.source else None))
        return dict(st,decode_ms=getattr(self,'space_visual_ms',None),control_use=bool(st.get('established')),
                    note='alimenta los mismos vetos/apoyo por canal cuando el OSC del canal no está fresco')

    def _spatial_osc_bound(self):
        return bool(self.spatial is not None and self.spatial.config is not None
                    and self.source==('vrchat',self.spatial.config.get('hwnd')))

    def _spatial_bound(self):
        """Spatial evidence is bound to this source: the OSC receiver of its process, or the visual
        panel ESTABLISHED in this capture context. Bound makes absence meaningful (stricter budget)."""
        sv=getattr(self,'space_visual',None)
        return bool(self._spatial_osc_bound() or (sv is not None and self.source is not None
                    and sv.established((self.generation,tuple(self.source)))))

    def _merged_spatial(self,now,pose_status):
        if not pose_status.get('valid'):
            return {}
        from .space_visual import merge
        scale=(pose_status.get('values') or {}).get('scale')
        osc=self.spatial.status(now,scale) if self._spatial_osc_bound() else None
        vis=self.space_visual_status(now) if getattr(self,'space_visual',None) is not None else None
        body=getattr(getattr(self,'spatial',None),'body',None);m=body.meta(now) if body is not None else None
        prefer='visual' if (m is not None and m.get('mode')==0) else 'osc'     # unknown echo: unchanged (OSC first)
        return merge(osc,vis if vis and vis.get('established') else None,now,scale,prefer=prefer)

    def _body_destination(self,current):
        """Authorised OSC destination = this Steam-local process mode, the verified process of the
        spatial session, ITS window as the capture source, receiver receiving, session not expired.
        An avatar input never changes any of these (they come from the cabina profile/session)."""
        sp=getattr(self,'spatial',None);cfg=getattr(sp,'config',None)
        if SOURCE_KIND!='vrchat' or sp is None or cfg is None or getattr(sp,'body',None) is None:
            return False,'sin sesión Steam local'
        if tuple(current or ())!=('vrchat',cfg.get('hwnd')):return False,'la ventana capturada no es la del proceso vinculado'
        if sp.state!='receiving':return False,'receptor '+str(sp.state)
        if not time.time()<cfg.get('until_unix',0):return False,'sesión espacial caducada'
        ok,why=self._account_check(cfg)
        if not ok:return False,why
        ok_av,why_av=self._avatar_check(cfg)
        if not ok_av:return False,why_av
        return True,'proceso, ventana, cuenta ('+why+') y avatar ('+why_av+') verificados'

    def _avatar_check(self,cfg):
        """The CURRENT avatar must be proven: a /avatar/change accepted in this receiver session, or the
        local player's avatar from the verified log equal to the configured name digest. 'receiving'
        alone is not proof (a receiver started mid-session may never see /avatar/change)."""
        if getattr(self.spatial,'avatar_confirmed',False):return True,'/avatar/change aceptado'
        want=cfg.get('avatar_name_digest')
        tok=getattr(self,'space_tokens',None);acct=tok.account() if tok is not None and hasattr(tok,'account') else {}
        if want and acct.get('avatar_digest')==want:return True,'avatar local del registro'
        return False,'avatar actual no probado (sin /avatar/change ni avatar local del registro)'

    def _account_check(self,cfg):
        """The LOCAL player of the verified process log must be Briana's account (an identical
        avatar clone on Companion's account must never become the OSC destination). Compared as digests;
        nothing personal is stored or reported. user-id preferred; display name is a weaker fallback."""
        want_id=cfg.get('account_id_digest');want_name=cfg.get('account_name_digest')
        if not (want_id or want_name):return False,'cuenta esperada no configurada (account_id_digest)'
        tok=getattr(self,'space_tokens',None);acct=tok.account() if tok is not None and hasattr(tok,'account') else {}
        if want_id:
            if not acct.get('id_digest'):return False,'usuario autenticado aún no visto en el registro vinculado'
            return (acct['id_digest']==want_id),('user-id' if acct['id_digest']==want_id else 'otra cuenta en este proceso')
        if not acct.get('local_name_digest'):return False,'jugador local aún no visto en el registro vinculado'
        ok=acct['local_name_digest']==want_name
        return ok,('nombre visible (limitación: no es user-id)' if ok else 'otro jugador local en este proceso')

    def _body_route(self,now,stamp,samples,current):
        body=getattr(getattr(self,'spatial',None),'body',None)
        if body is None:
            return samples
        ok,why=self._body_destination(current)
        # Pause/suspension revokes hiding (no lease renewal) but never blocks observation/shadow.
        intent=getattr(self,'intent',None)
        active=bool((self.enabled or getattr(self,'reflex_session',False)) and not (intent is not None and intent.suspended))
        # Hotfix .50 (live): adjudicate at the CURRENT time under body.lock. A packet the receiver ingested
        # while the HUD was being decoded can never look 'from the future'; stamp stays the real capture
        # stamp of the frame. Windows unchanged; an explicit now is kept for callers/tests.
        with body.lock:
            out=body.route(time.monotonic() if now is None else now,stamp,samples,ok,why,lease_allowed=active)
        for e in body.drain_events():
            self.event('body_link',**e)
        return out

    def request_body_mode(self,osc):
        """Cabina-side transport DESIRE (Steam-local only). Never changes process, window or account."""
        body=getattr(getattr(self,'spatial',None),'body',None)
        if body is None or SOURCE_KIND!='vrchat':
            return False
        body.request_mode(bool(osc));self.event('body_mode_request',osc=bool(osc));return True

    def body_status(self,now=None):
        body=getattr(getattr(self,'spatial',None),'body',None)
        if body is None:
            return dict(available=False,reason='modo GFN o sin sesión Steam local: solo HUD visual')
        return dict(available=True,**body.status(time.monotonic() if now is None else now))

    def _observe_people_detection(self,candidates,stamp,token,shape=None):
        # Fresh detections already made for anonymous recovery also answer
        # "is anyone visible?" after target loss. No duplicate capture/inference.
        return self.people_stream.observe_candidates(candidates,stamp,token,
            lambda:token==(self.generation,self.selection_revision,self.model_revision,
                           self.profile_revision,self.perception_epoch),shape=shape)

    def vision_loop(self):
        from .vision import Tracker
        from .targeting import Acquisition,head_seed,head_anchor
        from .anonymous import AnonymousLock,can_acquire
        from .tracking_continuity import TrackContinuity
        from .target_lifecycle import NewTargetGate
        from .attention import VisualAttention
        from .distant import review as review_distant
        priority=PriorityWorker(ROOT/'assets/companion-priority');self.priority_worker=priority
        self.priority_state=dict(available=priority.available,status='Prioridad visual Companion disponible',appearance_only=True)
        priority_gate=PriorityGate();priority_context=None;priority_lost=None;priority_world=None
        elevation=ElevationEstimator()
        # 0.1.9: approximate head/eye gaze from frozen DINOv2 + linear probe.
        from .head_gaze import GazeSmoother
        gaze=None;gaze_smoother=GazeSmoother();last_gaze=0.;gaze_owner=None
        upper_framing=UpperFraming();framing_smoother=GazeSmoother()
        # 0.1.11: priority feed bookkeeping (shared acquisition bus).
        priority_seq=0;stream_state=None;priority_stream_at=None;epoch_seen=None
        self.priority_feed=dict(stream=0,vision=0,own=0,fallback=0,skipped_waiting=0)
        attention=VisualAttention();attention_enabled=False
        acquisition=Acquisition();head=None;last_detect=0.;head_counter=0
        anonymous=AnonymousLock();detected=[];detection_stamp=0.;anonymous_valid=False
        # Passive anonymous history is route-isolated; GFN resemblance abstains.
        # Observation/record only: it never moves, seeds, re-targets or recalibrates.
        memory=None
        from .route_appearance import open_memory,scope_for,GfnAppearanceMemory
        if SOURCE_KIND in ('vrchat','gfn'):
            try:
                memory=open_memory(ROOT,SOURCE_KIND)
            except Exception as exc:
                self.event('appearance_memory_unavailable',error=type(exc).__name__+': '+str(exc)[:160])
        self.appearance_memory=memory
        self.appearance_memory_status=memory.status() if memory is not None else dict(available=False)
        from .blocked_approach import BlockedApproach
        blocked_approach=BlockedApproach()
        continuity=TrackContinuity()
        new_target=NewTargetGate()
        from .candidate_registry import CandidateRegistry
        candidate_wait=CandidateRegistry();wait_gray=None;wait_stamp=None;wait_token=None
        matcher=None;session_matcher=None;auto_recovery=False;profile_revision=-1;confirmation=Confirmation();last_search=0.;lost_since=None
        tracker=None;detector=None;revision=-1;generation=-1;selection=-1;last_id=-1;count=0;started=time.monotonic()
        while not self.shutdown.is_set():
            try:
                with self.lock:
                    frame=self.frame;stamp=self.frame_stamp;fid=self.frame_id;gen=self.generation
                    epoch=self.perception_epoch
                    native=getattr(self,'frame_native',None);native_scale=getattr(self,'frame_scale',1.)
                    box=self.pending_box;self.pending_box=None
                    seed_frame=self.pending_frame;self.pending_frame=None
                    seed_anchor=self.pending_anchor;self.pending_anchor=None
                    revision_needed=self.model_revision
                    selected=self.selection_revision
                    profile_key=self.profile_id;profile_rev=self.profile_revision
                    if isinstance(memory,GfnAppearanceMemory):
                        from .capture_context import snapshot as capture_snapshot
                        memory.accept_frame(capture_snapshot(self,time.monotonic()),stamp,fid,
                            getattr(self,'frame_native_shape',()) or (() if frame is None else frame.shape),time.monotonic())
                if frame is None:self.shutdown.wait(.06);continue
                if tracker is None or revision!=revision_needed:
                    self.status='Cargando '+self.model;self.ready=False
                    tracker=None;detector=None;head=None;acquisition.reset()
                    confirmation.reset();lost_since=None
                    tracker=Tracker(self.cuda,self.model);revision=revision_needed
                    self.provider=tracker.provider;self.ready=True;self.status='Arrastra un rectángulo sobre el objetivo'
                if gen!=generation:
                    self.acquisition_review={}
                    tracker.box=None;generation=gen;self.obs=None;head=None;acquisition.reset()
                    session_matcher=None;auto_recovery=False
                    confirmation.reset();lost_since=None
                    anonymous.reset();anonymous_valid=False;detected=[];detection_stamp=0.
                    continuity.reset()
                    new_target.reset()
                    attention.reset();self.pilot.attention=None;gaze_smoother.reset()
                    self.pilot.identity_hold_until=0.;self.pilot.search_walk_allowed=True
                if epoch!=epoch_seen:
                    # 0.1.11: a pause/resume (new perception epoch) discards every
                    # PENDING accumulator: acquisition/recovery confirmations, attention,
                    # profile/priority sightings and replacement candidates. An already
                    # confirmed target (tracker box / appearance reference) is kept.
                    epoch_seen=epoch
                    anonymous.clear_confirmation();anonymous.reset_recovery()
                    attention.reset();self.pilot.attention=None
                    confirmation.reset();acquisition.reset();new_target.candidate.reset();priority_gate.reset()
                if selected!=selection:
                    self.acquisition_review={}
                    tracker.box=None;selection=selected;head=None;acquisition.reset()
                    session_matcher=None;auto_recovery=False
                    confirmation.reset();lost_since=None
                    anonymous.reset();anonymous_valid=False;detected=[];detection_stamp=0.
                    continuity.reset()
                    new_target.reset();self.tracking_evidence={}
                    attention.reset();self.pilot.attention=None;gaze_smoother.reset()
                    self.acquisition_state='Seguimiento manual' if box is not None else 'Buscando una persona nueva'
                    self.pilot.identity_hold_until=0.;self.pilot.search_walk_allowed=True
                if box is not None:
                    session_matcher=self.seed_visual_target(tracker,seed_frame if seed_frame is not None else frame,box)
                    if seed_anchor is not None:self.anchor=seed_anchor;self.manual_anchor=True
                    self.error='';self.status='Objetivo seleccionado'
                if fid==last_id:self.shutdown.wait(.004);continue
                last_id=fid
                if self.enabled and self.pilot.mode=='Automático':
                    scene=self.explorer.observe(frame,stamp,self.axes,self.hud_layout,(gen,selected))
                    if stamp-self._progress_stamp>=.2:
                        with self.lock:
                            command=self._explore_command;self._explore_command=(0.,0.)
                        from .spatial_receiver import sensor_at
                        ray=sensor_at(self.spatial_status,'Front',time.monotonic())
                        masks_fresh=0<=stamp-detection_stamp<.4
                        tracked_fresh=bool(tracker.box is not None and self.obs is not None
                            and self.obs.confidence>=.35 and 0<=stamp-self.obs.stamp<.35)
                        masks=list(detected) if masks_fresh else []
                        if tracked_fresh:masks.append(tracker.box)
                        prog=self.explore_progress.observe((gen,selected,epoch,tracker.box is not None),stamp,frame,now=time.monotonic(),
                            commanded=command if masks_fresh or tracked_fresh else (0.,command[1]),
                            people=masks,scene=scene,front=ray)
                        if not (masks_fresh or tracked_fresh) and command[0]>.1 and abs(command[1])<.05:
                            prog=dict(prog,motion='unknown',reason='sin máscaras recientes de personas para medir progreso')
                            self.explore_progress.last=prog
                        self._progress_stamp=stamp
                        prog=dict(prog,next=self.explore_progress.next_sector(stamp))
                        self.pilot.progress=prog;self.progress_status=self.explore_progress.status(stamp)
                    with self.lock:
                        if gen==self.generation and selected==self.selection_revision:self.pilot.scene=scene
                # Permanent reviewed Companion gallery, independent of the optional
                # strict profile selector. Background search can preempt an
                # anonymous automatic companion, never a manual selection.
                context=(gen,selected,revision,self.priority_revision)
                submit_priority=None
                allowed=priority_eligible(self)
                # 0.1.9 (nota 9): observing is separate from accepting. While a
                # visual ascent owns motion the gallery keeps watching for
                # duplicates/ambiguity, but it can never re-seed or change target.
                watch=bool(self.target_origin=='priority' and self.visual_ascent.owns_motion and not allowed)
                # 26821 review: a world/instance change (verified Steam log) never lets sightings
                # from the previous world complete a confirmation; generation alone misses it.
                from .priority import world_scope
                world_now=world_scope(self)
                if context!=priority_context or not (allowed or watch) or world_now!=priority_world:
                    priority_gate.reset();priority.clear();priority_context=context;priority_world=world_now
                if allowed or watch:
                    result_priority=priority.take()
                    if result_priority is not None:
                        pm,pframe,pstamp,ptoken=result_priority
                        outcome=getattr(priority,'taken_outcome',None)
                        valid=ptoken==context
                        consumed_age=time.monotonic()-pstamp
                        confirmed=priority_gate.update(pm,pstamp,time.monotonic(),valid,outcome=outcome,
                                                       digest=getattr(priority,'taken_digest',None))
                        ambiguous_at=self.priority_state.get('ambiguous_at')
                        if outcome=='ambiguous':ambiguous_at=pstamp
                        if (watch and pm is not None and valid and 0<=consumed_age<.4
                                and (tracker.box is None or iou(tracker.box,pm.box)<=.35)):
                            # Another Companion-like figure away from the tracked one: duplicate.
                            ambiguous_at=pstamp;outcome='duplicate_elsewhere'
                        self.priority_state=dict(available=priority.available,confirmations=priority_gate.count,
                            latency_ms=round(priority.ms,1),error=priority.error,appearance_only=True,
                            consumed_age_ms=round(consumed_age*1000,1),outcome=outcome,reject=priority_gate.last_reject,
                            rejects=dict(priority_gate.rejects),ambiguous_at=ambiguous_at,
                            role_changes=getattr(self,'priority_role_changes',0),
                            status='Buscando Companion sin bloquear compañía' if pm is None else 'Referencia Companion en comprobación')
                        if confirmed and watch:
                            self.priority_state['status']='Ascenso visual · vigilando apariencia sin cambiar objetivo'
                        elif confirmed:
                            # 0.1.9: the matched reference role (body/upper) is appearance
                            # evidence only. A role change on the same tracked box updates
                            # the label; it never re-seeds the tracker.
                            same=(self.target_origin=='priority' and tracker.box is not None
                                  and iou(tracker.box,confirmed.box)>.35 and lost_since is None)
                            if same and self.priority_role!=confirmed.sample['role']:
                                self.priority_role=confirmed.sample['role']
                                self.priority_role_changes=getattr(self,'priority_role_changes',0)+1
                            # 26736 addendum: the comparator may run its OWN detector (fallback),
                            # outside the shared filter. A NEW acquisition onto a confirmed own
                            # screen layer is refused; an existing Companion track is never touched here.
                            own_layer=bool(not same and self.screen_overlay.matches(pframe,pstamp,gen,confirmed.box))
                            if own_layer:
                                self.priority_state.update(outcome='own_screen_layer',
                                    status='Coincidencia descartada: capa propia fija a la pantalla')
                            if not same and not own_layer:
                                was_anonymous_figure=bool(self.target_origin=='anonymous' and tracker.box is not None
                                                          and iou(tracker.box,confirmed.box)>.35)
                                ref=self.accept_priority(tracker,confirmed,pframe,pstamp,ptoken)
                                if ref is not None and memory is not None:
                                    if was_anonymous_figure:
                                        # The followed figure WAS the reviewed Companion appearance: nothing of
                                        # this episode may remain as an "anonymous" memory.
                                        memory.discard('prioridad Companion confirmada sobre la misma figura')
                                    else:
                                        # Companion preempted a different companion: keep that memory, close it.
                                        memory.end('prioridad Companion sobre otra figura')
                                if ref is not None:
                                    from .anonymous import appearance,body_parts
                                    session_matcher=ref;head=None;lost_since=None;auto_recovery=False
                                    anonymous.reset();anonymous.reference=appearance(pframe,confirmed.box)
                                    anonymous.part_reference=body_parts(pframe,confirmed.box)
                                    anonymous.last_verified=pstamp;anonymous.last_checked=pstamp
                                    anonymous_valid=True;continuity.seed(confirmed.box,pstamp,pframe)
                                    new_target.reset();priority_lost=None
                            else:
                                self.priority_state['status']='Companion prioritario · seguimiento continuo'
                    submit_priority=context  # after this frame's detections (below)
                self.priority_state.update(available=priority.available,error=priority.error,
                    latency_ms=round(priority.ms,1),automatic=allowed,watch_only=watch)
                if hasattr(priority,'stats'):self.priority_state['timing']=priority.stats()
                # Losing the priority avatar holds identity briefly, not the
                # stick. After four seconds, ordinary automatic company resumes;
                # the permanent gallery continues searching for Companion.
                if self.target_origin=='priority':
                    if tracker.box is not None and lost_since is None:priority_lost=None
                    elif priority_lost is None:priority_lost=time.monotonic()
                    if priority_lost is not None and time.monotonic()-priority_lost>4. and allowed:
                        tracker.box=None;head=None;self.obs=None;session_matcher=None
                        anonymous.reset();anonymous_valid=False;continuity.reset();new_target.reset()
                        self.target_origin=None;self.priority_role=None;auto_recovery=False;lost_since=None
                        self.pilot.identity_hold_until=0.;self.pilot.search_walk_allowed=True
                        self.event('priority_avatar_absent',actor=None);priority_lost=None
                        self.semantic.add('target_lost','Companion (apariencia) fuera de vista más de 4 s')
                if memory is not None:
                    memory.tick(scope_for(memory,gen,selected,self.priority_acquisition,world_now) if self.target_origin=='anonymous' else None)
                # 26736 addendum: the Companion track is protected on every overlay route (stream too).
                self.screen_overlay.set_protect(tracker.box if self.target_origin=='priority' else None,stamp)
                # Corroborate anonymous tracking regularly; no detector can replace a lock.
                detect_interval=.15 if tracker.box is None or lost_since is not None else .40
                detect_due=anonymous.reference is not None and time.monotonic()-last_detect>detect_interval
                if detect_due:
                    from .vision import Detector
                    if detector is None:detector=Detector(self.cuda)
                    detected=detector.detect(frame);detection_stamp=stamp;last_detect=time.monotonic()
                    from .distant_track import review_track
                    last_obs=self.obs
                    detected,self.tracking_review=review_track(frame,detected,detector,
                        tracker.box if last_obs is not None and last_obs.confidence>=.35 else None,
                        stamp-last_obs.stamp if last_obs is not None else float('inf'))
                    # Same shared filter as the stream: corroboration, priority, attention and the
                    # people count see one set of detections. An Companion priority track is protected.
                    detected,_,self.overlay_review=self.screen_overlay.filter(frame,stamp,gen,detected,
                        protect=tracker.box if self.target_origin=='priority' else None)
                    self._observe_people_detection(detected,stamp,(gen,selected,revision_needed,profile_rev,epoch),frame.shape)
                # 0.1.11: shared acquisition bus. Health is published every loop.
                stream_token=(gen,selected,revision_needed,profile_rev,epoch)
                health=self.people_stream.health()
                if health['state']!=stream_state:
                    if stream_state is not None:self.event('person_stream_health',previous=stream_state,**health)
                    stream_state=health['state']
                self.person_stream_status=dict(health,priority_feed=dict(self.priority_feed))
                if not (self.target_origin is None and tracker.box is None):priority_stream_at=None
                if submit_priority is not None and getattr(priority,'due',lambda:True)():
                    acquiring=bool(self.target_origin is None and tracker.box is None)
                    submitted=None
                    if detection_stamp==stamp:
                        # This frame's own corroboration detections (tracking path).
                        submitted=priority.submit(frame,stamp,submit_priority,candidates=detected,native=native,scale=native_scale);source='vision'
                    elif acquiring and health['state'] in ('ok','starting'):
                        # Same detections, ORIGINAL frame and capture stamp as the stream
                        # result; young enough that the 0.4 s total budget stays intact.
                        item=self.people_stream.latest(stream_token,priority_seq,max_age=.2)
                        starved=(health['state']=='ok' and priority_stream_at is not None
                                 and time.monotonic()-priority_stream_at>.6)
                        if item is not None:
                            submitted=priority.submit(item['frame'],item['stamp'],submit_priority,candidates=item['candidates'],
                                                      native=item['native'],scale=item['scale']);source='stream'
                            if submitted is not False:priority_seq=item['seq'];priority_stream_at=time.monotonic()
                        elif starved:
                            # Healthy stream but nothing usable for priority for 0.6 s
                            # (e.g. token transition): bounded own-detector fallback.
                            submitted=priority.submit(frame,stamp,submit_priority,candidates=None,native=native,scale=native_scale)
                            source='fallback'
                        else:
                            source='skipped_waiting'  # no second YOLOX while the stream is healthy
                            if priority_stream_at is None:priority_stream_at=time.monotonic()
                    else:
                        # Stream idle (not acquiring) or unhealthy (stale/error): bounded
                        # fallback to the comparator's own detector, rate-limited by the worker.
                        submitted=priority.submit(frame,stamp,submit_priority,candidates=None,native=native,scale=native_scale)
                        source='fallback' if acquiring and health['state']!='idle' else 'own'
                    if submitted is not False:self.priority_feed[source]+=1
                if tracker.box is not None:
                    result,score=tracker.update(frame)
                    raw_score=score
                    if anonymous.reference is not None:
                        score=continuity.evaluate(anonymous,frame,result,score,detected if detect_due else None,stamp)
                        if continuity.reseed is not None:
                            result=continuity.reseed;tracker.select(frame,result);head=None
                        anonymous_valid=score>=.35
                        if memory is not None and self.target_origin=='anonymous' and detect_due:
                            # Only a detector corroboration with the immutable lock (not a reseed,
                            # not a pose-change bridge) can become a recorded view.
                            corroborated=bool(continuity.confirmed==stamp and continuity.reseed is None
                                              and str(continuity.reason).startswith('Seguimiento corroborado'))
                            rec=memory.observe(scope_for(memory,gen,selected,self.priority_acquisition,world_now),frame,result,
                                               detected,stamp,corroborated)
                            self.appearance_memory_status=memory.status()
                            if rec is not None:
                                self.event('appearance_memory',appearance_kind=rec['kind'],label=rec['label'],
                                           human_identity=False,actor=None)
                        # Clear a previous hold immediately once fresh evidence
                        # supports walking; do not retain a .7s stop after recovery.
                        self.pilot.identity_hold_until=0. if anonymous_valid else time.monotonic()+.15
                        self.acquisition_state=continuity.reason
                    self.tracking_evidence=dict(raw_confidence=float(raw_score),motion_confidence=float(score),
                        reason=self.acquisition_state,detector_fresh=detect_due,stamp=stamp)
                    if score<.35:
                        if lost_since is None:lost_since=time.monotonic()
                    else:lost_since=None
                    anchor=self.anchor
                    close=(result[3]/frame.shape[0]>.25 and result[3]/max(1,result[2])>1.35)
                    owner=(gen,selected,getattr(self,'priority_acquisition',0),self.target_origin)
                    if owner!=gaze_owner:
                        # A new target never inherits the previous one's gaze.
                        gaze_smoother.reset();gaze_owner=owner;self.gaze={}
                        upper_framing.reset();framing_smoother.reset()
                    # The head/eye probe was fitted on Companion's avatar only: it is applied
                    # to the priority (Companion-appearance) target. Anonymous, manual and
                    # profile targets keep the 0.1.8 head path; a manual anchor wins.
                    companion_gaze=bool(self.target_origin=='priority' and self.head_assist and not self.manual_anchor and score>=.5)
                    if gaze is None and companion_gaze:gaze=self.gaze_locator()
                    if not companion_gaze and self.gaze:self.gaze={}
                    if companion_gaze and gaze is not None and gaze.model.ok:
                        # Gaze only moves WHERE to look inside the tracked box; the box,
                        # walking distance and any ascent decision never use it.
                        head=None
                        if time.monotonic()-last_gaze>=.2:
                            last_gaze=time.monotonic();t0=time.perf_counter()
                            res=gaze.locate(frame,result);self.gaze_ms=(time.perf_counter()-t0)*1000
                            fallback=(.5,.16 if result[3]/max(1,result[2])>=1.35 else .5)
                            anchor=gaze_smoother.update(res,result,stamp,fallback)
                            self.gaze=dict(face=res['face'],eyes_visible=res['eyes_visible'],confidence=res['confidence'],
                                           method=res['method'],reason=gaze_smoother.state,stamp=stamp,owner=owner)
                            r=res['head_radius'];hx,hy=res['head']
                            self.head_box=(hx-r,hy-r,2*r,2*r) if res['method']=='dino_probe' and res['confidence']>=.45 else None
                            self.head_state='Mirada: '+gaze_smoother.state
                        elif gaze_smoother.anchor is not None:anchor=gaze_smoother.anchor
                        self.inference_ms=tracker.ms+getattr(self,'gaze_ms',0.)*.2
                    elif self.head_assist and not self.manual_anchor and close and score>=.7:
                        if head is None:head=Tracker(self.cuda,self.model,net=tracker.net)
                        if head.box is None:head.select(frame,head_seed(result))
                        head_counter+=1
                        if head_counter%2==0:
                            hb,hs=head.update(frame);ha=head_anchor(result,hb,hs)
                            if ha is not None:
                                # Smooth relative anchor, never change distance box.
                                anchor=(anchor[0]*.7+ha[0]*.3,anchor[1]*.7+ha[1]*.3)
                                self.head_box=tuple(hb);self.head_state='Cabeza cercana · plantilla visual'
                            else:
                                head.box=None;self.head_box=None;self.head_state='Cabeza estimada · cuerpo conservado'
                        self.inference_ms=tracker.ms+head.ms*.5
                    else:
                        head=None;self.head_box=None
                        self.head_state='Mirada manual' if self.manual_anchor else 'Cabeza estimada · esperando cercanía'
                        self.inference_ms=tracker.ms
                    # Anonymous close torsos can clip the head out of view. This
                    # is a framing search, never an eye detector or flight cue.
                    framing=upper_framing.update(result,frame.shape,score)
                    if framing is not None and self.head_assist and not self.manual_anchor and not companion_gaze:
                        if framing_smoother.anchor is None:
                            framing_smoother.anchor=anchor;framing_smoother.stamp=stamp-.1
                        anchor=framing_smoother.update(None,result,stamp,framing)
                        self.head_box=None
                        self.head_state='Encuadre superior del objetivo · ojos no localizados'
                    else:
                        framing_smoother.reset()
                    observation=Observation(tuple(result),score,stamp,frame.shape[1],frame.shape[0],anchor)
                    pursuit_token=(gen,selected,self.priority_acquisition)
                    person_evidence=(dict(token=pursuit_token,stamp=stamp,confirmed_at=continuity.confirmed,
                        confidence=float(score),blocked=continuity.blocked)
                        if self.target_origin=='anonymous' and anonymous.reference is not None else {})
                    if target_supported(stamp,dict(target_origin=self.target_origin,token=pursuit_token,
                                                   person_evidence=person_evidence)):
                        geometry=body_geometry(result,frame.shape)
                        elev=elevation.update(frame,result,stamp,(gen,selected,self.priority_acquisition),
                                              tracking_ok=score>=.35 and lost_since is None,
                                              hud_layout=getattr(self,'hud_layout',None))
                    else:
                        geometry='unknown'
                        elev=elevation.reset('Sin persona corroborada para ascenso') if elevation.token is not None else elevation.last
                    with self.lock:
                        if gen==self.generation and selected==self.selection_revision and revision==self.model_revision:
                            self.obs=observation;self.priority_geometry=geometry;self.elevation=dict(elev)
                            self.person_evidence=person_evidence
                            if not self.manual_anchor:self.anchor=anchor
                    if lost_since is not None and time.monotonic()-lost_since>1.2 and session_matcher:
                        tracker.box=None;head=None;self.obs=None;auto_recovery=True;confirmation.reset();lost_since=None
                        self.gaze={}
                        anonymous.reset_recovery()
                        self.profile_state='Automático · recuperando la referencia elegida'
                    elif lost_since is not None and time.monotonic()-lost_since>1.2 and profile_key and self.profile_auto:
                        self.search_again();tracker.box=None;head=None;confirmation.reset();lost_since=None
                        continue
                # Optional detector only proposes an initial anonymous target. Never replaces a lock.
                self.detect_request=False
                if tracker.box is not None or self.profile_search:self.suggestions=[]
                if self.auto_acquire and self.pilot.mode!='Automático' and tracker.box is None and not self.profile_search and time.monotonic()-last_detect>.4:
                    from .vision import Detector
                    if detector is None:detector=Detector(self.cuda)
                    candidates=detector.detect(frame);last_detect=time.monotonic()
                    candidates,_,_=self.screen_overlay.filter(frame,stamp,gen,candidates)
                    # Stricter than 0.1.2: small/distant and low-confidence detections abstain.
                    candidates=[c for c in candidates if c[4]>=.82 and .16< c[3]/frame.shape[0]<.9 and c[2]/frame.shape[1]>.045]
                    proposal=acquisition.update(candidates,frame.shape,stamp)
                    self.suggestions=[]
                    if proposal:
                        with self.lock:
                            if gen==self.generation and selected==self.selection_revision and self.auto_acquire:
                                self.suggestions=[candidates[0]]
                                self.status='Candidato anónimo · pulsa su recuadro para confirmar'
                elif not self.auto_acquire and anonymous.reference is None:
                    detector=None;acquisition.reset();self.suggestions=[]
                from .native_tracking import recovery_requested
                native_recovery=recovery_requested(self,time.monotonic(),
                    lost=auto_recovery,has_reference=session_matcher is not None)
                auto_search=((self.pilot.mode=='Automático' or auto_recovery) and self.enabled) or native_recovery
                # New-person mode must not spend the frame's entire freshness
                # budget searching an unrelated stored profile first. Explicit
                # profile searches and recovery of the current owner keep priority.
                seek_profile=bool(self.profile_search or session_matcher or
                    (profile_key and (self.profile_auto or not self.auto_acquire)))
                # Anonymous recovery is detector-guided, not a full-image search
                # for one frozen pose. Manual/profile recovery remains unchanged.
                anonymous_search=(tracker.box is None and anonymous.reference is not None
                                  and auto_search and not self.profile_search)
                if anonymous_search and detect_due and self.target_origin!='priority':
                    proposal=anonymous.recover(frame,detected,stamp)
                    self.acquisition_state=self.profile_state=anonymous.reason
                    if anonymous.recovery_count:self.pilot.candidate_until=max(self.pilot.candidate_until,time.monotonic()+.65)
                    if proposal is not None:
                        with self.lock:
                            still_current=(gen==self.generation and selected==self.selection_revision and epoch==self.perception_epoch
                                and revision==self.model_revision and profile_rev==self.profile_revision
                                and self.enabled and not self.profile_search and 0<=time.monotonic()-stamp<.4)
                            if still_current:
                                tracker.select(frame,proposal);head=None;anonymous_valid=True
                                candidate_wait.confirmed(proposal,stamp)
                                continuity.seed(proposal,stamp,frame)
                                auto_recovery=False;lost_since=None;self.pilot.reset()
                                self.pilot.identity_hold_until=0.;self.pilot.search_walk_allowed=True
                                self.obs=Observation(proposal,.75,stamp,frame.shape[1],frame.shape[0],self.anchor)
                                self.status=self.profile_state=anonymous.reason
                                self.event('anonymous_recovered',box=proposal,confirmations=3,actor=None)
                                if memory is not None:memory.mark_recovered()
                            else:anonymous.last_verified=float('-inf');anonymous.reset_recovery()
                if self.target_origin!='priority' and not anonymous_search and tracker.box is None and (self.profile_search or auto_search) and seek_profile and (profile_key or session_matcher) and time.monotonic()-last_search>.6:
                    if profile_key and (profile_rev!=profile_revision or matcher is None):
                        matcher=ProfileMatcher(self.profile_store,profile_key);profile_revision=profile_rev;confirmation.reset()
                    current_matcher=session_matcher if auto_search and session_matcher else matcher
                    match=current_matcher.find(frame);last_search=time.monotonic()
                    if match and anonymous.reference is not None:
                        if not (0<=stamp-detection_stamp<.85 and anonymous.check(frame,match.box,detected,stamp)):
                            match=None
                    if match and auto_search and not native_recovery:
                        with self.lock:self.pilot.examine_candidate(time.monotonic())
                    # Feature matching can outlive the capture budget on CPU.
                    # Stale results must not accumulate confirmations or publish
                    # an observation, even when the ground pilot is disabled.
                    if not 0<=time.monotonic()-stamp<.4:match=None
                    confirmed=confirmation.update(match,stamp)
                    with self.lock:
                        if (gen==self.generation and selected==self.selection_revision and profile_rev==self.profile_revision
                            and epoch==self.perception_epoch and (self.profile_search or auto_search)
                            and 0<=time.monotonic()-stamp<.4
                            and (not native_recovery or recovery_requested(self,time.monotonic(),lost=auto_recovery,has_reference=session_matcher is not None))):
                            label='mi referencia temporal' if session_matcher else self.profile_name
                            self.profile_state=('Coincidencia visual '+label+' · '+str(min(3,confirmation.count))+'/3') if match else ('Buscando '+label+' · sin coincidencia inequívoca' if current_matcher.refs else label+': añade referencias en Perfiles')
                            self.status=self.profile_state
                            if confirmed and confirmed.sample['role']=='body':
                                # Initialize on the examined frame, not stale coordinates in a future capture.
                                tracker.select(frame,confirmed.box);head=None
                                if not (native_recovery and self.manual_anchor):
                                    self.manual_anchor=False
                                    self.anchor=(.5,.5 if confirmed.box[3]/max(1,confirmed.box[2])<1.35 else .16)
                                # A session reference must never restore the old
                                # distance after the user calibrated it again.
                                if session_matcher is None:
                                    self.pilot.target_height=max(.1,min(.9,confirmed.sample['target_height']))
                                resume=bool(auto_search and self.enabled and 0<=time.monotonic()-stamp<.4)
                                self.enabled=resume;self.pilot.reset();self.profile_search=False;auto_recovery=False
                                self.obs=Observation(tuple(confirmed.box),confirmed.score,stamp,frame.shape[1],frame.shape[0],self.anchor)
                                if session_matcher is None:
                                    session_matcher=ProfileMatcher.from_frame(frame,confirmed.box,self.pilot.target_height)
                                    self.target_origin='profile'
                                if anonymous.reference is not None:
                                    anonymous_valid=True;self.pilot.identity_hold_until=0.
                                    continuity.seed(confirmed.box,stamp,frame)
                                self.profile_state='Referencia de '+label+(' recuperada · acercamiento automático' if resume else ' encontrada · confirma y pulsa Iniciar')
                                self.status=self.profile_state;self.event('profile_match',profile=profile_key if self.target_origin=='profile' else None,origin=self.target_origin,sample=confirmed.sample['id'],score=confirmed.score)
                            elif confirmed:
                                self.profile_state='Cabeza de referencia localizada · marca cuerpo para seguir; no se cambia la distancia'
                                self.status=self.profile_state
                # A casual companion behind an obstacle need not monopolize the
                # session forever. Retire the APPROACH, not their personhood.
                approach_note=getattr(self,'approach_status',{})
                retire=blocked_approach.observe((gen,selected,epoch),time.monotonic(),approach_note,
                    eligible=bool(self.enabled and self.pilot.mode=='Automático' and self.auto_acquire
                        and self.target_origin=='anonymous' and tracker.box is not None and anonymous_valid
                        and not self.profile_search and not (profile_key and self.profile_auto)
                        and approach_note.get('eligible') and 0<=time.monotonic()-stamp<.35))
                if retire:
                    with self.lock:
                        if (gen==self.generation and selected==self.selection_revision and epoch==self.perception_epoch
                            and self.enabled and self.target_origin=='anonymous'
                            and not self.native_control.active and not self.native_control.chat
                            and not self.hand_hold.owns_motion and not self.wing_flight.owns_motion):
                            blocked_approach.defer(frame,tracker.box,stamp)
                            anonymous.reset();session_matcher=None;auto_recovery=False;anonymous_valid=False
                            tracker.box=None;head=None;self.obs=None;continuity.reset();new_target.reset()
                            self.target_origin=None;self.pilot.reset();self.pilot.identity_hold_until=0.
                            self.pilot.candidate_until=0.;self.pilot.attention=None;attention.reset()
                            self.event('anonymous_released',reason='blocked_approach_deferred_30s',actor=None)
                            self.acquisition_state='Acercamiento bloqueado · buscando otra compañía o ruta'
                # A changed avatar is not the old appearance. In opt-in new-person
                # mode, explicitly retire a lost anonymous lock ONLY after a new,
                # isolated figure has been stable. Never expire manual/profile locks.
                replacement=new_target.observe(anonymous,frame,detected if detect_due else None,stamp,
                    eligible=bool(self.enabled and self.pilot.mode=='Automático' and self.auto_acquire
                        and self.target_origin=='anonymous' and not self.profile_search
                        and not (profile_key and self.profile_auto)),
                    tracking=bool(tracker.box is not None and anonymous_valid))
                if new_target.candidate.pending:
                    # Let the already-confirming new figure stay in view while
                    # deciding to retire the previous anonymous reference.
                    self.pilot.candidate_until=max(self.pilot.candidate_until,time.monotonic()+.65)
                if replacement is not None:
                    with self.lock:
                        if (gen==self.generation and selected==self.selection_revision and revision==self.model_revision
                            and epoch==self.perception_epoch
                            and profile_rev==self.profile_revision and self.enabled and self.auto_acquire
                            and self.pilot.mode=='Automático' and self.target_origin=='anonymous'
                            and not self.profile_search and not (self.profile_id and self.profile_auto)
                            and 0<=time.monotonic()-stamp<.4):
                            anonymous.reset();session_matcher=None;auto_recovery=False
                            candidate_wait.confirmed(replacement,stamp)
                            tracker.box=None;head=None;self.obs=None;continuity.reset()
                            self.target_origin=None;self.pilot.identity_hold_until=0.
                            self.event('anonymous_released',reason='prolonged_loss_new_candidate',actor=None)
                            self.acquisition_state='Referencia anterior ausente · seleccionando persona nueva'
                # Known profile matches get first opportunity. Explicit strict-profile search
                # never falls back to strangers; a live/session/manual lock never changes owner.
                automatic_new=can_acquire(self.enabled,self.pilot.mode,self.auto_acquire,
                    session_matcher is not None,self.profile_search,bool(profile_key and self.profile_auto))
                from .blocked_approach import approach_unavailable
                route_blocked=approach_unavailable(getattr(self,'approach_status',{}),self.spatial_status,time.monotonic())
                initial_acquire=bool(tracker.box is None and automatic_new and confirmation.count==0
                    and not self.native_control.chat and not self.native_control.active and not route_blocked)
                if route_blocked and tracker.box is None and automatic_new:
                    anonymous.clear_confirmation();self.pilot.candidate_until=0.
                    self.acquisition_state='Obstáculo frontal próximo · buscando encuadre antes de elegir compañía'
                attention_allowed=bool(initial_acquire or (anonymous_search and self.auto_acquire
                    and self.enabled and self.pilot.mode=='Automático' and self.target_origin=='anonymous'
                    and not self.profile_search and not (self.profile_id and self.profile_auto))) and not route_blocked
                if not attention_allowed:
                    if attention_enabled:attention.reset()
                    self.pilot.attention=None
                attention_enabled=attention_allowed
                attention_frame=frame;attention_stamp=stamp
                attention_candidates=blocked_approach.choices(frame,detected,stamp) if attention_allowed and detect_due else None
                proposal_token=(gen,selected,revision_needed,profile_rev,epoch)
                stream_item=self.people_stream.take(proposal_token,getattr(self,'proposal_consumed',float('-inf'))) if initial_acquire else None
                if initial_acquire and stream_item is not None:
                    proposal_stamp=stream_item['stamp'];proposal_frame=stream_item['frame']
                    self.proposal_consumed=proposal_stamp
                    candidates=blocked_approach.choices(proposal_frame,stream_item['candidates'],proposal_stamp);reviewed=stream_item['review']
                    age=time.monotonic()-proposal_stamp
                    self.acquisition_review={**reviewed,'stamp':proposal_stamp,'age_s':round(age,3),'worker_ms':stream_item['ms']}
                    attention_candidates=candidates
                    attention_frame=proposal_frame;attention_stamp=proposal_stamp
                    proposal=anonymous.acquire(proposal_frame,candidates,proposal_stamp,
                        reviewed=blocked_approach.choices(proposal_frame,reviewed['reviewed'],proposal_stamp))
                    self.acquisition_state=anonymous.reason
                    if anonymous.pending:
                        # Stop briefly so four confirmations concern a stable view.
                        self.pilot.candidate_until=max(self.pilot.candidate_until,time.monotonic()+.65)
                    if proposal is not None:
                        with self.lock:
                            still_current=(gen==self.generation and selected==self.selection_revision and revision==self.model_revision
                                and self.perception_epoch==proposal_token[-1]
                                and not approach_unavailable(getattr(self,'approach_status',{}),self.spatial_status,time.monotonic())
                                and self.enabled and self.auto_acquire and self.pilot.mode=='Automático'
                                and not self.native_control.chat and not self.native_control.active
                                and not self.profile_search and not (self.profile_id and self.profile_auto)
                                and profile_rev==self.profile_revision and 0<=time.monotonic()-proposal_stamp<.4)
                            if still_current:
                                session_matcher=self.seed_visual_target(tracker,proposal_frame,proposal);head=None
                                candidate_wait.confirmed(proposal,proposal_stamp)
                                self.target_origin='anonymous'
                                self.priority_acquisition+=1  # new owner must not inherit an ascent episode
                                self.pilot.reset();self.pilot.search_walk_allowed=True
                                self.pilot.orient_new_person(proposal,proposal_frame.shape[1])
                                anonymous_valid=True;lost_since=None
                                continuity.seed(proposal,proposal_stamp,proposal_frame)
                                self.obs=Observation(proposal,.75,proposal_stamp,proposal_frame.shape[1],proposal_frame.shape[0],self.anchor)
                                self.status=self.profile_state='Persona nueva elegida · sin identidad asignada'
                                self.event('anonymous_acquired',box=proposal,confirmations=anonymous.count,actor=None,
                                    seed_age_s=round(time.monotonic()-proposal_stamp,4))
                                if memory is not None:
                                    memory.begin(scope_for(memory,gen,selected,self.priority_acquisition,world_now),proposal_frame,proposal,
                                                 proposal_stamp,anonymous.reference,anonymous.part_reference,
                                                 world_known=SOURCE_KIND=='vrchat' and world_now is not None,source=SOURCE_KIND)
                                    seen,why=memory.recognize(proposal_frame,proposal,candidates)
                                    self.appearance_memory_status=dict(memory.status(),reencounter=seen,reason=why)
                                    if seen is not None:
                                        # Observation only: no motion, no re-seed, no distance change.
                                        self.event('appearance_reencounter',label=seen['label'],score=seen['score'],
                                                   human_identity=False,actor=None)
                            else:anonymous.reset()
                elif tracker.box is None and not automatic_new and anonymous.reference is None:
                    anonymous.clear_confirmation()
                if attention_allowed and attention_candidates is not None:
                    hint=attention.observe(attention_frame,attention_stamp,attention_candidates,moving=any(abs(a)>.01 for a in self.axes))
                    with self.lock:
                        current=(gen==self.generation and selected==self.selection_revision
                            and revision==self.model_revision and tracker.box is None
                            and self.enabled and self.pilot.mode=='Automático' and self.auto_acquire
                            and not self.profile_search and not (self.profile_id and self.profile_auto)
                            and (session_matcher is None or self.target_origin=='anonymous')
                            and not self.native_control.chat and not self.native_control.active)
                        self.pilot.attention=hint if current else None
                        self.pilot.attention_reason=attention.reason if current else ''
                    # Budget only the WAIT, never delete people or suppress a
                    # completed recovery. All detector/flight lists stay intact.
                    if current and 0<=time.monotonic()-attention_stamp<.4:
                        from .elevation import small_gray
                        from .tracking_continuity import ego_shift
                        token=(gen,selected,epoch,self.target_origin)
                        pending=[]
                        if hint is not None:pending.append(hint.box)
                        for obj,box_name,stamp_name in ((anonymous,'previous','stamp'),
                                (anonymous,'recovery_box','recovery_stamp'),
                                (new_target.candidate,'previous','stamp')):
                            b=getattr(obj,box_name,None);s=getattr(obj,stamp_name,None)
                            if b is not None and s is not None and abs(s-attention_stamp)<.01:pending.append(b)
                        gray=small_gray(attention_frame);shift=None
                        with self.lock:
                            wait_command=self._candidate_command;self._candidate_command=(0.,0.,0.)
                        if wait_token==token and wait_stamp is not None and 0<attention_stamp-wait_stamp<.5:
                            eg=ego_shift(wait_gray,gray,list(attention_candidates),attention_frame.shape)
                            if eg is not None and eg[2]:shift=eg[:2]
                        events=candidate_wait.observe(token,attention_stamp,pending=pending,
                            figures=attention_candidates,now=time.monotonic(),shift=shift,
                            moving=any(abs(a)>.01 for a in wait_command))
                        wait_gray=gray;wait_stamp=attention_stamp;wait_token=token
                        if pending and not candidate_wait.any_wait_allowed(pending,attention_stamp):
                            self.pilot.candidate_until=0.;self.pilot.attention=None
                        if hint is not None and not candidate_wait.may_wait(hint.box,attention_stamp):
                            self.pilot.attention=None
                        self.candidate_wait_status=candidate_wait.status(attention_stamp)
                        for ev in events:
                            if ev.get('event')=='candidate_expired':self.event('candidate_wait_expired',**ev)
                count+=1;elapsed=time.monotonic()-started
                if elapsed>=2:self.fps=count/elapsed;count=0;started=time.monotonic()
                self.shutdown.wait(.003)
            except Exception as exc:
                self.error='Visión: '+str(exc);self.enabled=False;self.ready=False
                self._end_intent('vision_exception: '+type(exc).__name__,self.error)
                self.event('vision_error',error=str(exc));tracker=None;self.shutdown.wait(2)

    def resource_loop(self):
        while not self.shutdown.is_set():
            try:
                raw=subprocess.run(['nvidia-smi','--query-gpu=memory.used,memory.free','--format=csv,noheader,nounits'],
                    capture_output=True,text=True,timeout=3,creationflags=subprocess.CREATE_NO_WINDOW,check=True).stdout
                used,free=map(int,raw.strip().splitlines()[0].split(','))
                self.metrics=dict(used_mb=used,free_mb=free,resource_ok=free>=2048,stamp=time.monotonic())
            except Exception:self.metrics['resource_ok']=False
            self.shutdown.wait(2)

    def _disconnect(self):
        self.pause(reason='disconnect')
        if self.pipe:
            try:self.pipe.send({'kind':'stop'})
            except (OSError,EOFError):pass
        if self.driver:
            self.driver.join(1)
            if self.driver.is_alive():self.driver.terminate();self.driver.join(1)
        if self.pipe:self.pipe.close()
        self.pipe=None;self.driver=None;self.enabled=False
        self.driver_status={'state':'disconnected','neutral':True}

    def control_loop(self):
        from .driver import worker
        from . import native
        lastlog=0.
        while not self.shutdown.is_set():
            try:
                if self.disconnect_request:self.disconnect_request=False;self._disconnect()
                if self.connect_request:
                    self.connect_request=False
                    if live_source(self.source) and self.pipe is None:
                        parent,child=mp.Pipe();self.pipe=parent
                        self.driver=mp.get_context('spawn').Process(target=worker,args=(child,self.source[1],os.getpid()),daemon=True)
                        self.driver.start();child.close();self.driver_status={'state':'connecting','neutral':True}
                if self.pipe:
                    while self.pipe.poll():
                        self.driver_status=self.pipe.recv()
                        if self.driver_status.get('state')=='error':
                            self.error=self.driver_status.get('message','Mando no disponible');self.enabled=False
                            self._end_intent('driver_error',self.error)
                now=time.monotonic();obs=self.obs
                # 26736: per-iteration defaults; the routing block below sets the real values.
                flight_ready=False;flight_authorized=False
                source_live=live_source(self.source)
                focus=source_live and native.control_focus(self.source[1])
                resource=self.metrics['resource_ok'] and now-self.metrics['stamp']<6
                frame_fresh=0<=now-self.frame_stamp<.4
                frozen=source_live and now-self.last_change>3
                ui_fresh=0<=now-self.ui_stamp<.7
                if native.U.GetAsyncKeyState(0x77)&0x8000:self.pause(reason='F8');self.disconnect_request=True
                active_now=bool(self.enabled or self.reflex_session)
                if active_now and not self._active_seen and not self._resumed_flag:
                    # A new EXPLICIT start (UI Iniciar, MCP intent; never an automatic
                    # resume) replaces an old suspension/end and opens a new retry budget.
                    dropped=self.intent.clear()
                    if dropped['previous_state']!='idle' or dropped['suspensions']:
                        self.event('session_budget_reset',**dropped)
                self._resumed_flag=False;self._active_seen=active_now
                driver_ok=self.driver_status.get('state')=='ready' and bool(self.driver_status.get('isolated'))
                if (self.enabled or self.reflex_session) and not driver_ok and self.driver_status.get('state')!='connecting':
                    self.error='Mando sin aislamiento o no disponible'
                    self.pause(reason='driver_unavailable')
                # Losing focus requires an explicit new start, no surprise resume.
                if (self.enabled or self.reflex_session) and (not focus or frozen or not frame_fresh or not ui_fresh or not resource):
                    text=('GFN perdió el foco' if not focus else 'Imagen congelada' if frozen else
                        'Captura interrumpida' if not frame_fresh else 'Interfaz sin latido' if not ui_fresh else 'Reserva de GPU insuficiente')
                    # Field 26695: capture/UI-heartbeat gaps suspend. The latter
                    # also occurred during the user's continuing test (14:08).
                    # Focus, GPU reserve and actual exceptions remain terminal.
                    if focus and resource and driver_ok:
                        self.suspend(now,'frozen' if frozen else 'stale_capture' if not frame_fresh else 'ui_heartbeat',text)
                    else:
                        self.error=text;self.pause(reason='guard: '+text);self.error=text
                elif self.intent.suspended:
                    terminal=('GFN perdió el foco' if not focus else 'Reserva de GPU insuficiente' if not resource
                              else 'Mando sin aislamiento' if self.driver_status.get('state')=='ready' and not driver_ok
                              else 'Mando no disponible' if self.driver_status.get('state') not in ('ready','connecting')
                              else 'Visión no disponible' if not self.ready
                              else 'Fuente o selección cambiada' if (self.intent.intent or {}).get('generation')!=self.generation
                                   or (self.intent.intent or {}).get('selection')!=self.selection_revision
                              else 'Modo cambiado' if (self.intent.intent or {}).get('mode')!=self.pilot.mode
                              else 'Suspensión demasiado larga' if self.intent.expired(now) else None)
                    if terminal:self.error=terminal;self.pause(reason=terminal)
                    elif self.intent.observe(now,bool(frame_fresh and not frozen and ui_fresh and driver_ok
                                                      and self.driver_status.get('neutral') and self._last_packet_neutral),
                                             self.frame_stamp):
                        self._resume(now)
                explore_routed=False
                with self.lock:
                    # A GUI selection/pause may have changed the observation
                    # after this tick began. Never hand off using that old copy.
                    obs=self.interaction.current_observation(self.obs)
                    enabled=self.enabled and self.driver_status.get('state')=='ready'
                    remote=self.native_control
                    guard=bool(source_live and focus and not frozen and frame_fresh and ui_fresh and resource
                               and self.driver_status.get('state')=='ready' and self.driver_status.get('isolated'))
                    if remote.intent:
                        intent=remote.intent
                        if not guard or now>intent['deadline'] or self.selection_revision!=intent['revision']:
                            remote.intent=None;remote.last_note='Seguimiento no iniciado: evidencia o selección cambió'
                        elif obs and obs.confidence>=.35 and 0<=now-obs.stamp<.35:
                            self.pilot.reset();self.enabled=enabled=True;remote.intent=None
                            remote.last_note='Objetivo marcado: seguimiento activo'
                    token=(self.source,self.generation)
                    self.native_posture.tick(self,now,guard,self.native_body_permission,token)
                    flight_guard_reason=next((key for key,ok in (
                        ('guard.source',source_live),('guard.focus',focus),('guard.frozen',not frozen),
                        ('guard.frame',frame_fresh),('guard.ui',ui_fresh),('guard.resource',resource),
                        ('guard.driver',self.driver_status.get('state')=='ready' and self.driver_status.get('isolated'))) if not ok),'guard.unavailable')
                    flight_packet=self.native_flight.tick(self,now,guard,self.native_body_permission,token,flight_guard_reason)
                    manual_busy=bool(remote.active or self.native_flight.active)
                    active_command=remote.receipts.get(remote.active,{}).get('command',{})
                    if active_command.get('takeoff')=='voice':
                        from .native_body import ready_for_flight
                        if not ready_for_flight(self,now):
                            remote.cancel(now,'Vuelo solicitado interrumpido: preparación/sensores sin confirmar')
                    if (active_command.get('travel') and self.touch.fresh(now) and any(self.touch.values)):
                        remote.cancel(now,'Contacto durante avance largo')
                    manual=remote.tick(now,guard,self.driver_status)
                    if self.native_flight.active:manual=flight_packet
                    manual_source='manual_mcp' if manual else None
                    wing_owned=self.wing_flight.owns_motion
                    grip_owned=self.hand_hold.owns_motion
                    # Retain routing across missing frames: unknown is not legacy mode.
                    grip_mode=bool(self.hand_hold.sample and self.hand_hold.sample.enabled)
                    busy=manual_busy or remote.chat or bool(remote.intent) or self.native_stationary_lock
                    head_was=self.interaction.engaged
                    # 0.1.11: in «Quieta · tacto activo» the 4 s head gesture pauses or
                    # resumes ONLY the contact reflexes. It never sets enabled (never
                    # starts Automático); busy (manual/chat) still disables gestures.
                    quiet=bool(self.reflex_session and not self.enabled)
                    changed=self.interaction.tick(now,(enabled or quiet) and guard,self.touch.fresh(now),
                        bool(self.touch.values[0]),busy)
                    if changed and quiet:
                        self.interaction.status=('Reflejos de tacto en pausa suave · cabeza 4 s y soltar para reanudar'
                                                 if self.interaction.soft_paused else 'Reflejos de tacto reanudados · quieta, sin paseo')
                        self.event('reflex_soft_pause',paused=self.interaction.soft_paused,source='head-gesture')
                    if changed or (head_was and not self.interaction.engaged):
                        self.pilot.reset();self.interaction.handoff(now)
                    gesture_block=self.interaction.soft_paused or self.interaction.engaged
                    grip_packet=self.hand_hold.tick(now,guard and enabled and not gesture_block,self.driver_status,
                        self.pilot.mode,busy,flight_allowed=self.wing_flight.enabled)
                    phase=self.hand_hold.phase;previous_phase=getattr(self,'_grip_phase',None)
                    if phase!=previous_phase:
                        self._grip_phase=phase
                        # Idle indicator flicker is counted in hud stats, not logged per frame.
                        if {phase,previous_phase}-{'available','signal_lost_idle',None}:
                            self.event('grip_transition',previous=previous_phase,phase=phase,reason=self.hand_hold.reason,
                                       owns_motion=self.hand_hold.owns_motion)
                        if phase=='holding' and previous_phase not in ('holding','ready'):self.semantic.add('grip_started','mano '+str(self.hand_hold.side))
                        elif previous_phase in ('holding','ready') and phase!='holding' and phase!='ready':
                            self.semantic.add('grip_released',phase)
                        if phase=='takeoff_request':self.semantic.add('takeoff_requested','despegue por mano (70 saltos)')
                    if grip_mode:
                        self.wing_flight.cancel(now,'Modo de agarre · mando clásico suspendido')
                        wing_packet=None
                    else:
                        wing_packet=self.wing_flight.tick(now,guard and enabled and not gesture_block,self.touch.values,
                            self.touch.fresh(now),self.driver_status,self.pilot.mode,busy)
                    if (wing_owned and not grip_mode and not self.wing_flight.owns_motion) and not busy:
                        self.pause(reason='wing_flight_released');enabled=False
                    if grip_owned and not self.hand_hold.owns_motion and not busy:
                        # Keep session/mode/target, never the old motion command.
                        self.pilot.reset();self.interaction.handoff(now)
                    obs=self.interaction.current_observation(obs)
                    handoff_wait=self.interaction.waiting(self.frame_stamp,obs)
                    interaction_block=gesture_block or handoff_wait
                    ascent=self.visual_ascent;ascent_owned=ascent.owns_motion
                    gs=self.hand_hold.sample
                    pose_status=self.pose.status(now) if hasattr(self,'pose') else {}
                    self.spatial_status=self._merged_spatial(now,pose_status)
                    from .spatial_memory.runtime import ray_context
                    self.spatial_status['_context']=ray_context(self,now)
                    # Measured pitch is the screen-layer filter's second, texture-free turn evidence.
                    overlay=self.screen_overlay;overlay.note_pose(now,pose_status)
                    for change in overlay.pop_transitions():self.event('screen_overlay',**change)
                    budget=self.flight_budget
                    spatial_bound=self._spatial_bound()
                    budget.observe(now,pose_status,source=(self.source,self.generation),spatial_bound=spatial_bound)
                    budget.observe_support(now,self.spatial_status,self.driver_status,self.axes)
                    from .capture_context import snapshot as capture_snapshot, support_observation
                    from .spatial_memory.runtime import current_context, live_epoch
                    self.cabin_support_observation=support_observation(self,now,capture_snapshot(self,now),live_epoch(*current_context(self)))
                    # 26736 addendum: only FRESH contradicting samples revoke (a decode gap does not).
                    consent=self.auto_flight_consent;cws=self.wing_flight.sample
                    if consent.observe(now,(self.source,self.generation),pose_status,
                            dict(fresh=self.wing_flight.fresh(now),prepared=bool(cws and cws.prepared),mode=cws.mode if cws else None),
                            dict(fresh=self.hand_hold.fresh(now),prepared=bool(gs and gs.prepared))):
                        self.event('auto_flight_consent',requested=None,error=None,**consent.status_dict(now))
                    auto_consent=consent.active((self.source,self.generation))
                    ascent_packet=ascent.tick(now,dict(budget=budget,auto_consent=auto_consent,session_enabled=enabled,guard=guard,mode=self.pilot.mode,busy=busy,
                        interaction_block=interaction_block,
                        grip_in_progress=bool(self.hand_hold.in_progress() or self.hand_hold.owns_motion),
                        wing_owned=self.wing_flight.owns_motion,flight_allowed=self.wing_flight.enabled,
                        grip=dict(fresh=self.hand_hold.fresh(now,allow_decode_gap=True),armed=bool(gs and gs.armed),
                                  prepared=bool(gs and gs.prepared)),
                        target_origin=self.target_origin,token=(self.generation,self.selection_revision,self.priority_acquisition),
                        person_evidence=getattr(self,'person_evidence',{}),
                        obs=obs,elevation=self.elevation,geometry=self.priority_geometry,
                        pose=pose_status,
                        contact=bool(self.touch.fresh(now) and any(self.touch.values)),
                        target_height=self.pilot.target_height,ambiguous_stamp=self.priority_state.get('ambiguous_at'),
                        driver=self.driver_status))
                    if ascent.owns_motion and not ascent_owned:
                        self.semantic.add('takeoff_requested','ascenso visual');self.event('visual_ascent',**ascent.status_dict())
                    # 26736: each dated verification result (success or not) is logged once.
                    verification=getattr(ascent,'last_verification',None) or {}
                    if verification.get('stamp')!=getattr(self,'_ascent_verification_stamp',None):
                        self._ascent_verification_stamp=verification.get('stamp')
                        if ascent.owns_motion:self.event('visual_ascent',**ascent.status_dict())
                    if ascent_owned and not ascent.owns_motion:
                        # 26736: an unverified takeoff is a finished sequence with unknown
                        # physical result, not a safety cancellation; the detail says which.
                        cancelled=bool(ascent.history and ascent.history[-1][1].endswith('cancelled'))
                        self.semantic.add('takeoff_cancelled' if cancelled else 'takeoff_finished',
                                          'ascenso visual · '+ascent.status)
                        self.event('visual_ascent',**ascent.status_dict())
                        if not busy:
                            # Return to the walk only with a newer observation, never old motion.
                            self.pilot.reset();self.interaction.handoff(now)
                    # 26704: target-free aerial initiative. Re-checks every precondition
                    # each tick; contact/gesture/chat/manual/grip/wings/ascent win and cancel.
                    from .automatic import SearchDirectionMemory
                    if not hasattr(self,'search_direction'):self.search_direction=SearchDirectionMemory()
                    direction_token=(self.generation,self.selection_revision,self.priority_acquisition,self.pilot.mode,self.target_origin)
                    self.search_direction.observe(obs if self.target_origin in ('priority','anonymous') else None,
                        self.elevation,direction_token,now)
                    nearby_loss=self.search_direction.nearby_loss(now)
                    self.pilot.nearby_loss=(nearby_loss if enabled and guard and not busy and not interaction_block
                        and not self.hand_hold.owns_motion and not self.wing_flight.owns_motion and not ascent.owns_motion else None)
                    explorer=self.air_explore;explore_was=explorer.owns_motion
                    ws=self.wing_flight.sample
                    stream=getattr(self,'people_stream',None)
                    # Same token as capture_loop's PersonStream.submit: results from another
                    # source, selection, model, profile or perception epoch never count.
                    stream_token=(self.generation,self.selection_revision,self.model_revision,
                                  self.profile_revision,getattr(self,'perception_epoch',0))
                    people_evidence=stream.people_evidence(stream_token) if stream is not None else None
                    tracking_healthy=(getattr(stream,'tracking_healthy',lambda *_:False)(stream_token,now)
                                      if stream is not None else False)
                    people_health=('ok' if tracking_healthy or (people_evidence is not None and people_evidence.get('source')=='tracking')
                                   else stream.health().get('state') if stream is not None else None)
                    explore_packet,explore_axes=explorer.tick(now,dict(budget=budget,auto_consent=auto_consent,
                        flight_allowed=self.wing_flight.enabled,session_enabled=enabled,mode=self.pilot.mode,
                        suspended=self.intent.suspended,guard=guard,busy=busy or bool(remote.active),
                        interaction_block=interaction_block,
                        grip_in_progress=bool(self.hand_hold.in_progress() or self.hand_hold.owns_motion),
                        wing_owned=self.wing_flight.owns_motion,ascent_owned=ascent.owns_motion,
                        wing=dict(fresh=self.wing_flight.fresh(now),armed=bool(ws and ws.armed),
                                  prepared=bool(ws and ws.prepared),mode=ws.mode if ws else None),
                        # Both HUD channels must describe the same current preparation.
                        grip=dict(fresh=self.hand_hold.fresh(now),enabled=bool(gs and gs.enabled),
                                  armed=bool(gs and gs.armed),prepared=bool(gs and gs.prepared),
                                  hands=bool(gs and (gs.left or gs.right or gs.posed_left or gs.posed_right))),
                        contact=bool(self.touch.fresh(now) and any(self.touch.values)),
                        # A FRESH sighting or a real pending selection, not a remembered
                        # identity: a retained origin with an old observation is no person.
                        target_present=bool(self.pending_box is not None or (obs is not None and 0<=now-obs.stamp<1.)),
                        candidate_active=bool(nearby_loss is not None or self.pilot.attention is not None or now<self.pilot.candidate_until),
                        stream_state=people_health,
                        people=people_evidence,
                        pose=pose_status,
                        spatial=self.spatial_status,spatial_bound=spatial_bound,
                        scene=getattr(self.pilot,'scene',None),
                        context_token=stream_token,
                        search_cycles=getattr(self.pilot,'search_cycle',0),scan_direction=getattr(self.pilot,'last_direction',1) or 1,
                        camera_floor=self.pilot.camera_floor,driver=self.driver_status))
                    if explorer.state!=self._explore_state:
                        self._explore_state=explorer.state
                        self.event('air_explore',**explorer.status_dict(now))
                        if explorer.owns_motion and not explore_was:
                            self.semantic.add('explore_started','exploración libre sin objetivo · control por Y relativa, no distancia al suelo')
                    if explore_was and not explorer.owns_motion:
                        outcome=(explorer.last_episode or {}).get('outcome')
                        self.semantic.add('explore_cancelled' if outcome=='cancelado' else 'explore_finished',
                                          str(outcome)+' · '+str((explorer.last_episode or {}).get('detail','')))
                        if not busy:
                            # Back to ground behaviour only with a newer observation; no blind walk.
                            self.pilot.reset();self.interaction.handoff(now)
                    self.pilot.view_stamp=self.frame_stamp
                    # Ascent/tour completion above can hand off within this
                    # tick, after the earlier guard was computed.
                    obs=self.interaction.current_observation(obs)
                    handoff_wait=self.interaction.waiting(self.frame_stamp,obs)
                    interaction_block=gesture_block or handoff_wait
                    self.pilot.view_live=bool(source_live and frame_fresh and not frozen and self.ready)
                    # A lost target after takeoff permits looking, not terrestrial
                    # exploration until the HUD confirms ground continuously.
                    ground_sample=(gs if self.hand_hold.fresh(now) else self.wing_flight.sample
                                   if self.wing_flight.fresh(now) else None)
                    flight_requested=any(p and p.get('flight') for p in (manual,grip_packet,wing_packet,ascent_packet,explore_packet))
                    # After an exploration episode blind ground walking stays off for a while,
                    # whatever the Grounded bit says (it is not proof of landing).
                    self.pilot.air_search_only=bool(self.air_search.update(now,flight_requested,
                        getattr(ground_sample,'grounded',None),getattr(ground_sample,'stamp',None))
                        or explorer.walk_hold(now))
                    # Remember perception across hand/flight handoffs, not the
                    # interrupted pitch sequence. An explicit pause clears it.
                    direction_ready=bool(enabled and guard and self.pilot.mode=='Automático'
                        and self.target_origin in ('priority','anonymous') and not interaction_block and not busy
                        and not self.hand_hold.owns_motion and not self.wing_flight.owns_motion and not ascent.owns_motion)
                    direction_hint=self.search_direction.available(now) if direction_ready else None
                    if direction_hint is not None and self.pilot.vertical_started is None:
                        self.pilot.high_target_stamp=direction_hint
                    reactive=bool((enabled or self.reflex_session) and guard and not manual_busy and not interaction_block)
                    self.pilot.ground_context=dict(token=direction_token,pose=pose_status,
                        grounded=getattr(ground_sample,'grounded',None),ground_stamp=getattr(ground_sample,'stamp',None),
                        allowed=bool(enabled and guard and not busy and not interaction_block
                            and not self.pilot.air_search_only and not self.hand_hold.owns_motion
                            and not self.wing_flight.owns_motion and not ascent.owns_motion
                            and not explorer.owns_motion and budget.state=='none'
                            and not flight_requested and not (self.touch.fresh(now) and any(self.touch.values))))
                    from .spatial_receiver import front_veto
                    self.pilot.spatial_blocked=front_veto(self.spatial_status,now)
                    self.axes,self.touch_looking=arbitrate(self.pilot,self.touch,obs,now,reactive,source_live,self.touch_looking)
                    if direction_hint is not None and self.pilot.vertical_started is not None:
                        self.search_direction.consume()
                    if not enabled and not self.touch_looking:self.axes=self.pilot.neutral('Mando neutro · tacto activo')
                    # A close face/torso view establishes appearance, not whole-body
                    # distance. 0.1.9: decided by the OBSERVED geometry of the tracked
                    # box, not by which gallery reference (body/upper) matched.
                    # Contact/manual/flight routing below retains its precedence.
                    if (self.target_origin=='priority' and not distance_usable(getattr(self,'priority_geometry','unknown'))
                            and not self.touch_looking):
                        self.axes=(0.,self.axes[1],self.axes[2]);self.pilot.jump=False;self.pilot.running=False
                    # The same close-view uncertainty also exists for anonymous
                    # people. Do not interpret a head/torso crop as retreating.
                    # Manual, contact and flight routing below keep precedence.
                    if (obs is not None and 0 <= now-obs.stamp <= .35 and obs.confidence>=.35 and not self.touch_looking and
                            close_partial(obs.box,(obs.height,obs.width))):
                        self.axes=distance_guard(self.axes,obs.box,(obs.height,obs.width))
                        self.pilot.jump=False;self.pilot.running=False
                        if enabled:self.pilot.state='Contigo · vista parcial, distancia no estimable'
                    touch_axes=self.axes if self.touch_looking else None
                    self.touch_hold=False
                    strafe=0.
                    if enabled and now<self.maneuver_until and not self.touch_looking:
                        strafe=self.maneuver_strafe;self.axes=(0.,0.,0.);self.pilot.jump=False
                        self.pilot.state='Maniobra lateral acotada · requiere nueva observación'
                    elif not enabled or self.touch_looking:self.maneuver_until=0.
                    reflex=self.touch.reflex.output(now,bool(reactive and self.touch.allow_reflex and self.touch.fresh(now)),self.pilot.occasional_jumps)
                    if reflex is not None:
                        self.pilot.neutral('Contacto · reflejo y distancia');self.axes=(reflex.forward,touch_axes[1] if touch_axes is not None else 0.,0.)
                        strafe=reflex.strafe;self.pilot.jump=reflex.jump;self.maneuver_until=0.
                    if remote.chat and reflex is None and not self.touch_looking:
                        # Conversation is stationary except explicitly enabled fresh contact reflexes.
                        self.axes=remote.idle(now,guard,(0.,self.axes[1],self.axes[2]))
                        strafe=0.;self.pilot.jump=False;reflex=None
                    if manual_busy:
                        self.axes=manual['axes'] if manual else (0.,0.,0.)
                        strafe=manual['strafe'] if manual else 0.;self.pilot.jump=bool(manual and manual['jump'])
                        self.touch_looking=False;reflex=None
                        self.pilot.state='Control nativo MCP' if manual else 'Control nativo: soltando mando'
                    if self.wing_flight.owns_motion and not manual_busy:
                        self.pilot.neutral(self.wing_flight.status);self.axes=(0.,0.,0.);strafe=0.
                        self.pilot.jump=False;reflex=None;touch_axes=None;self.touch_looking=False
                        self.touch.turn_until=0.;self.touch.reflex.clear();self.maneuver_until=0.
                        manual=wing_packet;manual_source='alas'
                    if self.hand_hold.owns_motion and not busy:
                        # Exclusive routing, including invalid samples: suppress stale chase/reflexes.
                        self.pilot.neutral(self.hand_hold.status)
                        self.axes=grip_packet['axes'] if grip_packet else (0.,0.,0.)
                        strafe=grip_packet['strafe'] if grip_packet else 0.
                        self.pilot.jump=False;reflex=None;touch_axes=None;self.touch_looking=False
                        self.touch.turn_until=0.;self.touch.reflex.clear();self.maneuver_until=0.
                        manual=grip_packet
                        manual_source='despegue_mano' if grip_packet and grip_packet.get('flight') else 'agarre'
                    if (ascent.owns_motion and not busy and not self.hand_hold.owns_motion
                            and not self.wing_flight.owns_motion):
                        # Keep looking at Companion (yaw/pitch) while the bounded pulse
                        # train runs; never walk, strafe, jump or react to contact.
                        self.pilot.state=ascent.status
                        self.axes=(0.,0.,0.) if self.touch_looking else (ascent.follow_axes(self.axes) if ascent.follow else (0.,self.axes[1],self.axes[2]))
                        strafe=0.;self.pilot.jump=False;reflex=None;touch_axes=None
                        self.touch.turn_until=0.;self.touch.reflex.clear();self.maneuver_until=0.
                        manual=ascent_packet;manual_source='ascenso_visual'
                    if (explorer.owns_motion and not busy and not self.hand_hold.owns_motion
                            and not self.wing_flight.owns_motion and not ascent.owns_motion):
                        # Owned also while neutral/observing: the pilot cannot walk meanwhile.
                        self.pilot.neutral(explorer.status)
                        self.axes=explore_axes or (0.,0.,0.);strafe=0.;self.pilot.jump=False
                        reflex=None;touch_axes=None;self.touch_looking=False
                        self.touch.turn_until=0.;self.touch.reflex.clear();self.maneuver_until=0.
                        manual=explore_packet;manual_source='exploracion_aerea';explore_routed=True
                    if (interaction_block or (not enabled and not remote.chat and not reactive)) and not manual_busy:
                        self.pilot.neutral(self.interaction.status if gesture_block else 'Esperando observación posterior a la interacción')
                        self.axes=(0.,0.,0.);strafe=0.;self.pilot.jump=False
                        self.touch.turn_until=0.;self.touch.reflex.clear();self.touch_looking=False
                        self.maneuver_until=0.;reflex=None;manual=None;manual_source=None
                    # 26736: the persistent budget reaches the FINAL command of every
                    # autonomous source (pilot, reflex, chat idle, visual ascent, scenic
                    # tour): cancelling an owner must not leave the pilot climbing at .75
                    # while looking up. Human-initiated owners (MCP manual, hand grip,
                    # classic wings) are recorded below, not gated. Descent always passes.
                    if self.native_stationary_lock and not manual_busy:
                        # Explicit filming/look means NO locomotor reflex, jump,
                        # grip burst or autonomous stroll, not merely pilot speed0.
                        self.axes=(0.,self.axes[1],self.axes[2]);strafe=0.;self.pilot.jump=False
                        manual=None;reflex=None;manual_source=None
                    autonomous=not manual_busy and manual_source not in ('alas','agarre','despegue_mano')
                    # 26736 (live_joint_22): with GoGo flight prepared, forward while looking up
                    # climbs WITHOUT any jump lease. Fresh wings HUD is authoritative (prepared +
                    # mode 3); the grip's prepared bit is only a fallback when wings are not current.
                    wing_now=self.wing_flight.fresh(now)
                    flight_ready=(bool(cws and cws.prepared and cws.mode==3) if wing_now
                                  else bool(self.hand_hold.fresh(now) and gs and gs.prepared))
                    # Accounting AND authority for that forward: flight permission plus the
                    # shoulder armed bit or the cabin's automatic consent (no new authority).
                    flight_authorized=bool(self.wing_flight.enabled and ((self.hand_hold.fresh(now) and gs and gs.armed)
                                                                          or auto_consent))
                    held=budget.gate(now,dict(axes=self.axes,jump=self.pilot.jump,
                        flight=bool(manual and manual.get('flight')),manual_id=manual['manual_id'] if manual else None,
                        manual_started=manual.get('manual_started') if manual else None,
                        manual_until=manual.get('manual_until') if manual else None),autonomous,
                        flight_ready=flight_ready,authorized=flight_authorized)
                    if held:
                        if budget.upward(dict(axes=self.axes),now,flight_ready):self.axes=(0.,self.axes[1],self.axes[2])
                        self.pilot.jump=False
                        if manual and manual.get('flight'):manual=None    # the driver burns that lease
                        if manual_source=='ascenso_visual' and ascent.owns_motion:
                            ascent.cancel(now,'Presupuesto de vuelo: '+held[0])
                            self.semantic.add('takeoff_cancelled','ascenso visual · presupuesto de vuelo: '+held[0])
                            self.pilot.reset();self.interaction.handoff(now)
                        if manual_source=='exploracion_aerea' and explorer.owns_motion:
                            explorer.cancel(now,'presupuesto de vuelo: '+held[0])
                        self.pilot.state='Presupuesto de vuelo: subida denegada · '+held[0]
                    if held!=self._budget_held:
                        self._budget_held=held
                        if held:self.event('flight_budget_gate',source=manual_source or 'piloto',reasons=held,
                                           budget=budget.status_dict(now))
                    # Scenic cancellation must not silently become ground exploration
                    # above a measured gap. This is NOT a descent veto: explicit air,
                    # contact, manual and fresh-person owners retain their policies.
                    from .surface_support import footprint_near
                    spatial_bound=self._spatial_bound()
                    fresh_person=bool(obs is not None and 0<=now-obs.stamp<=.35 and obs.confidence>=.35)
                    support_hold=bool(spatial_bound and budget.is_open() and enabled and guard
                        and self.pilot.mode=='Automático' and autonomous and manual is None
                        and manual_source is None and not explore_routed and not ascent.owns_motion
                        and reflex is None and not self.touch_looking and not remote.chat
                        and not fresh_person and not interaction_block
                        and not footprint_near(self.spatial_status,now,(pose_status.get('values') or {}).get('scale')))
                    if support_hold:
                        self.axes=(0.,self.axes[1],self.axes[2]);strafe=0.;self.pilot.jump=False
                        self.pilot.state='Exploración terrestre · esperando apoyo actual'
                    if support_hold!=getattr(self,'_ground_support_held',False):
                        self._ground_support_held=support_hold
                        self.event('ground_support_gate',held=support_hold,source='piloto',
                            reason='relevo terrestre sin apoyo actual' if support_hold else 'relevo liberado')
                    # A fresh root-forward collider veto applies to the unowned pilot
                    # even when GoGo is prepared or its excursion is open. Preparation
                    # is not clearance, and Grounded is not reliable proof of flight.
                    # Explicit manual/hand/flight owners retain their own policies.
                    from .blocked_approach import stalled_progress
                    if stalled_progress(getattr(self.pilot,'progress',{}),now):self._stall_until=now+4.
                    approach_eligible=bool(autonomous and manual is None and enabled and guard
                        and self.pilot.ground_context.get('allowed')
                        and getattr(ground_sample,'grounded',None) is True and budget.state=='none')
                    blocked_now=front_veto(self.spatial_status,now) or now<self._stall_until
                    self.approach_status=dict(stamp=now,eligible=approach_eligible,
                        blocked=bool(approach_eligible and self.axes[0]>.1 and blocked_now))
                    collider_block=front_veto(self.spatial_status,now)
                    terrestrial_stall=bool(not self.pilot.air_search_only and budget.state=='none'
                        and getattr(ground_sample,'grounded',None) is True and not flight_ready
                        and now<self._stall_until)
                    if (autonomous and manual is None and enabled and guard and self.axes[0]>0
                            and (collider_block or terrestrial_stall)):
                        self.axes=(0.,self.axes[1],self.axes[2]);self.pilot.jump=False
                        self.pilot.state=('Obstáculo frontal medido · avance suspendido' if collider_block
                            else 'Avance sin progreso visual · revisando ruta')
                    receiver_state=self.spatial_status.get('state',getattr(self.spatial,'state',''))
                    if (enabled and spatial_bound and budget.is_open()
                            and (receiver_state in ('expired','avatar changed') or receiver_state.startswith('unavailable:'))):
                        # Terminal receiver loss is not an endless search and must
                        # never silently restore legacy flight/ground assumptions.
                        self.event('spatial_receiver_lost',state=receiver_state)
                        self.pause(reason='spatial_receiver_lost')
                        self.error='Pausa: receptor espacial perdido ('+receiver_state+'); comprobar cuerpo y reconectar'
                        enabled=False;reactive=False;manual=None;strafe=0.
                        self.axes=(0.,0.,0.);self.pilot.jump=False
                    # Final fence also covers a budget cancellation below the
                    # main arbitration. No stale command survives that handoff.
                    obs=self.interaction.current_observation(obs)
                    if not manual_busy and self.interaction.waiting(self.frame_stamp,obs):
                        handoff_wait=True;interaction_block=True
                        self.axes=(0.,0.,0.);strafe=0.;self.pilot.jump=False
                        manual=None;reflex=None;self.touch_looking=False;touch_axes=None
                        self.pilot.neutral('Relevo · esperando imagen posterior')
                packet=None
                if self.pipe and self.driver_status.get('state')=='ready':
                    self.seq+=1
                    packet=dict(kind='drive' if manual or enabled and not manual_busy or reactive and (reflex is not None or self.touch_looking) else 'neutral',seq=self.seq,stamp=now,
                        axes=self.axes,strafe=strafe,lease_until=min(manual['manual_until'],now+.6) if manual else reflex.until if reflex is not None else self.maneuver_until,
                        buttons=manual['buttons'] if manual else [],dpad=manual['dpad'] if manual else 'none',
                        manual_id=manual['manual_id'] if manual else None,manual_until=manual['manual_until'] if manual else 0.,
                        flight=bool(manual and manual.get('flight')),hand_takeoff=bool(manual and manual.get('takeoff')=='hand'),
                        takeoff=manual.get('takeoff') if manual else None,manual_started=manual['manual_started'] if manual else 0.,
                        travel=bool(manual and manual.get('travel',False)),
                        jump=self.pilot.jump,evidence=self.frame_stamp if manual or explore_routed or remote.chat or reflex is not None or strafe or touch_axes is not None or self.pilot.search_active else obs.stamp if obs else 0.,ui=self.ui_stamp)
                    self.pipe.send(packet)
                    self._explore_command=tuple(max((old,new),key=abs)
                        for old,new in zip(self._explore_command,self.axes[:2]))
                    self._candidate_command=tuple(max((old,new),key=abs)
                        for old,new in zip(self._candidate_command,self.axes))
                    # What was actually sent: a new lease of ANY source opens the excursion
                    # (reference = last trusted Pose sample) and counts its pulses up front.
                    from .control import max_pulses
                    self.flight_budget.note_packet(now,packet,source=manual_source or 'piloto',flight_ready=flight_ready,
                        pulses=max_pulses(packet['manual_until']-packet['manual_started']) if packet['flight'] else 0)
                else:self.flight_budget.note_packet(now,None)
                # 0.1.11: owner of the FINAL packet actually sent (or of its absence).
                from .motion_owner import final_owner
                owner=final_owner(packet,dict(now=now,pipe=bool(self.pipe),manual_source=manual_source if packet else None,
                    source_live=source_live,focus=focus,not_frozen=not frozen,frame_fresh=frame_fresh,ui_fresh=ui_fresh,
                    resource=resource,driver_ready=self.driver_status.get('state')=='ready',isolated=bool(self.driver_status.get('isolated')),
                    enabled=enabled,reflex_session=self.reflex_session,soft_paused=self.interaction.soft_paused,
                    gesture_engaged=self.interaction.engaged,handoff_wait=handoff_wait,manual_busy=manual_busy,
                    grip_owned=self.hand_hold.owns_motion,ascent_owned=self.visual_ascent.owns_motion,
                    reflex=reflex is not None,touch_looking=self.touch_looking,maneuver=bool(enabled and now<self.maneuver_until and reflex is None),
                    chat=remote.chat,search_active=self.pilot.search_active,search_phase=getattr(self.pilot,'search_phase',''),
                    mode=self.pilot.mode,pilot_state=self.pilot.state,suspended=self.intent.suspended))
                # A resume is only allowed after a confirmed non-moving packet.
                self._last_packet_neutral=bool(packet is not None and not owner.get('moving_command'))
                # Owner, command session and history change together under the lock so
                # a UI summary never sees one without the others (0.1.12).
                with self.lock:
                    previous_owner=getattr(self,'motion_owner',None) or {}
                    self.motion_owner=owner
                    # Command session: advances on a START (inactive -> active, incl. the
                    # reflex-only session), never on a pause; a pause closes it.
                    active=bool(self.enabled or self.reflex_session)
                    if active and not self._motion_active:self.motion_session+=1
                    self._motion_active=active
                    # Transitions keyed on stable fields only (no axes, numbers or free-text
                    # pilot state) plus whether the order moves: an owner that stays the
                    # same but drops to a zero command is a cessation too.
                    transition=((owner['owner'],owner['kind'],owner['reason_key'],bool(owner.get('moving_command')))
                                !=(previous_owner.get('owner'),previous_owner.get('kind'),previous_owner.get('reason_key'),
                                   bool(previous_owner.get('moving_command'))))
                    if transition:
                        # Monotonic time internally, wall time recorded explicitly; the
                        # (generation, session) token prevents linking across contexts.
                        self.owner_history.append(dict(owner=owner['owner'],kind=owner['kind'],reason_key=owner['reason_key'],
                            reason=owner['reason'],moving=bool(owner.get('moving_command')),mono=now,wall=time.time(),
                            session=(self.generation,self.motion_session),seq=owner.get('seq')))
                if transition:
                    # 'kind' is logged as packet_kind (event() owns 'kind').
                    self.event('motion_owner',owner=owner['owner'],packet_kind=owner['kind'],reason_key=owner['reason_key'],
                               reason=owner['reason'],seq=owner['seq'],manual_id=owner.get('manual_id'),
                               takeoff=owner.get('takeoff'),moving_command=owner.get('moving_command'),effect=owner['effect'])
                phase=getattr(self.pilot,'search_phase','')
                previous_phase=getattr(self,'_ground_phase','')
                if phase!=previous_phase:
                    self._ground_phase=phase
                    if phase=='atascada':
                        self.event('search_stuck',reason=self.pilot.state,
                            attempts=self.pilot.ground_explorer.stuck_count,
                            retry_after_s=max(0.,self.pilot.ground_explorer.stuck_until-now))
                    if phase=='nivelar mirada' or previous_phase=='nivelar mirada':
                        self.event('gaze_level_started' if phase=='nivelar mirada' else 'gaze_level_ended',
                            reason=self.pilot.ground_leveler.reason,
                            pitch=(self.pose.status(now).get('values') or {}).get('pitch_deg'))
                if now-lastlog>1:
                    self.event('telemetry',enabled=self.enabled,reflex_session=self.reflex_session,state=self.pilot.state,axes=self.axes,
                        # Field 26695: visible error, session intent and capture cadence of this window.
                        error=self.error,session=self.intent.status_dict(now),capture=dict(self.capture_stats.window(),backend=self.capture_backend),
                        air_search_only=self.pilot.air_search_only,air_explore=self.air_explore.status_dict(now),
                        frame_age=round(now-self.frame_stamp,3),
                        motion_owner=dict(getattr(self,'motion_owner',{}) or {}),
                        confidence=obs.confidence if obs else None,inference_ms=self.inference_ms,
                        tracking_evidence=dict(self.tracking_evidence),
                        tracking_review=dict(getattr(self,'tracking_review',{}) or {}),target_origin=self.target_origin,
                        acquisition_review=dict(self.acquisition_review),
                        exploration=self.pilot.scene,person_proposals=dict(self.person_stream_status),
                        spatial=self.spatial_status,
                        body_link=self.body_status(now),
                        space_token=dict(getattr(self,'space_token_status',{}) or {}),
                        spatial_memory=self._spatial_telemetry(),
                        spatial_memory_ms=getattr(self,'spatial_memory_ms',None),
                        space_visual=self.space_visual_status(now),
                        orientation=(getattr(self.pose,'orientation_status',None) or (lambda _now:None))(now),
                        approach=getattr(self,'approach_status',{}),
                        explore_progress=self.progress_status,
                        candidate_wait=getattr(self,'candidate_wait_status',{}),
                        gaze_control=self.pilot.local_yaw.status(now) if self.pilot.feedback_yaw else None,
                        priority=dict(getattr(self,"priority_state",{})),
                        appearance_memory=dict(getattr(self,'appearance_memory_status',{}) or {}),
                        wing_flight=self.wing_flight.status_dict(),
                        hand_hold=self.hand_hold.status_dict(),
                        visual_ascent=self.visual_ascent.status_dict(),elevation=dict(self.elevation),
                        flight_budget=self.flight_budget.status_dict(now),
                        auto_flight_consent=self.auto_flight_consent.status_dict(now),
                        screen_overlay=self.screen_overlay.status_dict(),
                        priority_geometry=getattr(self,'priority_geometry',None),gaze=dict(getattr(self,'gaze',{}) or {}),
                        hud_layout=getattr(self,'hud_layout',None),
                        touch_hud=self.touch.stats.as_dict(now) if hasattr(self.touch,'stats') else None,
                        interaction=self.interaction.status_dict(),
                        mode=self.pilot.mode,finished=self.pilot.finished,box=obs.box if obs else None,
                        anchor=self.anchor,error_xy=self.pilot.error_xy,running=self.pilot.running,
                        jump=self.pilot.jump,head_state=self.head_state,auto_eligible=self.auto_eligible,
                        observation_age=now-obs.stamp if obs else None,gpu=self.metrics,driver=self.driver_status,
                        touch=dict(fresh=self.touch.fresh(now),values=self.touch.values,status=self.touch.status,
                                   turning=self.touch_looking,voice=self.touch.allow_voice,turn=self.touch.allow_turn))
                    lastlog=now
                # 0.1.15 (experimental): Pose record at 1 Hz, every 0.2 s while a flight order is
                # active, with the driver's in-memory flight_trace. No extra capture or IPC.
                flight_active=bool(self.air_explore.owns_motion or self.hand_hold.burst or self.visual_ascent.owns_motion
                                   or self.wing_flight.owns_motion or (packet is not None and packet.get('flight')))
                if self.pose.counts and now-self._pose_log_at>=(.2 if flight_active else 1.):
                    self._pose_log_at=now
                    self.event('pose',flight_active=flight_active,
                               flight_trace=dict(self.driver_status.get('flight_trace') or {}),**self.pose.log_row(now))
            except (EOFError,BrokenPipeError,OSError):self._disconnect()
            except Exception as exc:self.error='Control: '+str(exc);self.pause(reason='control_exception: '+type(exc).__name__)
            self.shutdown.wait(.025)
        self._disconnect()

    def space_token_loop(self,period=1.):
        """Low-priority thread: re-prove the process/log binding and read new lines. The token
        only feeds the passive heading observer (PoseTelemetry.set_space_token). Bound only while the
        current source IS the verified process window and its spatial session has not expired."""
        bound=None;last_known=None
        while not self.shutdown.is_set():
            from .spatial_memory.runtime import window_identity
            with self.lock:
                current=self.source;generation=self.generation
                cfg=dict(self.spatial.config or {}) if self.spatial is not None else None
            try:
                why=('sin receptor espacial configurado' if not cfg else
                     'fuente actual no es el proceso vinculado' if current!=('vrchat',cfg.get('hwnd')) else
                     'sesión espacial caducada' if not time.time()<float(cfg.get('until_unix',0)) else None)
                ident=None if why else (cfg['pid'],cfg['created'],cfg['exe'])
                if (ident,why)!=bound:
                    bound=(ident,why)
                    if ident is None:self.space_tokens.unbind(why)
                    else:self.space_tokens.bind(*ident)
                w,b=self.space_tokens.poll() if ident is not None else (None,None)
                st=dict(self.space_tokens.status(),error=None)
                identity=window_identity(cfg['hwnd']) if ident is not None else None
                if identity is not None and identity==(cfg['pid'],cfg['created']):
                    st['bound_for']=(generation,tuple(current),*identity)
                else:
                    st.update(known=False,reason='ventana/proceso no vigente');w=b=None
            except Exception as exc:
                w=b=None;bound=None
                st=dict(known=False,reason='error del proveedor de token',error=type(exc).__name__+': '+str(exc)[:200])
            with self.lock:
                if generation!=self.generation or current!=self.source:
                    continue
                self.pose.set_space_token(world=w,body=b)
                self.space_token_status=st
            # event on every state change, join or local avatar change (counts only, never names)
            key=(st.get('known'),st.get('reason'),st.get('error'),st.get('joins'),st.get('avatar_changes'))
            if key!=last_known:
                last_known=key
                self.event('space_token',known=st.get('known'),reason=st.get('reason'),error=st.get('error'),
                           log_file=st.get('log_file'),joins=st.get('joins'),avatar_changes=st.get('avatar_changes'))
            self.shutdown.wait(period)
        self.pose.set_space_token(None,None)

    def close(self):
        self.enabled=False;self.shutdown.set()
        self.people_stream.close()
        if hasattr(self,'priority_worker'):self.priority_worker.stop.set();self.priority_worker.wake.set()
        for t in self.threads:t.join(1.5)
