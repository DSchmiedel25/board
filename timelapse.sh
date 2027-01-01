#!/usr/bin/env bash
#
# timelapse.sh — time-lapse photos from a camera at home.
#
#   ./timelapse.sh 192.168.1.173      # set it up, or switch to another camera
#   ./timelapse.sh --off              # stop, and keep the photos and videos
#
# For cameras that use the EseeCloud, IP Pro or VR Cam kind of app. They're read
# over the house network, not through the app.

set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
USER_NAME="$(whoami)"
[ "$USER_NAME" != root ] || { echo "Run it without sudo: ./timelapse.sh ADDRESS"; exit 1; }

if [ "${1:-}" = "--off" ]; then
  sudo systemctl disable --now timelapse timelapse-camera 2>/dev/null || true
  echo "The time lapse is off. Your photos and videos are still in /srv/timelapse."; exit 0
fi
CAM=${1:-}
[[ "$CAM" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || { echo "Give the camera's address, like: ./timelapse.sh 192.168.1.173"; exit 1; }
VERSION=1.11.0
case "$(dpkg --print-architecture)" in
  arm64) ARCH=arm64; SUM=876cb62cd9140e8bb21db02b4539d44aed5b565bc24996cb94f8b9e87ea035f0;;
  amd64) ARCH=amd64; SUM=1929e3f41bbb9dae76e0180a25271f019c66e291aef316e225fd044fbb51686c;;
  *) echo "This needs 64-bit Raspberry Pi OS."; exit 1;;
esac
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT

read -r -s -p "The camera's password (nothing shows as you type; press Enter if it has none): " PW; echo
[ "${#PW}" -le 20 ] || { echo "These cameras only take passwords up to 20 characters."; exit 1; }

[ -x /usr/bin/ffmpeg ] || { echo "Installing ffmpeg..."; sudo apt-get update -qq; sudo apt-get install -y -qq ffmpeg; }
if ! echo "$SUM  /opt/timelapse/go2rtc" | sha256sum -c --status 2>/dev/null; then
  echo "Getting the camera reader (go2rtc $VERSION)..."
  curl -fsSL -o "$TMP/go2rtc" "https://github.com/AlexxIT/go2rtc/releases/download/v$VERSION/go2rtc_linux_$ARCH"
  echo "$SUM  $TMP/go2rtc" | sha256sum -c --status || { echo "That download isn't the version expected here, so it wasn't used."; exit 1; }
  sudo install -D -m 755 "$TMP/go2rtc" /opt/timelapse/go2rtc
fi

# The password goes in by standard input, so it never shows in the list of running programs.
printf '%s' "$PW" | python3 -c '
import json, sys
from urllib.parse import quote
url = f"bubble://admin:{quote(sys.stdin.read(), safe=str())}@{sys.argv[1]}:80/bubble/live?ch=0&stream=0"
print("""app:
  modules: [api, bubble, mjpeg]
api:
  listen: "127.0.0.1:11984"
  allow_paths: [/api/frame.jpeg]
streams:
  camera: """ + json.dumps(url))' "$CAM" > "$TMP/camera.yaml"
sudo install -D -m 600 -o root -g root "$TMP/camera.yaml" /etc/timelapse/camera.yaml
sudo install -d -m 755 -o "$USER_NAME" /srv/timelapse /srv/timelapse/photos /srv/timelapse/videos

sudo tee /etc/systemd/system/timelapse-camera.service >/dev/null <<'UNIT'
[Unit]
Description=Reads the time-lapse camera (go2rtc, reachable from this Pi only)
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=0

[Service]
# Its own throwaway user, so it can't read anything else here.
DynamicUser=yes
LoadCredential=camera.yaml:/etc/timelapse/camera.yaml
ExecStart=/opt/timelapse/go2rtc -config %d/camera.yaml
Restart=always
RestartSec=10
# Its messages can include the camera's password.
StandardOutput=null
StandardError=null
MemoryMax=400M
NoNewPrivileges=yes
CapabilityBoundingSet=
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK

[Install]
WantedBy=multi-user.target
UNIT
sudo tee /etc/systemd/system/timelapse.service >/dev/null <<UNIT
[Unit]
Description=Time-lapse photos and videos
After=network-online.target timelapse-camera.service
Wants=network-online.target timelapse-camera.service
StartLimitIntervalSec=0

[Service]
Type=simple
User=$USER_NAME
WorkingDirectory=$REPO
ExecStart=/usr/bin/python3 $REPO/timelapse.py
Restart=always
RestartSec=15
# Jellyfin and the displays come first.
CPUWeight=20
IOWeight=20
MemoryMax=1200M

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable -q timelapse-camera timelapse
sudo systemctl restart timelapse-camera timelapse
sudo systemctl try-restart control

echo "Trying the camera..."
sleep 3
for try in 1 2 3; do
  if curl -fsS -m 30 -o "$TMP/try.jpg" "http://127.0.0.1:11984/api/frame.jpeg?src=camera" 2>/dev/null && [ -s "$TMP/try.jpg" ]; then
    echo "It works. Open http://$(hostname).local:8081/timelapse"; exit 0
  fi
  sleep 3
done
echo "No photo yet. Check that the camera is on, its address is $CAM, and the password is right, then run this again."
echo "It keeps trying by itself in the meantime."
exit 1
