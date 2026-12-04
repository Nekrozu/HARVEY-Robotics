import threading
import time


class PWMFeedback:
    def __init__(self,esp):
        self.esp=esp;self.lock=threading.Lock();self.stop=threading.Event()
        self.values=None;self.mask=0;self.stamp=0.0

    def accept(self,line):
        parts=line.split()
        if len(parts)!=10 or parts[0]!='P':return False
        try:values=tuple(map(int,parts[1:9]));mask=int(parts[9])
        except ValueError:return False
        low=(270,100,100,100,320,330,320,300)
        high=(330,317,317,330,420,530,520,360)
        if not 0<=mask<=3 or any(not lo<=value<=hi for value,lo,hi in zip(values,low,high)):
            return False
        with self.lock:self.values,self.mask,self.stamp=values,mask,time.monotonic()
        return True

    def snapshot(self):
        with self.lock:
            return {'pwm':self.values,'enabled_mask':self.mask,
                    'age_s':round(time.monotonic()-self.stamp,3) if self.values else None,
                    'received_at':self.stamp}

    def run(self):
        while not self.stop.is_set():
            try:
                line=self.esp.readline().decode('ascii',errors='replace').strip()
                if line:self.accept(line)
            except (OSError,ValueError):
                break
