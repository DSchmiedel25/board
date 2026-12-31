"""
local_config.example.py — copy to local_config.py and fill in.

    cp local_config.example.py local_config.py

local_config.py is in .gitignore, so it never reaches GitHub and never gets
overwritten by a pull. Anything set here wins over config.py.
"""

# Divoom app -> your device -> settings. Give it a DHCP reservation in your
# router so it doesn't move.
PIXOO_IP = "192.168.1.xxx"

# Jellyfin. Use localhost if the board runs on the Jellyfin box itself.
JELLYFIN_URL = "http://localhost:8096"
JELLYFIN_KEY = ""

# Pi-hole. Address of the box running it. Leave blank to drop the screen from
# the rotation entirely. On v6 with no web password set, no credential is
# needed — the API is open. Set PIHOLE_PASSWORD to an app password if you add
# one later (Settings -> Web interface / API -> Configure app password).
# `python3 pihole.py MAIN-ADDRESS SECOND-ADDRESS` fills these in for you.
PIHOLE_HOST = "192.168.1.xxx"
PIHOLE_PASSWORD = ""
PIHOLE_TOKEN = ""                # v5 only
PIHOLE2_HOST = ""                # a second Pi-hole, if you have one
PIHOLE2_PASSWORD = ""

# Health cards. SYS_MOUNTS is what gets a fullness bar — an unmounted path is
# skipped rather than erroring, so listing the media mount is safe even when
# the Mac Mini is off. Point SYS_WAN_HOST at something that answers ICMP fast
# and isn't the thing you're diagnosing: not your router, not a Tailscale peer.
SYS_MOUNTS = ["/", "/mnt/media"]
SYS_WAN_HOST = "1.1.1.1"
SYS_TAILSCALE = True
SYS_NET_EVERY = 60               # seconds between pings

# Uptime Kuma. Only set these if Kuma is NOT on this box at port 3001, or if
# your published status page uses a slug other than "board".
# KUMA_URL = "http://192.168.1.xxx:3001"
# KUMA_SLUG = "board"

# National Weather Service asks for a contact address and returns 403 without
# a plausible one. Only needed if NWS_ALERTS is on.
NWS_CONTACT = "you@example.com"

# LIFX bulb, if you run lifx_jf.py. Blank LIFX_IP leaves it off.
LIFX_IP = ""
# How bright it gets, in percent: playing, and paused.
# LIFX_BRIGHT = 5
# LIFX_PAUSED = 5

# GridWatch, if you run it: the backup battery when it's low, and Starlink when
# it's down. Run "sudo gridwatch led-token" on its Pi for the token.
GRIDWATCH_URL = ""               # "http://192.168.1.xxx:8080"
GRIDWATCH_TOKEN = ""

# Bluetooth LED sign, if you run ticker.py. Find the address with:
#   bluetoothctl --timeout 30 scan on >/dev/null; bluetoothctl devices | grep SpotLED
SIGN_ADDR = ""

# Stock movers on that sign. A free key from financialmodelingprep.com.
STOCKS_KEY = ""

# Where the nightly backup goes: another computer's own drive, over SSH
# ("name@computer.local"), or a drive plugged in here ("/mnt/stick").
BACKUP_TO = ""
