#!/usr/bin/env python3
"""GPU worker inside the existing container. Reads JPEGs on stdin; no camera access."""
import argparse
import base64
import contextlib
import json
import sys
import time
from pathlib import Path

PREFIX = "HARVEY_VISION "


def emit(payload):
    print(PREFIX + json.dumps(payload, allow_nan=False), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="/tmp/harvey_vision/yolo11n.pt")
    args = parser.parse_args()
    try:
        # Model/download messages must not interfere with the JSON protocol.
        with contextlib.redirect_stdout(sys.stderr):
            import cv2
            import numpy as np
            import torch
            from ultralytics import YOLO
            if not torch.cuda.is_available():
                raise RuntimeError("CUDA unavailable in container")
            torch.set_num_threads(2)
            Path(args.model).parent.mkdir(parents=True, exist_ok=True)
            model = YOLO(args.model)
        emit({"type": "ready", "model": Path(args.model).name,
              "gpu": torch.cuda.get_device_name(0)})
    except Exception as exc:
        emit({"type": "fatal", "error": str(exc)})
        return 1

    for line in sys.stdin:
        frame_id = None
        try:
            if len(line) > 2_000_000:
                raise ValueError("Frame request too large")
            request = json.loads(line)
            frame_id = request["frame_id"]
            encoded = base64.b64decode(request["jpeg"], validate=True)
            image = cv2.imdecode(np.frombuffer(encoded, dtype=np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                raise ValueError("Invalid JPEG")
            started = time.monotonic()
            with contextlib.redirect_stdout(sys.stderr):
                result = model.predict(source=image, device=0, half=True, imgsz=416,
                                       conf=0.45, max_det=15, verbose=False,
                                       save=False)[0]
            boxes = []
            if result.boxes is not None:
                for xyxy, confidence, class_id in zip(
                    result.boxes.xyxy.cpu().tolist(), result.boxes.conf.cpu().tolist(),
                    result.boxes.cls.cpu().tolist()
                ):
                    boxes.append({"xyxy": xyxy, "confidence": confidence,
                                  "label": result.names[int(class_id)]})
            emit({"type": "result", "frame_id": frame_id,
                  "width": int(image.shape[1]), "height": int(image.shape[0]),
                  "boxes": boxes,
                  "inference_ms": round((time.monotonic()-started)*1000, 1)})
        except Exception as exc:
            emit({"type": "error", "frame_id": frame_id, "error": str(exc)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
