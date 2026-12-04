import json
import re
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer


def voice_command(state,text):
    text=re.sub(r'[^a-z0-9\s]',' ',str(text).casefold())
    text=re.sub(r'\s+',' ',text).strip()
    text=re.sub(r'^(hey |hello )?harvey\s*','',text).strip()
    if text in ('what do you see','what can you see','what objects do you see','look around','scan','scan the surroundings'):
        return state.action('describe')['message']
    match=re.fullmatch(r'(?:highlight|select|find|locate|lock on to|lock on) (?:the |a |an )?(.+)',text)
    if match:
        return state.action('target_select',{'label':match.group(1)})['message']
    if text in ('clear target','clear the target','clear selection','clear the highlight'):
        return state.action('target_clear')['message']
    if text in ('next target','select next target'):return state.action('target_next')['message']
    if text in ('stop','freeze','hold all','hold both arms','stop moving','stop the arms'):
        return state.action('hold')['message']
    if text in ('resume','resume control','resume arm control'):return state.action('resume')['message']
    if text in ('wave','greet','say hello','prepare greeting'):
        return state.action('prepare_gesture',{'gesture':'greeting','side':'right'})['message']
    if text in ('present','prepare presentation'):
        return state.action('prepare_gesture',{'gesture':'present','side':'right'})['message']
    if text in ('return to rest','prepare rest'):
        return state.action('prepare_gesture',{'gesture':'rest','side':'right'})['message']
    return None


def make_voice_server(state,port=8767):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            if self.path!='/command' or self.headers.get('X-Harvey-Voice')!='1' or self.headers.get_content_type()!='application/json':
                self.send_error(403);return
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=8192:raise ValueError('Invalid request size')
                data=json.loads(self.rfile.read(size))
                if data.get('event')=='speech':
                    with state.lock:
                        import time
                        state.last_speech=str(data.get('text',''))[:500]
                        state.speech_stamp=time.monotonic()
                    reply=None
                else:reply=voice_command(state,str(data.get('text',''))[:500])
                body=json.dumps({'reply':reply}).encode()
            except (ValueError,TypeError,AttributeError) as exc:
                body=json.dumps({'reply':str(exc)}).encode()
            self.send_response(200);self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler);server.daemon_threads=True
    return server
