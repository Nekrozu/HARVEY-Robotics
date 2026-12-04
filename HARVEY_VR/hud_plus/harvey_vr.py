#!/usr/bin/env python3
"""Jetson HTTPS server: independent Quest arm controls and C920 camera."""
import argparse
import json
import secrets
import ssl
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from media_state import MediaState, face_status
from control_service import State
from robot_features import Monitor
from pwm_feedback import PWMFeedback
from voice_api import make_voice_server
from vision_bridge import VisionBridge, draw_boxes

FOLDER = Path(__file__).resolve().parent
DEFAULT_PORT = (
    "/dev/serial/by-id/usb-Silicon_Labs_CP2102N_USB_to_UART_Bridge_Controller_"
    "608dfad0f671f011929b039f1045c30f-if00-port0"
)
def webcam_device(root=Path('/dev/v4l/by-id')):
    choices = sorted(root.glob('*video-index0'))
    return next((str(path) for path in choices if 'c920' in path.name.casefold()), '/dev/video0')

CAMERA_DEVICE = webcam_device()


def open_webcam(cv2):
    cap = cv2.VideoCapture(CAMERA_DEVICE, cv2.CAP_V4L2)
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    cap.set(cv2.CAP_PROP_FPS, 15)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap


class Camera:
    def __init__(self):
        self.lock = threading.Lock()
        self.jpeg = None
        self.raw_jpeg = None
        self.raw_timestamp = 0.0
        self.frame_id = 0
        self.vision = None
        self.timestamp = 0.0
        self.error = "Camera starting"
        self.stop = threading.Event()

    def run(self):
        import cv2
        cap = None
        try:
            cap = open_webcam(cv2)
            if not cap.isOpened():
                raise RuntimeError(f"C920 failed to open {CAMERA_DEVICE}. Close other "
                                   "camera apps and check v4l2-ctl --list-devices.")
            announced = False
            while not self.stop.is_set():
                ok, frame = cap.read()
                if not ok:
                    raise RuntimeError("Camera stopped delivering frames")
                if not announced:
                    print(f"CAMERA READY: C920 {frame.shape[1]}x{frame.shape[0]}", flush=True)
                    announced = True
                # Fit the actual webcam image without stretching it.
                height, width = frame.shape[:2]
                ratio = min(640 / width, 360 / height)
                out_w = max(1, min(640, round(width * ratio)))
                out_h = max(1, min(360, round(height * ratio)))
                frame = cv2.resize(frame, (out_w, out_h))
                left, top = (640 - out_w) // 2, (360 - out_h) // 2
                frame = cv2.copyMakeBorder(frame, top, 360 - out_h - top,
                                          left, 640 - out_w - left,
                                          cv2.BORDER_CONSTANT, value=(0, 0, 0))
                ok, encoded = cv2.imencode(".jpg", frame,
                                          [cv2.IMWRITE_JPEG_QUALITY, 65])
                if ok:
                    raw_jpeg = encoded.tobytes()
                    captured_at = time.monotonic()
                    with self.lock:
                        self.raw_jpeg = raw_jpeg
                        self.raw_timestamp = captured_at
                        self.frame_id += 1
                    display_jpeg = raw_jpeg
                    try:
                        boxes = self.vision.boxes(captured_at) if self.vision else []
                        if boxes:
                            # The GPU always receives raw JPEGs, never its own overlays.
                            draw_boxes(cv2, frame, boxes)
                            display_ok, display_encoded = cv2.imencode(
                                ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 65])
                            if display_ok:
                                display_jpeg = display_encoded.tobytes()
                    except Exception as exc:
                        # A detector/annotation error must not stop the live camera.
                        print("AI OVERLAY:", exc, "- using raw camera frame", flush=True)
                    with self.lock:
                        self.jpeg = display_jpeg
                        self.timestamp = captured_at
                        self.error = ""
        except Exception as exc:
            with self.lock:
                self.error = str(exc)
            print("CAMERA:", exc, flush=True)
        finally:
            if cap is not None:
                cap.release()

    def snapshot(self):
        with self.lock:
            age = time.monotonic() - self.timestamp
            if self.error or self.jpeg is None or age > 2:
                return None
            return self.jpeg

    def raw_snapshot(self):
        with self.lock:
            if self.error or self.raw_jpeg is None or time.monotonic()-self.raw_timestamp > 2:
                return None
            return self.raw_jpeg, self.frame_id, self.raw_timestamp




def handler_for(state):
    if not hasattr(state,'media'):state.media=MediaState()
    def status_payload():
        result=state.snapshot()
        result['media']=state.media.status()
        return result
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body=b"", content_type="text/plain"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
                pass

        def do_GET(self):
            route = urlsplit(self.path).path
            if route == "/operator-frame.jpg":
                frame=state.media.frame()
                self.reply(200 if frame else 503, frame or b"Operator HUD is not being shared", "image/jpeg" if frame else "text/plain")
                return
            if route == "/face/state":
                self.reply(200,json.dumps(face_status(state,state.media)).encode(),"application/json")
                return
            if route == "/audio/reply.wav":
                try:reply_id=int(parse_qs(urlsplit(self.path).query).get('id',['0'])[0])
                except ValueError:reply_id=0
                audio=state.media.audio(reply_id)
                self.reply(200 if audio else 404,audio or b"Reply expired","audio/wav" if audio else "text/plain")
                return
            if route == "/hud/status":
                self.reply(200, json.dumps(status_payload()).encode(), "application/json")
                return
            if route == "/vision/status":
                result = state.camera.vision.status() if state.camera.vision else {"status": "AI disabled", "objects": [], "fresh": False}
                self.reply(200, json.dumps(result).encode(), "application/json")
                return
            if route == "/frame.jpg":
                frame = state.camera.snapshot()
                self.reply(200 if frame else 503, frame or b"Camera unavailable",
                           "image/jpeg" if frame else "text/plain")
                return
            files = {"/": ("index.html", "text/html; charset=utf-8"),
                     "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                     "/headset_audio.js": ("headset_audio.js", "text/javascript; charset=utf-8"),
                     "/pcm-worklet.js": ("pcm-worklet.js", "text/javascript; charset=utf-8"),
                     "/face": ("face.html", "text/html; charset=utf-8"),
                     "/spectator": ("spectator.html", "text/html; charset=utf-8"),
                     "/watch": ("spectator.html", "text/html; charset=utf-8")}
            if route not in files:
                self.reply(404, b"Not found")
                return
            filename, mime = files[route]
            body = (FOLDER / filename).read_bytes()
            if route == "/":
                body = body.replace(b"{{HARVEY_TOKEN}}", state.token.encode("ascii"))
            self.reply(200, body, mime)

        def do_POST(self):
            route = urlsplit(self.path).path
            if route not in ("/input", "/action", "/media/mirror", "/media/state", "/audio/ask"):
                self.reply(404)
                return
            if not secrets.compare_digest(self.headers.get("X-Harvey-Token", ""), state.token):
                self.reply(403, b"Refresh the HARVEY page to get the current session token")
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                limit=400000 if route in ("/media/mirror", "/audio/ask") else 8192
                if not 0 < size <= limit:
                    raise ValueError("Invalid message size")
                raw=self.rfile.read(size)
                if route == "/media/mirror":
                    sid=self.headers.get('X-Harvey-Session','')
                    seq=int(self.headers.get('X-Harvey-Frame','-1'))
                    state.media.publish(raw,sid,seq,state.sid)
                    self.reply(204)
                    return
                if route == "/audio/ask":
                    try:result=state.media.ask(raw,state)
                    except Exception as exc:
                        self.reply(503,json.dumps({'error':'Headset voice bridge: '+str(exc)+'. Check the headset_voice.py terminal.'}).encode(),'application/json')
                        return
                    self.reply(200,json.dumps(result).encode(),'application/json')
                    return
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError("Expected an object")
                if route == "/media/state":
                    if 'audio_state' in data:state.media.set_audio_state(data['audio_state'])
                    if data.get('sharing') is False:state.media.clear_mirror()
                    result={'status':status_payload()}
                else:
                    result = state.input(data) if route == "/input" else state.action(data.get("action"), data)
                    if result.get('status'):result['status']['media']=state.media.status()
                self.reply(200, json.dumps(result).encode(), "application/json")
            except (ValueError, TypeError) as exc:
                self.reply(400, json.dumps({"error": str(exc)}).encode(), "application/json")
            except Exception as exc:
                print("INPUT ERROR:", exc, flush=True)
                self.reply(503, b"Serial connection failed")

    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--serial", default=DEFAULT_PORT)
    parser.add_argument("--ip", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument("--no-vision", action="store_true", help="Run manual VR without starting detector")
    parser.add_argument("--vision-container", default="harvey-ai")
    parser.add_argument("--camera", default=CAMERA_DEVICE)
    parser.add_argument("--voice-port", type=int, default=8767)
    args = parser.parse_args()
    globals()["CAMERA_DEVICE"] = args.camera
    import cv2
    import serial
    cert, key = FOLDER / "vr-cert.pem", FOLDER / "vr-key.pem"
    if not cert.exists() or not key.exists():
        subprocess.run([
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-keyout", str(key), "-out", str(cert), "-days", "30",
            "-subj", "/CN=" + args.ip, "-addext", "subjectAltName=IP:" + args.ip,
        ], check=True)
        key.chmod(0o600)
    esp = serial.Serial(args.serial, 115200, timeout=0.1, write_timeout=0.2)
    time.sleep(2)
    esp.reset_input_buffer()
    esp.write(b"V\n")
    deadline = time.monotonic() + 2
    verified = False
    while time.monotonic() < deadline:
        if b"HARVEY BOTH ARMS V2" in esp.readline():
            verified = True
            break
    if not verified:
        esp.close()
        raise SystemExit("Upload the new HUD Plus HARVEY_Both_Arms.ino first, then close Serial Monitor and restart.")
    esp.write(b"F 1\nP\n")
    camera = Camera()
    vision = None if args.no_vision else VisionBridge(camera, args.vision_container)
    camera.vision = vision
    feedback = PWMFeedback(esp)
    state = State(esp, camera, feedback)
    state.media = MediaState()
    monitor = Monitor(camera)
    state.monitor = monitor
    voice_server = make_voice_server(state, args.voice_port)
    server = ThreadingHTTPServer(("0.0.0.0", args.port), handler_for(state))
    server.daemon_threads = True
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(cert), str(key))
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=feedback.run, daemon=True).start()
    threading.Thread(target=monitor.run, daemon=True).start()
    threading.Thread(target=voice_server.serve_forever, daemon=True).start()
    threading.Thread(target=camera.run, daemon=True).start()
    if vision:
        threading.Thread(target=vision.run, daemon=True).start()
    print(f"\nOpen on Quest: https://{args.ip}:{args.port}", flush=True)
    print("HUD PLUS / BOTH ARMS READY. Support each arm before its first trigger press.", flush=True)
    print("Ctrl+C stops the server and holds the current arm position.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        with state.lock:
            try:
                esp.write(b"H\nF 0\n")
            except Exception:
                pass
            esp.close()
        feedback.stop.set()
        monitor.stop.set()
        voice_server.shutdown()
        voice_server.server_close()
        camera.stop.set()
        if vision:
            vision.close()
        server.server_close()


if __name__ == "__main__":
    main()
