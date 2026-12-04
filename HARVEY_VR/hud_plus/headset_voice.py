#!/usr/bin/env python3
"""Run as the desktop user in the existing voice venv; no Jetson mic/speaker used."""
import argparse
import ast
import base64
import io
import json
import subprocess
import sys
import tempfile
import threading
import wave
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path


def validate_wav(data):
    if not 44<len(data)<=400000:raise ValueError('Record between 0.25 and 10 seconds')
    with wave.open(io.BytesIO(data),'rb') as audio:
        if (audio.getnchannels(),audio.getsampwidth(),audio.getframerate(),audio.getcomptype())!=(1,2,16000,'NONE'):
            raise ValueError('Expected mono 16-bit PCM WAV at 16000 Hz')
        frames=audio.getnframes()
        if not 4000<=frames<=160000:raise ValueError('Record between 0.25 and 10 seconds')
        raw=audio.readframes(frames)
        if len(raw)!=frames*2:raise ValueError('Truncated WAV')
    return frames


def definition_module(source):
    """Keep the existing definitions/settings; exclude its interactive top-level loop."""
    tree=ast.parse(source)
    body=[node for node in tree.body if isinstance(node,(ast.Import,ast.ImportFrom,ast.Assign,ast.AnnAssign,ast.FunctionDef))]
    speak=next((node for node in body if isinstance(node,ast.FunctionDef) and node.name=='speak'),None)
    if speak is None:raise ValueError('Existing speak(text) function was not found')
    removed=0
    for node in list(speak.body):
        if not isinstance(node,ast.Expr) or not isinstance(node.value,ast.Call):continue
        call=node.value
        if not (isinstance(call.func,ast.Attribute) and isinstance(call.func.value,ast.Name)
                and call.func.value.id=='subprocess' and call.func.attr=='run' and call.args
                and isinstance(call.args[0],ast.List) and call.args[0].elts):continue
        first=call.args[0].elts[0]
        if isinstance(first,ast.Constant) and first.value=='pw-play':
            speak.body.remove(node);removed+=1
        elif isinstance(first,ast.Constant) and first.value=='python3':
            call.args[0].elts[0]=ast.copy_location(ast.Attribute(value=ast.Name(id='sys',ctx=ast.Load()),
                                                              attr='executable',ctx=ast.Load()),first)
    if removed!=1:raise ValueError('Expected one pw-play call; leaving existing voice script untouched')
    result=ast.Module(body=body,type_ignores=[])
    return ast.fix_missing_locations(result)


class VoiceEngine:
    def __init__(self,script):
        self.script=Path(script).resolve()
        sys.path.insert(0,str(self.script.parent))
        self.namespace={'__name__':'harvey_headset_voice','__file__':str(self.script),'sys':sys}
        exec(compile(definition_module(self.script.read_text(encoding='utf-8')),str(self.script),'exec'),self.namespace)
        for name in ('ask_harvey','speak','WHISPER_BIN','WHISPER_MODEL'):
            if name not in self.namespace:raise ValueError('Voice definition missing: '+name)
        for name in ('WHISPER_BIN','WHISPER_MODEL'):
            if not Path(self.namespace[name]).exists():raise ValueError('Missing '+name+': '+str(self.namespace[name]))

    def state(self,name):
        function=self.namespace.get('set_face_state')
        if function:function(name)

    def ask(self,data):
        validate_wav(data)
        self.state('THINKING')
        try:
            with tempfile.TemporaryDirectory(prefix='harvey_headset_') as folder:
                folder=Path(folder);audio=folder/'input.wav';audio.write_bytes(data)
                output=folder/'transcript'
                subprocess.run([self.namespace['WHISPER_BIN'],'-m',self.namespace['WHISPER_MODEL'],
                                '-f',str(audio),'-otxt','-of',str(output),'-np'],check=True,timeout=60)
                transcript=output.with_suffix('.txt').read_text().strip()
                if not transcript:raise ValueError('No speech recognized; try again')
                reply=str(self.namespace['ask_harvey'](transcript)).strip()
                self.namespace['RAW_AUDIO']=str(folder/'reply.wav')
                self.namespace['FX_AUDIO']=str(folder/'reply_fx.wav')
                self.state('SPEAKING')
                # Original Piper and SoX calls; only local pw-play was excluded in memory.
                self.namespace['speak'](reply)
                result=Path(self.namespace['FX_AUDIO']).read_bytes()
                return {'transcript':transcript,'reply':reply,'audio':base64.b64encode(result).decode('ascii')}
        finally:self.state('IDLE')


def make_server(engine,port=8768):
    lock=threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            if self.path!='/speech' or self.headers.get('X-Harvey-Headset')!='1' or self.headers.get_content_type()!='audio/wav':
                self.send_error(403);return
            if not lock.acquire(blocking=False):self.send_error(409,'Voice busy');return
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 44<size<=400000:raise ValueError('Invalid audio size')
                result=engine.ask(self.rfile.read(size))
                body=json.dumps(result).encode();code=200
            except Exception as exc:
                print('HEADSET VOICE ERROR:',exc,flush=True)
                body=json.dumps({'error':str(exc)}).encode();code=503
            finally:lock.release()
            self.send_response(code);self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(body)));self.end_headers()
            try:self.wfile.write(body)
            except (BrokenPipeError,ConnectionResetError):pass
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler);server.daemon_threads=True
    return server


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--voice-script',type=Path,default=Path.home()/'HARVEY_VOICE'/'harvey_talk.py')
    parser.add_argument('--port',type=int,default=8768)
    args=parser.parse_args()
    engine=VoiceEngine(args.voice_script)
    server=make_server(engine,args.port)
    print(f'HEADSET VOICE READY: 127.0.0.1:{args.port}',flush=True)
    print('Whisper/Qwen/Piper/SoX reused. Audio replies return to Quest; no arecord or pw-play.',flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()


if __name__=='__main__':main()
