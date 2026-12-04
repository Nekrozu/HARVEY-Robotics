"""Stdlib-only hooks for the existing Whisper/Qwen/Piper voice script."""
import json
import re
import urllib.error
import urllib.request

URL='http://127.0.0.1:8767/command'


def request(payload):
    message=urllib.request.Request(URL,data=json.dumps(payload).encode(),
                                  headers={'Content-Type':'application/json','X-Harvey-Voice':'1'})
    with urllib.request.urlopen(message,timeout=1.5) as response:
        return json.loads(response.read())


def handle_vision_command(text):
    normalized=re.sub(r'[^a-z0-9\s]',' ',str(text).casefold())
    normalized=re.sub(r'\s+',' ',normalized).strip()
    normalized=re.sub(r'^(hey |hello )?harvey\s*','',normalized).strip()
    relevant=(normalized in ('what do you see','what can you see','what objects do you see','look around',
        'scan','scan the surroundings','clear target','clear the target','clear selection','clear the highlight',
        'next target','select next target','stop','freeze','hold all','hold both arms','stop moving',
        'stop the arms','resume','resume control','resume arm control','wave','greet','say hello',
        'prepare greeting','present','prepare presentation','return to rest','prepare rest')
        or bool(re.match(r'^(highlight|select|find|locate|lock on) ',normalized)))
    if not relevant:return None
    try:return request({'text':text}).get('reply')
    except (OSError,ValueError,urllib.error.URLError):
        return 'My robot vision and control bridge is unavailable right now. Please check the HUD server.'


def announce_speech(text):
    try:request({'event':'speech','text':str(text)[:500]})
    except (OSError,ValueError,urllib.error.URLError):pass
