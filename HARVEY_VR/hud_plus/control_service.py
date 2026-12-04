import secrets
import threading
import time
from arm_control import ArmControl, CHANNELS
from robot_features import Gesture, describe


class State:
    def __init__(self,esp,camera,feedback=None):
        self.esp=esp;self.camera=camera;self.feedback=feedback
        self.lock=threading.RLock();self.control=ArmControl()
        self.sid=None;self.sequence=-1;self.retired=set()
        self.mode='HOLD';self.last_print=0.0;self.last_input=0.0
        self.hold_latched=False;self.resume_requested=False
        self.gesture=None;self.hold_stamp=0.0;self.monitor=None
        self.last_speech='';self.speech_stamp=0.0
        self.token=secrets.token_urlsafe(24)

    def _hold(self,reason,cancel=True):
        self.esp.write(b'H\nP\n' if self.feedback else b'H\n')
        self.hold_stamp=time.monotonic()
        self.hold_latched=True;self.resume_requested=False;self.mode=reason
        if cancel:self.gesture=None

    @staticmethod
    def released(hands):
        for side in ('left','right'):
            hand=next((h for h in hands if h.get('hand')==side),None)
            if not hand or not hand.get('tracked') or float(hand.get('trigger',0))>.1:return False
        return True

    def _vision(self):
        vision=getattr(self.camera,'vision',None)
        return vision.status() if vision else {'status':'AI disabled','fresh':False,'targets':{'boxes':[]}}

    def snapshot(self):
        with self.lock:
            now=time.monotonic()
            result={'status_stamp':now,'mode':self.mode,'hold_latched':self.hold_latched,
                    'resume_requested':self.resume_requested,
                    'gesture':self.gesture.status() if self.gesture else None,
                    'input_age_s':round(now-self.last_input,2) if self.last_input else None,
                    'camera_live':self.camera.snapshot() is not None,
                    'camera_age_s':round(now-getattr(self.camera,'timestamp',now),2),
                    'last_speech':self.last_speech if now-self.speech_stamp<12 else '',
                    'pwm':self.feedback.snapshot() if self.feedback else {},
                    'vision':self._vision()}
            if self.monitor:result.update(self.monitor.snapshot())
            return result

    def action(self,name,data=None):
        data={} if data is None else data
        with self.lock:
            if name=='hold':
                self._hold('HOLD ALL latched')
                message='Hold command sent to both arms. Servo power remains on.'
            elif name=='resume':
                self.gesture=None;self.resume_requested=True
                message='Release both front triggers with both controllers in view to resume.'
            elif name in ('target_next','target_select','target_clear'):
                vision=getattr(self.camera,'vision',None)
                if not vision:raise ValueError('Object recognition is unavailable.')
                if name=='target_clear':vision.targets.clear();message='Target highlight cleared.'
                else:
                    if not vision.status().get('fresh'):raise ValueError('No current detector result is available.')
                    box=vision.targets.select(label=data.get('label') if name=='target_select' else None,
                                              cycle=name=='target_next')
                    message=f'Highlighted {box["label"]}, target {box["id"]}.'
            elif name=='describe':message=describe(self._vision())
            elif name=='prepare_gesture':
                gesture=Gesture(data.get('gesture'),data.get('side','right'))
                self._hold('Gesture preview: arms holding')
                self.gesture=gesture
                message=f'Prepared {gesture.name} on the {gesture.side} arm. Confirm on the page, release both triggers, then hold that arm’s trigger. Keep its path clear.'
            elif name=='confirm_gesture':
                if not self.gesture:raise ValueError('No gesture has been prepared.')
                self.gesture.confirm(data.get('id'))
                self.hold_latched=False;self.resume_requested=False
                message='Gesture armed. Release both triggers in view, then hold the selected arm’s front trigger. Release it to cancel.'
            elif name=='cancel_gesture':
                self._hold('Gesture cancelled: HOLD ALL')
                message='Gesture cancelled. Both arms commanded to hold.'
            else:raise ValueError('Unknown action.')
            return {'message':message,'status':self.snapshot()}

    def _gesture_message(self,data,now):
        gesture=self.gesture
        if not gesture.confirmed:return 'H\n','Confirm the prepared gesture on the page.'
        if not gesture.running and now>gesture.expires:
            self._hold('Gesture expired: HOLD ALL');return 'H\n',self.mode
        hands=data.get('hands',[])
        hand=next((h for h in hands if h.get('hand')==gesture.side),None)
        other=next((h for h in hands if h.get('hand')!=gesture.side),None)
        if not gesture.released:
            if self.released(hands):gesture.released=True
            return 'H\n','Gesture ready: release both triggers first.'
        active=bool(hand and hand.get('tracked') and float(hand.get('trigger',0))>=.65)
        if other and float(other.get('trigger',0))>=.65:
            if gesture.running:
                self._hold('Gesture cancelled: other arm requested')
                return 'H\n',self.mode
            return 'H\n','Release the other arm’s trigger.'
        if not active:
            if gesture.running:
                self._hold('Gesture cancelled: trigger released or tracking lost')
                return 'H\n',self.mode
            return 'H\n','Gesture waiting for selected trigger.'
        if gesture.running:
            report=self.feedback.snapshot() if self.feedback else None
            if not report or report['age_s'] is None or report['age_s']>.5:
                self._hold('PWM output reports lost: HOLD ALL')
                return 'H\n',self.mode
        if not gesture.running:
            feedback=self.feedback.snapshot() if self.feedback else None
            bit=1 if gesture.side=='left' else 2
            if not feedback or feedback['age_s'] is None or feedback['age_s']>.5:
                return 'H\n','Waiting for fresh ESP32 PWM output reports.'
            if not feedback['enabled_mask']&bit:
                return 'H\n','Enable this arm manually once before testing gestures. Cancel and resume first.'
            if feedback['received_at']<=self.hold_stamp or now-self.hold_stamp<.25:
                return 'H\n','Waiting for the held PWM output to settle.'
            values=[feedback['pwm'][ch] for ch in CHANNELS[gesture.side]]
            gesture.start(values,now)
        values,done=gesture.advance(now)
        if done:
            self._hold('Gesture completed: HOLD ALL')
            return 'H\n',self.mode
        prefix='L' if gesture.side=='left' else 'R'
        other_prefix='HR' if gesture.side=='left' else 'HL'
        return prefix+' '+' '.join(map(str,values))+'\n'+other_prefix+'\n',f'{gesture.side.upper()} DEMO {gesture.name}'

    def input(self,data):
        sid,seq=data.get('sid'),data.get('seq')
        if not isinstance(sid,str) or not 1<=len(sid)<=80:raise ValueError('Invalid session')
        if type(seq) is not int or seq<0 or not isinstance(data.get('hands'),list):raise ValueError('Invalid input')
        with self.lock:
            if sid in self.retired:return {'mode':'OLD SESSION IGNORED'}
            if sid!=self.sid:
                if self.sid is not None:self.retired.add(self.sid)
                self.sid,self.sequence=sid,-1;self.control.reset();self.esp.write(b'H\n')
                if self.gesture and self.gesture.running:self._hold('Session changed: HOLD ALL')
            if seq<=self.sequence:return {'mode':self.mode}
            self.sequence=seq
            now=time.monotonic()
            if self.last_input and now-self.last_input>.5 and ('ACTIVE' in self.mode or 'DEMO' in self.mode or (self.gesture and self.gesture.running)):
                self._hold('Connection interrupted: HOLD ALL latched')
            self.last_input=now
            try:
                # Validate active tracked poses using the existing calibrated mapper.
                message,mode=self.control.update(data)
                actions=data.get('actions',[])
                if not isinstance(actions,list) or len(actions)>5:raise ValueError('Invalid actions')
                if 'hold' in actions:self._hold('HOLD ALL latched')
                else:
                    for action in actions:
                        if action not in ('resume','target_next','target_clear'):raise ValueError('Invalid controller action')
                        try:self.action(action)
                        except ValueError:pass
                if self.resume_requested and self.released(data['hands']):
                    self.hold_latched=False;self.resume_requested=False;self.control.reset()
                    message,mode='H\n','Ready: next trigger sets a new reference and commands rest.'
                elif self.hold_latched:message,mode='H\n',self.mode
                elif self.gesture:message,mode=self._gesture_message(data,time.monotonic())
                moving=any(line.startswith(('L ','R ')) for line in message.splitlines())
                if moving and self.camera.snapshot() is None:
                    self._hold('Camera unavailable: HOLD ALL latched')
                    message,mode='H\n',self.mode
            except (ValueError,TypeError,KeyError,AttributeError):
                self._hold('Invalid input: HOLD ALL')
                raise ValueError('Invalid controller data')
            self.mode=mode
            try:self.esp.write(message.encode('ascii'))
            except OSError:
                self.hold_latched=True;self.resume_requested=False;self.gesture=None
                self.mode='Serial unavailable: ESP32 watchdog must hold'
                raise
            if time.monotonic()-self.last_print>1:
                self.last_print=time.monotonic();print(self.mode,flush=True)
            return {'mode':self.mode,'targets':self.control.targets,'status':self.snapshot()}
