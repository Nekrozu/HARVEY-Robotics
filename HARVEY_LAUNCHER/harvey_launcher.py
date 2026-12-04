#!/usr/bin/env python3
"""Start the existing HARVEY applications together on the Jetson desktop."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import pwd
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import time
import urllib.request

HERE = Path(__file__).resolve().parent
SCRIPT = Path(__file__).resolve()
STOPPING = False


def run(command, **kwargs):
    return subprocess.run(command, check=True, timeout=30, **kwargs)


def occupied(port):
    with socket.socket() as connection:
        connection.settimeout(.3)
        return connection.connect_ex(('127.0.0.1', port)) == 0


def choose_device(paths, preferred, kind):
    choices = sorted({str(path) for path in paths if path.exists()})
    matches = [path for path in choices if preferred.lower() in path.lower()]
    if len(matches) == 1:
        return matches[0]
    if len(choices) == 1:
        return choices[0]
    if not choices:
        raise RuntimeError(f'No {kind} detected. Check its USB data connection, then start again.')
    raise RuntimeError(f'Multiple {kind} devices found. Set {kind} in launcher_config.json to the correct path:\n' + '\n'.join(choices))


def network_ip():
    result = run(['ip', '-j', '-4', 'route', 'get', '1.1.1.1'], capture_output=True, text=True)
    # Route lookup only; this does not contact an Internet service.
    address = json.loads(result.stdout)[0].get('prefsrc')
    if not address:
        raise RuntimeError('No Wi-Fi/LAN IPv4 route found. Connect the Jetson and Quest to the same network.')
    ipaddress.IPv4Address(address)
    return address


def user_identity():
    uid = int(os.environ.get('SUDO_UID', '-1'))
    if uid <= 0:
        raise RuntimeError('Start this launcher from the normal Jetson desktop account, without sudo.')
    return pwd.getpwuid(uid)


def drop_to(account):
    os.initgroups(account.pw_name, account.pw_gid)
    os.setgid(account.pw_gid)
    os.setuid(account.pw_uid)


def runtime_folder(uid):
    folder = Path('/run') / f'harvey-launcher-{uid}'
    if folder.is_symlink():
        raise RuntimeError('Unexpected launcher runtime symlink; refusing to use it.')
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.stat().st_uid != 0 or folder.stat().st_mode & 0o077:
        raise RuntimeError('Unexpected permissions on launcher runtime directory.')
    return folder


def existing_app(home):
    wanted = {home / 'HARVEY_FACE' / 'face.py', home / 'HARVEY_VOICE' / 'harvey_talk.py',
              home / 'HARVEY_VR' / 'hud_plus' / 'headset_voice.py',
              home / 'HARVEY_VR' / 'hud_plus' / 'harvey_vr.py'}
    for entry in Path('/proc').iterdir():
        if not entry.name.isdecimal() or int(entry.name) == os.getpid():
            continue
        try:
            args = (entry / 'cmdline').read_bytes().decode(errors='replace').split('\0')
            cwd = (entry / 'cwd').resolve()
            for arg in args[1:]:
                if arg.endswith('.py') and (cwd / arg).resolve() in wanted:
                    return f'{arg} (PID {entry.name})'
                if Path(arg).name == 'HARVEY_Face_Voice_Bridge.py':
                    return f'{arg} (PID {entry.name})'
        except (OSError, RuntimeError):
            continue
    return None


def tail(path):
    try:
        return '\n'.join(path.read_text(errors='replace').splitlines()[-15:])
    except OSError:
        return '(No log available.)'


def await_ready(process, check, label, log_path, seconds):
    deadline = time.monotonic() + seconds
    while not STOPPING and time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f'{label} exited.\n{tail(log_path)}')
        try:
            if check():
                print(f'READY: {label}', flush=True)
                return
        except (OSError, ValueError):
            pass
        time.sleep(.25)
    if STOPPING:
        raise InterruptedError()
    raise RuntimeError(f'{label} did not become ready.\n{tail(log_path)}')


def shutdown(children):
    # VR first, so its normal shutdown can request HOLD while serial is open.
    ordered = sorted(children, key=lambda item: item[0] != 'VR server')
    for label, process, log in ordered:
        if process.poll() is None:
            print('Stopping ' + label + '...', flush=True)
            try:
                os.killpg(process.pid, signal.SIGINT)
            except ProcessLookupError:
                continue
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    process.wait()
                    continue
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait()


def supervise():
    import fcntl
    global STOPPING
    account = user_identity()
    home = Path(account.pw_dir)
    runtime = runtime_folder(account.pw_uid)
    with (runtime / 'lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('HARVEY launcher is already running. Use Stop HARVEY first.')
        busy = [port for port in (8443, 8767, 8768) if occupied(port)]
        app = existing_app(home)
        if busy or app:
            raise RuntimeError('An existing HARVEY component is still running: ' +
                               (app or '') + ('; ports ' + ', '.join(map(str, busy)) if busy else '') +
                               '\nStop the old HARVEY terminals with Ctrl+C, then start this launcher again. Nothing was stopped automatically.')
        hud = home / 'HARVEY_VR' / 'hud_plus'
        voice_python = home / 'HARVEY_VOICE' / '.venv' / 'bin' / 'python3'
        face_python = home / 'HARVEY_FACE' / '.venv' / 'bin' / 'python'
        face_script = home / 'HARVEY_FACE' / 'face.py'
        bridge = HERE / 'HARVEY_Face_Voice_Bridge.py'
        for path in (voice_python, face_python, face_script, hud / 'harvey_vr.py',
                     hud / 'headset_voice.py', hud / 'vr-cert.pem', hud / 'vr-key.pem', bridge):
            if not path.exists():
                raise RuntimeError('Required file missing: ' + str(path))
        if not os.environ.get('DISPLAY') and not os.environ.get('WAYLAND_DISPLAY'):
            raise RuntimeError('Start this from the Jetson desktop so the face can open on its display.')
        config_file = HERE / 'launcher_config.json'
        config = json.loads(config_file.read_text()) if config_file.exists() else {}
        address = config.get('ip') or network_ip()
        ipaddress.IPv4Address(address)
        serial = config.get('serial') or choose_device(Path('/dev/serial/by-id').glob('*'),
                    '608dfad0f671f011929b039f1045c30f', 'serial')
        camera = config.get('camera') or choose_device(Path('/dev/v4l/by-id').glob('*video-index0'), 'c920', 'camera')
        for label, device in [('serial', serial), ('camera', camera)]:
            if not Path(device).exists():
                raise RuntimeError(f'{label} device is missing: {device}')
        env = os.environ.copy()
        env.update(HOME=str(home), USER=account.pw_name, LOGNAME=account.pw_name,
                   PATH=str(voice_python.parent) + ':' + os.environ.get('PATH', '/usr/bin:/bin'),
                   XDG_RUNTIME_DIR=f'/run/user/{account.pw_uid}', PYTHONUNBUFFERED='1')
        for key in ('SUDO_USER', 'SUDO_UID', 'SUDO_GID', 'SUDO_COMMAND'):
            env.pop(key, None)
        demote = lambda: drop_to(account)
        # Check the known working environment; do not install or update packages.
        run([str(voice_python), '-c', 'import piper'], env=env, preexec_fn=demote)
        run(['/usr/bin/python3', '-c', 'import cv2, serial'], env=env)
        if shutil.which('fuser'):
            for device in (serial, camera):
                result = subprocess.run(['fuser', str(Path(device).resolve())], capture_output=True, text=True)
                if result.returncode == 0:
                    raise RuntimeError(f'Device is busy: {device}. Close Serial Monitor or the other camera application first.')
        print(f'ESP32: {serial}\nCAMERA: {camera}\nQUEST: https://{address}:8443', flush=True)
        check_cert = subprocess.run(['openssl', 'x509', '-in', str(hud / 'vr-cert.pem'),
                                     '-noout', '-checkip', address], capture_output=True, text=True)
        if check_cert.returncode:
            print('NOTE: The HTTPS certificate may need updating for this network. Existing certificate files were preserved.', flush=True)
        if shutil.which('systemctl'):
            try:
                run(['systemctl', 'start', 'ollama'], capture_output=True, text=True)
            except (subprocess.SubprocessError, OSError) as error:
                print('WARNING: Ollama could not be started: ' + str(error), flush=True)
        if config.get('vision', True) and shutil.which('docker'):
            try:
                run(['docker', 'start', 'harvey-ai'], capture_output=True, text=True)
            except (subprocess.SubprocessError, OSError) as error:
                print('WARNING: Vision container could not be started: ' + str(error), flush=True)
        log_folder = home / 'HARVEY_LOGS' / time.strftime('%Y%m%d_%H%M%S')
        log_folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chown(log_folder.parent, account.pw_uid, account.pw_gid)
        os.chown(log_folder, account.pw_uid, account.pw_gid)
        (runtime / 'pid').write_text(str(os.getpid()))
        children = []
        handles = []

        def interrupted(*_):
            global STOPPING
            STOPPING = True

        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, interrupted)

        def start(label, command, cwd, as_user=True):
            if STOPPING:
                raise InterruptedError()
            log_path = log_folder / (label.lower().replace(' ', '_') + '.log')
            handle = log_path.open('w')
            log_path.chmod(0o600)
            os.chown(log_path, account.pw_uid, account.pw_gid)
            handles.append(handle)
            process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                       stdout=handle, stderr=subprocess.STDOUT, start_new_session=True,
                                       preexec_fn=demote if as_user else None)
            children.append((label, process, log_path))
            return process, log_path

        try:
            voice, voice_log = start('Headset voice', [str(voice_python), '-u', str(hud / 'headset_voice.py')], hud)
            await_ready(voice, lambda: occupied(8768), 'Headset voice', voice_log, 15)
            command = ['/usr/bin/python3', '-u', str(hud / 'harvey_vr.py'), '--ip', address,
                       '--serial', serial, '--camera', camera]
            if not config.get('vision', True):
                command.append('--no-vision')
            vr, vr_log = start('VR server', command, hud, as_user=False)
            context = ssl.create_default_context(cafile=str(hud / 'vr-cert.pem'))
            context.check_hostname = False  # Verified local certificate, loopback hostname only.
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context))

            def vr_ready():
                with opener.open('https://127.0.0.1:8443/face/state', timeout=1) as response:
                    return response.status == 200 and isinstance(json.load(response), dict)

            await_ready(vr, vr_ready, 'VR server', vr_log, 35)
            start('Face bridge', ['/usr/bin/python3', '-u', str(bridge)], HERE)
            start('Face', [str(face_python), '-u', str(face_script)], face_script.parent)
            print('\nHARVEY applications started.\n'
                  f'Open on Quest: https://{address}:8443\n'
                  'Enable headset microphone/audio on the page, then Start the HUD.\n'
                  'Keep the robot supported; this launcher does not start walking.\n'
                  f'Logs: {log_folder}\n'
                  'Leave this terminal open. Ctrl+C or Stop HARVEY closes these four applications.\n', flush=True)
            while not STOPPING:
                for label, process, log_path in children:
                    if process.poll() is not None:
                        raise RuntimeError(f'{label} exited.\n{tail(log_path)}')
                time.sleep(.5)
        finally:
            shutdown(children)
            for handle in handles:
                handle.close()
            (runtime / 'pid').unlink(missing_ok=True)
            print('HARVEY launcher stopped. Ollama and Docker were left running.', flush=True)


def stop():
    account = user_identity()
    path = runtime_folder(account.pw_uid) / 'pid'
    if not path.exists():
        print('No HARVEY launcher session is running.')
        return
    pid = int(path.read_text())
    try:
        args = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
        if str(SCRIPT).encode() not in args or b'--supervise' not in args:
            raise RuntimeError('Stored PID is not this HARVEY launcher; refusing to stop it.')
        os.kill(pid, signal.SIGINT)
        print('Stop requested. The launcher is closing its own applications.')
    except FileNotFoundError:
        print('That launcher session has already ended.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stop', action='store_true')
    parser.add_argument('--supervise', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if sys.platform != 'linux':
        parser.error('This launcher is for the Jetson Linux desktop.')
    if os.geteuid() != 0:
        if not sys.stdin.isatty():
            terminal = shutil.which('gnome-terminal')
            if not terminal:
                raise RuntimeError('Open a terminal and run: python3 ' + str(SCRIPT))
            subprocess.Popen([terminal, '--', '/usr/bin/python3', str(SCRIPT)] + (['--stop'] if args.stop else []))
            return
        if args.supervise:
            parser.error('Use the normal start command.')
        command = ['sudo', '-E', '/usr/bin/python3', str(SCRIPT), '--stop' if args.stop else '--supervise']
        code = subprocess.call(command)
        if code:
            input('\nHARVEY could not finish starting. Read the error above; press Enter to close. ')
        raise SystemExit(code)
    if args.stop:
        stop()
    elif args.supervise:
        supervise()
    else:
        parser.error('Run without sudo; the launcher requests it only when needed.')


if __name__ == '__main__':
    try:
        main()
    except (InterruptedError, KeyboardInterrupt):
        pass
    except Exception as error:
        print('HARVEY: ' + str(error), file=sys.stderr, flush=True)
        raise SystemExit(1)
