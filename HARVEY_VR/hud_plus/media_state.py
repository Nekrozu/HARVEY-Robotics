"""Volatile HUD mirror and reply cache. The worker uses temporary WAV files."""
import base64
import threading
import time
import urllib.request
import urllib.error
import json


class MediaState:
    def __init__(self):
        self.lock=threading.Lock();self.audio_lock=threading.Lock()
        self.mirror=None;self.mirror_stamp=0.0;self.mirror_seq=-1;self.mirror_sid=None
        self.audio_state='IDLE';self.audio_stamp=0.0;self.busy=False
        self.reply_audio=None;self.reply_id=0;self.reply_stamp=0.0
        self.transcript='';self.reply='';self.error=''

    def publish(self,data,sid,sequence,active_sid):
        if not sid or sid!=active_sid:raise ValueError('Only the current operator can publish a HUD mirror')
        if not 4<=len(data)<=350000 or not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9'):
            raise ValueError('Invalid HUD JPEG')
        if type(sequence) is not int or sequence<0:raise ValueError('Invalid frame sequence')
        with self.lock:
            if sid==self.mirror_sid and sequence<=self.mirror_seq:return False
            self.mirror,self.mirror_sid,self.mirror_seq=data,sid,sequence
            self.mirror_stamp=time.monotonic()
        return True

    def frame(self):
        with self.lock:
            return self.mirror if time.monotonic()-self.mirror_stamp<3 else None

    def clear_mirror(self):
        with self.lock:self.mirror=None;self.mirror_stamp=0.0

    def set_audio_state(self,value):
        if value not in ('IDLE','LISTENING','SPEAKING'):raise ValueError('Unknown audio state')
        with self.lock:self.audio_state=value;self.audio_stamp=time.monotonic()

    def status(self):
        with self.lock:
            now=time.monotonic()
            state=self.audio_state if now-self.audio_stamp<45 else 'IDLE'
            if self.busy:state='THINKING'
            return {'mirror_live':self.mirror is not None and now-self.mirror_stamp<3,
                    'mirror_age_s':round(now-self.mirror_stamp,2) if self.mirror else None,
                    'audio_state':state,'audio_busy':self.busy,
                    'reply_id':self.reply_id,'transcript':self.transcript,'reply':self.reply,
                    'audio_error':self.error}

    def audio(self,reply_id):
        with self.lock:
            return self.reply_audio if reply_id==self.reply_id and time.monotonic()-self.reply_stamp<90 else None

    def ask(self,wav,state,port=8768):
        if not self.audio_lock.acquire(blocking=False):raise ValueError('A headset voice request is already running')
        try:
            state.action('hold')
            with self.lock:self.busy=True;self.error=''
            request=urllib.request.Request(f'http://127.0.0.1:{port}/speech',data=wav,
                headers={'Content-Type':'audio/wav','X-Harvey-Headset':'1'})
            try:
                with urllib.request.urlopen(request,timeout=240) as response:
                    result=json.loads(response.read(12000000))
            except urllib.error.HTTPError as exc:
                try:message=json.loads(exc.read()).get('error',str(exc))
                except Exception:message=str(exc)
                raise ValueError(message) from exc
            audio=base64.b64decode(result['audio'],validate=True)
            if not audio.startswith(b'RIFF') or audio[8:12]!=b'WAVE' or len(audio)>8000000:
                raise ValueError('Voice bridge returned invalid WAV audio')
            transcript,reply=str(result['transcript'])[:1000],str(result['reply'])[:3000]
            with self.lock:
                self.reply_audio=audio;self.reply_id+=1;self.reply_stamp=time.monotonic()
                self.transcript=transcript;self.reply=reply;self.audio_state='IDLE'
                reply_id=self.reply_id
            with state.lock:
                state.last_speech=reply;state.speech_stamp=time.monotonic()
            return {'transcript':transcript,'reply':reply,'audio':result['audio'],'reply_id':reply_id}
        except Exception as exc:
            with self.lock:self.error=str(exc)
            raise
        finally:
            with self.lock:self.busy=False
            self.audio_lock.release()


def face_status(state,media):
    info=media.status()
    audio=info['audio_state']
    if audio=='SPEAKING':mode='talking'
    elif audio in ('LISTENING','THINKING'):mode='focused'
    else:
        report=state.monitor.snapshot() if state.monitor else {}
        voice=report.get('voice_state','IDLE')
        mode='talking' if voice=='SPEAKING' else 'focused' if voice in ('LISTENING','THINKING') else 'neutral'
    return {'expression':mode,'voice_state':audio}
