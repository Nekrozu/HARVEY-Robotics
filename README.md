# HARVEY Robotics

HARVEY (Hybrid Autonomous Robot for Various Engagement) is a final-year robotics prototype. A Meta Quest headset provides WebXR teleoperation of the robot’s arms and grippers over a local network. A Jetson handles the camera feed, object detection, voice interaction and display. An ESP32 drives the arm servos through a PCA9685.

## Hardware and software

| Component | Dependencies |
| --- | --- |
| VR and camera | NVIDIA Jetson Orin Nano, Meta Quest with Quest Browser, Logitech C920 or a compatible V4L2 webcam, reachable local Wi-Fi, Python 3 with OpenCV and pyserial, OpenSSL |
| Arm firmware | ESP32, USB serial, PCA9685, eight arm/gripper servos, suitable servo power supply, Arduino ESP32 core and Adafruit PWM Servo Driver library |
| Vision | NVIDIA-enabled Docker container named `harvey-ai`, CUDA PyTorch, OpenCV, Ultralytics and `yolo11n.pt` |
| Voice | Ollama with `qwen3:1.7b`, whisper.cpp with `ggml-base.en.bin`, a Python voice environment with Piper, Lessac voice files and SoX |
| Desktop face and launcher | PySide6 in the face environment. The launcher uses Linux tools including iproute2 and may request sudo for device access. |

Install external software and models from their original distributors. The recovered materials do not establish exact dependency versions.

## Setup on the Jetson

1. Back up the working Jetson installation. Review `SOURCE_MANIFEST.json` and compare the recovered files with the running system before replacing anything.
2. For the original launcher layout, place the four `HARVEY_*` directories in the Jetson desktop user's home directory and preserve the existing face and voice virtual environments. The voice script expects whisper.cpp under `~/HARVEY_STT` and Piper voice files under `~/HARVEY_VOICE/voices`.
3. Review the ESP32 sketch in `HARVEY_VR/hud_plus/HARVEY_Both_Arms` and confirm the wiring and channel mapping against the physical robot. The saved sketch uses PCA9685 address `0x40`, SDA 21, SCL 22 and channels 0–7. Secure the robot and clear the arms' range before enabling motion. Initial activation can move an arm to its configured home position.
4. Configure the serial device, webcam and Jetson network address in `HARVEY_LAUNCHER/launcher_config.json` if auto-detection is unsuitable. Start `HARVEY_LAUNCHER/harvey_launcher.py` as the desktop user. For a manual VR test from the HUD directory, run `python3 harvey_vr.py --ip JETSON_LAN_IP --serial ESP32_DEVICE --no-vision`, replacing both placeholders. The server generates local HTTPS files if needed. Keep the server on a trusted local network.
5. Connect the Quest to the same network, open the launcher’s HTTPS address in Quest Browser and grant headset permissions as needed. The browser face and spectator views are available at `/face` and `/spectator`.

## Source provenance and limitations

The development submission ZIP contains CAD and reference materials. This source collection comes from a separate workspace archive assembled from saved updates, user-supplied files and source listings. The 135-page final code PDF contains listings for the staged source files. The manifest records each file’s upstream source and checksum and identifies the two edits made for publication review.

- `HARVEY_VOICE/harvey_talk.py` was reconstructed from a later voice listing with the saved vision hooks. Verify it against the Jetson copy before deployment.
- `HARVEY_FACE/face.py` is the earlier blinking desktop face. The final native talking-face revision was unavailable. The included browser face uses server state.
- The source collection covers arm teleoperation. Walking is outside its scope. This review checked source integrity and syntax. Live Jetson, Quest and servo operation and target firmware compilation remain unverified.
- Hardware runs the application locally. A GitHub repository or showcase can document the prototype and distribute its source.
