"""Nonblocking bridge to CUDA inference in the user's existing Docker container."""
import base64
import json
import math
import subprocess
import threading
import time
from pathlib import Path
from robot_features import Targets

PREFIX = "HARVEY_VISION "
MAX_AGE = 1.0


def validate_boxes(payload):
    if payload.get("width") != 640 or payload.get("height") != 360:
        raise ValueError("Detector frame dimensions do not match camera")
    boxes = payload.get("boxes")
    if not isinstance(boxes, list) or len(boxes) > 15:
        raise ValueError("Invalid detection count")
    clean = []
    for box in boxes:
        xyxy = box.get("xyxy")
        if not isinstance(xyxy, list) or len(xyxy) != 4:
            raise ValueError("Invalid detection coordinates")
        coords = [float(x) for x in xyxy]
        confidence = float(box.get("confidence"))
        if not all(math.isfinite(x) for x in coords+[confidence]):
            raise ValueError("Nonfinite detection")
        if not 0 <= confidence <= 1:
            raise ValueError("Invalid confidence")
        label = box.get("label")
        if not isinstance(label, str) or not 1 <= len(label) <= 60:
            raise ValueError("Invalid label")
        x1, y1, x2, y2 = coords
        x1, x2 = max(0, min(639, x1)), max(0, min(639, x2))
        y1, y2 = max(0, min(359, y1)), max(0, min(359, y2))
        if x2 <= x1 or y2 <= y1:
            continue
        clean.append({"xyxy": [round(x1), round(y1), round(x2), round(y2)],
                      "confidence": confidence, "label": label})
    return clean


class VisionBridge:
    def __init__(self, camera, container="harvey-ai"):
        self.camera = camera
        self.container = container
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.proc = None
        self._status = "Starting detector"
        self._boxes = []
        self._frame_time = 0.0
        self._inference_ms = None
        self._last_error_print = 0.0
        self.targets = Targets()

    def status(self):
        with self.lock:
            fresh = time.monotonic()-self._frame_time <= MAX_AGE
            result = {"status": self._status,
                    "objects": sorted(set(box["label"] for box in self._boxes)) if fresh else [],
                    "inference_ms": self._inference_ms,
                    "fresh": fresh}
        result['targets'] = self.targets.status()
        return result

    def boxes(self, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            fresh = now-self._frame_time <= MAX_AGE
        return self.targets.current(now) if fresh else []

    def set_status(self, message, clear=False):
        with self.lock:
            self._status = message
            if clear:
                self._boxes = []
                self._frame_time = 0.0

    def accept(self, payload, frame_id, captured_at):
        if payload.get("frame_id") != frame_id:
            raise ValueError("Mismatched detection frame")
        boxes = validate_boxes(payload)
        duration = float(payload.get("inference_ms", 0))
        if not math.isfinite(duration) or duration < 0:
            raise ValueError("Invalid inference time")
        boxes = self.targets.update(boxes, captured_at)
        with self.lock:
            self._boxes = boxes
            # Use capture time, never receipt time: slow/stale results expire.
            self._frame_time = captured_at
            self._inference_ms = duration
            self._status = "Detecting" if time.monotonic()-captured_at <= MAX_AGE else "Detector catching up"

    def read_message(self):
        while not self.stop.is_set():
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("GPU worker stopped; inspect its terminal error")
            if line.startswith(PREFIX):
                payload = json.loads(line[len(PREFIX):])
                if not isinstance(payload, dict):
                    raise ValueError("Invalid worker reply")
                return payload
            if line.strip():
                print("AI:", line.strip(), flush=True)
        return None

    def run(self):
        try:
            source = Path(__file__).with_name("vision_worker.py")
            subprocess.run(["docker", "exec", self.container, "mkdir", "-p",
                            "/tmp/harvey_vision"], check=True, timeout=15)
            subprocess.run(["docker", "cp", str(source),
                            self.container+":/tmp/harvey_vision/vision_worker.py"],
                           check=True, timeout=15)
            if self.stop.is_set():
                return
            self.set_status("Loading YOLO model; first run may download weights")
            self.proc = subprocess.Popen([
                "docker", "exec", "-i", self.container, "python3", "-u",
                "/tmp/harvey_vision/vision_worker.py",
            ], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
               encoding="utf-8", bufsize=1)
            ready = self.read_message()
            if ready is None:
                return
            if ready.get("type") != "ready":
                raise RuntimeError(ready.get("error", "Detector failed to load"))
            print("AI READY:", ready.get("model"), "on", ready.get("gpu"), flush=True)
            self.set_status("Detector ready")
            previous_id = -1
            while not self.stop.is_set():
                frame = self.camera.raw_snapshot()
                if frame is None or frame[1] == previous_id:
                    self.stop.wait(0.05)
                    continue
                jpeg, frame_id, captured_at = frame
                previous_id = frame_id
                started = time.monotonic()
                request = {"frame_id": frame_id,
                           "jpeg": base64.b64encode(jpeg).decode("ascii")}
                self.proc.stdin.write(json.dumps(request)+"\n")
                self.proc.stdin.flush()
                result = self.read_message()
                if result is None:
                    return
                if result.get("type") == "result":
                    self.accept(result, frame_id, captured_at)
                else:
                    self.set_status("Detector error: "+str(result.get("error", "unknown")), clear=True)
                    if time.monotonic()-self._last_error_print > 5:
                        self._last_error_print = time.monotonic()
                        print("AI ERROR:", result.get("error"), flush=True)
                # Never queue frames: process newest image at at most four cycles/sec.
                self.stop.wait(max(0, 0.25-(time.monotonic()-started)))
        except Exception as exc:
            self.set_status("Detector unavailable: "+str(exc), clear=True)
            print("AI UNAVAILABLE:", exc, "- camera and manual arm control continue", flush=True)
        finally:
            self.close_worker()

    def close_worker(self):
        proc = self.proc
        if proc is None:
            return
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            # Closing stdin lets the in-container worker exit after current inference.
            proc.terminate()
        except OSError:
            pass

    def close(self):
        self.stop.set()
        self.close_worker()


def draw_boxes(cv2, frame, boxes):
    for box in boxes:
        x1, y1, x2, y2 = box["xyxy"]
        selected=box.get('selected',False)
        label = f'{"TARGET " if selected else ""}#{box.get("id", "?")} {box["label"]} {box["confidence"]:.0%}'
        colour = (70, 225, 255) if selected else (255, 225, 90)
        cv2.rectangle(frame, (x1, y1), (x2, y2), colour, 3 if selected else 2)
        (width, height), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.48, 1)
        baseline = max(height+5, y1-5)
        text_x = min(x1, max(0, 640-width-4))
        cv2.rectangle(frame, (text_x, baseline-height-4),
                      (min(639, text_x+width+4), baseline+3), (12, 30, 15), -1)
        cv2.putText(frame, label, (text_x+2, baseline),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.48, colour, 1, cv2.LINE_AA)
