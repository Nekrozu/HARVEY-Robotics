#!/usr/bin/env python3
"""Keep the existing file-driven HARVEY face in sync with Quest voice playback.

Run as the desktop user, alongside face.py and both VR/headset voice servers:
    python3 HARVEY_Face_Voice_Bridge.py

Reads the existing loopback /face/state endpoint and reconciles the legacy
state file. It never opens a microphone, speaker, camera, or serial port.
"""
import argparse
import json
import os
from pathlib import Path
import ssl
import stat
import tempfile
import time
import urllib.parse
import urllib.request

STATES=frozenset(('IDLE','LISTENING','THINKING','SPEAKING'))


def face_state(payload):
    if not isinstance(payload,dict):
        raise ValueError('Expected an object from /face/state')
    value=payload.get('voice_state')
    if isinstance(value,str) and value.upper() in STATES:
        # Prefer actual audio state, even when expression falls back to an old
        # local file value. This avoids feeding SPEAKING back into itself.
        return value.upper()
    value={'neutral':'IDLE','focused':'THINKING','talking':'SPEAKING'}.get(payload.get('expression'))
    if value is None:
        raise ValueError('No recognized voice_state/expression in /face/state')
    return value


def write_state(path,value):
    if value not in STATES:
        raise ValueError('Invalid face state')
    try:
        if path.read_text(encoding='utf-8').strip()==value:
            return False
        mode=stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        mode=0o644
    temporary=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,
                                         prefix='.harvey-face-',delete=False) as out:
            out.write(value)
            temporary=Path(out.name)
        os.chmod(temporary,mode)
        temporary.replace(path)
        return True
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


class LocalStatus:
    def __init__(self,url,certificate,timeout=1.0):
        parsed=urllib.parse.urlsplit(url)
        if (parsed.scheme!='https' or parsed.hostname not in ('127.0.0.1','localhost','::1')
                or parsed.username is not None or parsed.password is not None
                or parsed.path!='/face/state' or parsed.query or parsed.fragment):
            raise ValueError('Use the local HTTPS endpoint, e.g. https://127.0.0.1:8443/face/state')
        self.url=url
        self.certificate=certificate
        self.timeout=timeout
        self.stamp=None
        self.opener=None

    def read(self):
        stamp=self.certificate.stat().st_mtime_ns
        if self.opener is None or stamp!=self.stamp:
            context=ssl.create_default_context(cafile=str(self.certificate))
            # This is loopback only. Trust the configured server certificate,
            # while allowing its LAN-IP subject to differ from 127.0.0.1.
            # Certificate-chain verification stays enabled.
            context.check_hostname=False
            self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),
                urllib.request.HTTPSHandler(context=context))
            self.stamp=stamp
        request=urllib.request.Request(self.url,headers={'Cache-Control':'no-store'})
        with self.opener.open(request,timeout=self.timeout) as response:
            data=response.read(4097)
        if len(data)>4096:
            raise ValueError('Oversized /face/state response')
        return face_state(json.loads(data))


class Bridge:
    def __init__(self,reader,state_file,stale_after=2.0,clock=time.monotonic,log=print):
        self.reader=reader
        self.state_file=state_file
        self.stale_after=stale_after
        self.clock=clock
        self.log=log
        self.last_success=None
        self.wanted='IDLE'
        self.last_printed=None
        self.last_warning=None
        self.failed=False

    def step(self):
        now=self.clock()
        try:
            self.wanted=self.reader.read()
            self.last_success=now
            if self.failed:
                self.log('Face status connection restored.')
            self.failed=False
        except Exception as error:
            self.failed=True
            if self.last_warning is None or now-self.last_warning>=5:
                self.log('Waiting for local VR face status: '+str(error))
                self.last_warning=now
            if self.last_success is None or now-self.last_success>=self.stale_after:
                self.wanted='IDLE'
        # Check actual content every poll. The voice backend may briefly write
        # a synthesis state while the browser's true playback state differs.
        write_state(self.state_file,self.wanted)
        if self.last_printed!=self.wanted:
            self.log('FACE: '+self.wanted)
            self.last_printed=self.wanted


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url',default='https://127.0.0.1:8443/face/state')
    parser.add_argument('--state-file',type=Path,default=Path('/tmp/harvey_face_state'))
    parser.add_argument('--cert',type=Path,default=Path.home()/'HARVEY_VR'/'hud_plus'/'vr-cert.pem')
    parser.add_argument('--interval',type=float,default=.2)
    args=parser.parse_args()
    if not .05<=args.interval<=2:
        parser.error('--interval must be 0.05..2 seconds')
    if hasattr(os,'geteuid') and os.geteuid()==0:
        parser.error('Run as the desktop user, without sudo, so the face state file remains writable by the voice service.')
    reader=LocalStatus(args.url,args.cert.expanduser())
    path=args.state_file.expanduser().absolute()
    bridge=Bridge(reader,path,log=lambda text:print(text,flush=True))
    print('HARVEY FACE VOICE BRIDGE: '+args.url+' -> '+str(path),flush=True)
    print('Keep face.py and the VR/headset voice servers running. Ctrl+C stops this link.',flush=True)
    try:
        while True:
            bridge.step()
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    except OSError as error:
        raise SystemExit('Could not update face state: '+str(error)+
                         '\nCheck the displayed path and its ownership; run this script without sudo.')
    finally:
        try:write_state(path,'IDLE')
        except OSError:pass


if __name__=='__main__':
    main()
