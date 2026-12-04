"""Visual target association, measured telemetry and bounded demo trajectories."""
import collections
import math
import secrets
import threading
import time
from pathlib import Path
from arm_control import REST, END


def iou(a,b):
    x1,y1,x2,y2=max(a[0],b[0]),max(a[1],b[1]),min(a[2],b[2]),min(a[3],b[3])
    intersection=max(0,x2-x1)*max(0,y2-y1)
    area_a=max(0,a[2]-a[0])*max(0,a[3]-a[1])
    area_b=max(0,b[2]-b[0])*max(0,b[3]-b[1])
    return intersection/max(1,area_a+area_b-intersection)


class Targets:
    """Short-lived same-class box association, not guaranteed object identity."""
    def __init__(self):
        self.lock=threading.RLock()
        self.tracks={}
        self.visible=[]
        self.next_id=1
        self.selected=None

    def update(self,boxes,stamp):
        with self.lock:
            self.tracks={key:value for key,value in self.tracks.items() if stamp-value['stamp']<=1.0}
            used=set();out=[]
            for box in sorted(boxes,key=lambda item:-item['confidence']):
                candidates=[(iou(box['xyxy'],old['xyxy']),key) for key,old in self.tracks.items()
                            if key not in used and old['label']==box['label']]
                score,key=max(candidates,default=(0,None))
                if score<.20:
                    key=self.next_id;self.next_id+=1
                used.add(key)
                item=dict(box,id=key,stamp=stamp)
                self.tracks[key]=item
                out.append(item)
            self.visible=out
            return [dict(item) for item in out]

    def current(self,now=None):
        now=time.monotonic() if now is None else now
        with self.lock:
            return [dict(item,selected=item['id']==self.selected) for item in self.visible
                    if now-item['stamp']<=1.0]

    def select(self,label=None,cycle=False):
        with self.lock:
            visible=self.current()
            if label is not None:
                label=label.casefold().strip()
                label={'phone':'cell phone','water bottle':'bottle','mobile phone':'cell phone'}.get(label,label)
                visible=[box for box in visible if box['label'].casefold()==label]
            if not visible:raise ValueError('That target is not currently detected.')
            visible.sort(key=lambda box:(box['label'],box['id']))
            if cycle:
                ids=[box['id'] for box in visible]
                index=(ids.index(self.selected)+1)%len(ids) if self.selected in ids else 0
                chosen=visible[index]
            else:
                chosen=min(visible,key=lambda box:((box['xyxy'][0]+box['xyxy'][2])/2-320)**2+
                                                    ((box['xyxy'][1]+box['xyxy'][3])/2-180)**2)
            self.selected=chosen['id']
            return dict(chosen)

    def clear(self):
        with self.lock:self.selected=None

    def status(self):
        with self.lock:
            visible=self.current()
            selected=next((box for box in visible if box['id']==self.selected),None)
            return {'boxes':visible,'selected_id':self.selected,'selected':selected,
                    'target_lost':self.selected is not None and selected is None}


def describe(vision):
    if not vision or not vision.get('fresh'):
        return 'My object detector does not have a current result yet.'
    boxes=vision.get('targets',{}).get('boxes',[])
    counts=collections.Counter(box['label'] for box in boxes)
    if not counts:return 'I do not currently detect any recognized objects.'
    plurals={'person':'people','mouse':'mice'}
    words=[]
    for label,count in sorted(counts.items())[:6]:
        words.append(('an ' if label[:1].lower() in 'aeiou' else 'a ')+label if count==1
                     else str(count)+' '+plurals.get(label,label+'s'))
    return 'I currently detect '+(', '.join(words[:-1])+' and '+words[-1] if len(words)>1 else words[0])+'.'


def temperatures(root=Path('/sys/class/thermal')):
    found={}
    for zone in root.glob('thermal_zone*'):
        try:
            name=(zone/'type').read_text().strip().casefold()
            value=float((zone/'temp').read_text().strip())
            if abs(value)>1000:value/=1000
            if not math.isfinite(value) or not -20<=value<=130:continue
            if 'gpu' in name:found['gpu']=round(value,1)
            if 'cpu' in name:found['cpu']=round(value,1)
        except (OSError,ValueError):pass
    return found


class Monitor:
    def __init__(self,camera):
        self.camera=camera;self.lock=threading.Lock();self.stop=threading.Event()
        self.data={'temperature':{},'camera_fps':None,'voice_state':'UNKNOWN'}

    def run(self):
        previous=None
        while not self.stop.is_set():
            now=time.monotonic()
            with self.camera.lock:frame_id=self.camera.frame_id
            fps=None if previous is None else round((frame_id-previous[0])/max(.01,now-previous[1]),1)
            previous=(frame_id,now)
            voice='UNKNOWN'
            try:
                file=Path('/tmp/harvey_face_state')
                candidate=file.read_text().strip().upper()
                if time.time()-file.stat().st_mtime<180 and candidate in ('IDLE','LISTENING','THINKING','SPEAKING'):
                    voice=candidate
            except OSError:pass
            data={'temperature':temperatures(),'camera_fps':fps,'voice_state':voice}
            with self.lock:self.data=data
            self.stop.wait(1)

    def snapshot(self):
        with self.lock:return dict(self.data)


class Gesture:
    """Small presets; no gripping, no automatic grasping, no independent motor loop."""
    def __init__(self,name,side):
        if name not in ('greeting','present','rest') or side not in REST:
            raise ValueError('Unknown gesture or arm')
        self.name=name;self.side=side;self.id=secrets.token_urlsafe(12)
        self.expires=time.monotonic()+60
        self.confirmed=False;self.released=False;self.running=False
        self.values=None;self.phases=[];self.phase=0;self.arrived=None;self.last=None

    def confirm(self,nonce):
        if nonce!=self.id or time.monotonic()>self.expires:raise ValueError('Gesture confirmation expired')
        self.confirmed=True

    def start(self,pwm,now):
        self.values=[float(value) for value in pwm]
        base=list(self.values)
        # At most 10% of the remaining calibrated travel. Gripper stays unchanged.
        raised=[base[0],base[1]+.10*(END[self.side][1]-base[1]),
                base[2]+.10*(END[self.side][2]-base[2]),
                base[3]+.08*(END[self.side][3]-base[3])]
        rest=[base[0],*REST[self.side][1:]]
        if self.name=='greeting':self.phases=[(raised,.35),(base,.2),(raised,.35),(base,.2)]
        elif self.name=='present':self.phases=[(raised,1.2),(base,.2)]
        else:self.phases=[(rest,.3)]
        self.running=True;self.last=now

    def advance(self,now):
        if not self.running:raise ValueError('Gesture has not started')
        target,dwell=self.phases[self.phase]
        step=30*max(0,min(.1,now-self.last));self.last=now
        for i in range(4):
            delta=target[i]-self.values[i]
            self.values[i]+=max(-step,min(step,delta))
        if all(abs(a-b)<.01 for a,b in zip(self.values,target)):
            if self.arrived is None:self.arrived=now
            if now-self.arrived>=dwell:
                self.phase+=1;self.arrived=None
        done=self.phase>=len(self.phases)
        values=tuple(round(value) for value in self.values)
        for value,start,end in zip(values,REST[self.side],END[self.side]):
            if not min(start,end)<=value<=max(start,end):raise ValueError('Gesture outside calibrated limits')
        return values,done

    def status(self):
        return {'id':self.id,'name':self.name,'side':self.side,'confirmed':self.confirmed,
                'running':self.running,'expires_in':max(0,round(self.expires-time.monotonic()))}
