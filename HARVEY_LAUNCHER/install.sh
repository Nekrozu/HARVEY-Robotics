#!/usr/bin/env bash
set -euo pipefail
if [ "$(id -u)" -eq 0 ]; then
  printf '%s\n' 'Run this installer without sudo.' >&2
  exit 1
fi
harvey_source="$(cd -- "$(dirname -- "$0")" && pwd)"
harvey_target="$HOME/HARVEY_LAUNCHER"
mkdir -p "$harvey_target"
if [ "$harvey_source" != "$harvey_target" ]; then
  cp -- "$harvey_source/harvey_launcher.py" "$harvey_source/HARVEY_Face_Voice_Bridge.py" "$harvey_target/"
fi
if [ ! -e "$harvey_target/launcher_config.json" ]; then
  cp -- "$harvey_source/launcher_config.json" "$harvey_target/"
fi
chmod 700 "$harvey_target/harvey_launcher.py"
python3 - "$harvey_target" <<'PY'
from pathlib import Path
import shutil
import subprocess
import sys

target = Path(sys.argv[1])
desktop = Path.home() / 'Desktop'
if shutil.which('xdg-user-dir'):
    result = subprocess.run(['xdg-user-dir', 'DESKTOP'], capture_output=True, text=True)
    if result.returncode == 0 and result.stdout.strip():
        desktop = Path(result.stdout.strip())
locations = [Path.home()/'.local'/'share'/'applications']
if desktop != Path.home():
    locations.append(desktop)
def quote(value):
    value = value.replace('\\', '\\\\').replace('"', '\\"').replace('`', '\\`').replace('$', '\\$').replace('%', '%%')
    return '"' + value + '"'
for label, argument in [('Start HARVEY', ''), ('Stop HARVEY', ' --stop')]:
    body = ('[Desktop Entry]\nType=Application\nVersion=1.0\nName=' + label + '\n'
            'Comment=HARVEY face, headset voice and VR launcher\n'
            'Exec=/usr/bin/python3 ' + quote(str(target/'harvey_launcher.py')) + argument + '\n'
            'Terminal=true\nIcon=computer\nCategories=Utility;\n')
    for directory in locations:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (label.replace(' ', '-') + '.desktop')
        path.write_text(body)
        path.chmod(0o755)
        if directory == desktop and shutil.which('gio'):
            subprocess.run(['gio', 'set', str(path), 'metadata::trusted', 'true'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print('Installed. Open Start HARVEY on the desktop or in the application menu.')
print('If Ubuntu asks, right-click the desktop shortcut and select Allow Launching.')
print('Terminal alternative: python3 ' + str(target/'harvey_launcher.py'))
PY
