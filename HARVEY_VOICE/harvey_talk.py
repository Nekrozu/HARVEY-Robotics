import json
import re
import subprocess
import urllib.request
from pathlib import Path

OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
MODEL = "qwen3:1.7b"
PIPER_DATA = str(Path.home() / "HARVEY_VOICE/voices")
PIPER_MODEL = "en_US-lessac-medium"
RAW_AUDIO = "/tmp/harvey_reply.wav"
FX_AUDIO = "/tmp/harvey_reply_fx.wav"
WHISPER_BIN = str(Path.home() / "HARVEY_STT/whisper.cpp/build/bin/whisper-cli")
WHISPER_MODEL = str(Path.home() / "HARVEY_STT/whisper.cpp/models/ggml-base.en.bin")
MIC_DEVICE = "plughw:CARD=S,DEV=0"
INPUT_AUDIO = "/tmp/harvey_input.wav"
STT_OUTPUT = "/tmp/harvey_stt"
STT_TEXT = "/tmp/harvey_stt.txt"
LISTEN_SECONDS = 5

SYSTEM_PROMPT = """
You are HARVEY.

HARVEY stands for Hybrid Autonomous Robot for Various Engagement.

You are an embodied AI robot running locally on an NVIDIA Jetson Orin Nano.

Personality:
- Friendly
- Calm
- Curious
- Helpful
- Slightly playful
- Natural and conversational
- Keep spoken replies reasonably short, normally 1 to 3 sentences.

Important rules:
- Your name is HARVEY.
- Do not claim you can see something unless vision information has been provided.
- Do not claim you moved unless the robot control system confirms it.
- Do not invent sensor information.
- Your physical actions are handled by a separate safe robot control system.
"""

messages = [{"role": "system", "content": SYSTEM_PROMPT}]

def ask_harvey(user_text):
    # HARVEY_VISION_HOOK - actual detector results; all other prompts use Qwen.
    from harvey_vision_voice import handle_vision_command
    vision_reply = handle_vision_command(user_text)
    if vision_reply is not None:
        messages.extend([{"role": "user", "content": user_text},
                         {"role": "assistant", "content": vision_reply}])
        return vision_reply

    messages.append({"role": "user", "content": user_text})
    payload = {"model": MODEL, "messages": messages, "stream": False, "think": False}
    request = urllib.request.Request(OLLAMA_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=120) as response:
        result = json.loads(response.read().decode("utf-8"))
    reply = result["message"]["content"].strip()
    reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL).strip()
    messages.append({"role": "assistant", "content": reply})
    return reply

def speak(text):
    # Publish subtitles only; Piper, SoX and pw-play below remain unchanged.
    from harvey_vision_voice import announce_speech
    announce_speech(text)

    subprocess.run([
        "python3", "-m", "piper", "--data-dir", PIPER_DATA,
        "-m", PIPER_MODEL, "-f", RAW_AUDIO, "--", text
    ], check=True)
    subprocess.run([
        "sox", RAW_AUDIO, FX_AUDIO, "gain", "-7",
        "echos", "0.8", "0.8", "4", "0.55", "8", "0.40", "12", "0.30",
        "flanger", "0", "2", "5", "30", "0.4", "sine", "25", "lin"
    ], check=True)
    subprocess.run(["pw-play", FX_AUDIO], check=True)

FACE_STATE_FILE = Path("/tmp/harvey_face_state")

def set_face_state(state):
    try:
        FACE_STATE_FILE.write_text(state)
    except Exception:
        pass

def listen():
    set_face_state("LISTENING")
    print("\nHARVEY is listening...")
    subprocess.run([
        "arecord", "-D", MIC_DEVICE, "-f", "S16_LE", "-r", "16000",
        "-c", "1", "-d", str(LISTEN_SECONDS), INPUT_AUDIO
    ], check=True)
    subprocess.run([
        WHISPER_BIN, "-m", WHISPER_MODEL, "-f", INPUT_AUDIO,
        "-otxt", "-of", STT_OUTPUT, "-np"
    ], check=True)
    return Path(STT_TEXT).read_text().strip()

print("\nHARVEY VOICE AI\nLocal LLM: Qwen3 1.7B\nVoice: Piper + HARVEY metallic FX")
set_face_state("IDLE")
while True:
    try:
        command = input("\nPress ENTER to talk to HARVEY, or type /bye to exit: ").strip()
        if command.lower() == "/bye":
            goodbye = "Goodbye. Talk to you later!"
            print("HARVEY:", goodbye)
            set_face_state("SPEAKING")
            try:
                speak(goodbye)
            finally:
                set_face_state("IDLE")
            break
        user_text = listen()
        if not user_text:
            print("HARVEY didn't hear anything.")
            set_face_state("IDLE")
            continue
        print("YOU:", user_text)
        set_face_state("THINKING")
        print("HARVEY is thinking...")
        reply = ask_harvey(user_text)
        print("HARVEY:", reply)
        set_face_state("SPEAKING")
        try:
            speak(reply)
        finally:
            set_face_state("IDLE")
    except KeyboardInterrupt:
        set_face_state("IDLE")
        print("HARVEY stopped.")
        break
    except Exception as error:
        set_face_state("IDLE")
        print("ERROR:", error)
