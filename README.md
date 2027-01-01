# board

A wall dashboard and a Pixoo-64 status board, fed by one always-on machine —
a Mac mini or a Raspberry Pi.

- **Wall display** — a 16:9 kiosk page: clock, weather, news, DirtCheck, what's playing, home services
- **Pixoo-64** — 64×64 screens that go with whatever the sign is showing, and photos in between
- **LED sign** — a clock that takes turns with weather, alerts, messages and more

All of them read from the same `data/` directory.

---

## Fresh Pi, start to finish

### 1. Before writing the card

In Raspberry Pi Imager, click the gear icon and set:

- hostname → `board`
- enable SSH, paste your MacBook's public key
- wifi SSID and password
- username and locale

Choose **Pi OS Desktop** for the wall display, or **Lite** if you only want the Pixoo.

Doing this here means you never need a monitor or keyboard on the Pi.

### 2. Boot and connect

```bash
ssh you@board.local
```

### 3. Install

```bash
git clone https://github.com/YOU/board.git
cd board
./setup.sh
```

That installs nginx and the Python libraries, creates the web root, does a
first data pull, installs the cron job and the services (`pixoo`, `control`,
`ticker` and `guest`), and sets up kiosk autostart if a desktop is present.

### 4. Fill in local_config.py

It holds what's particular to this machine, and never goes to GitHub:

```bash
cp local_config.example.py local_config.py
nano local_config.py
sudo systemctl restart pixoo control ticker guest
```

| Value | Where to find it |
| --- | --- |
| `PIXOO_IP` | Divoom app → your device → settings |
| `SIGN_ADDR` | The LED sign's Bluetooth address. Blank leaves it off. |
| `JELLYFIN_KEY` | Jellyfin → Dashboard → API Keys. Blank drops what's playing. |
| `GRIDWATCH_URL`, `GRIDWATCH_TOKEN` | Optional. GridWatch's address, like `http://192.168.1.50:8080`, and what `sudo gridwatch led-token` prints there. Blank leaves it out. |
| `PIHOLE_HOST` | Optional. Address of the Pi-hole box. Blank drops the screen from the rotation. No credential needed on v6 with no web password set. |

Give the Pixoo a DHCP reservation in your router so its IP doesn't move.

### 5. Start it

```bash
sudo systemctl start pixoo
```

Wall display is at `http://board.local/`, and the kiosk comes up on reboot.

---

## Running it on a Mac mini instead

If the Mac mini is already awake around the clock, it's a fine host for the
Pixoo half — no Pi needed.

```bash
git clone https://github.com/YOU/board.git
cd board && ./setup-mac.sh
```

That installs into a venv inside the repo and runs everything through
`launchd` instead of systemd and cron. Data lands in
`~/Library/Application Support/board/data`. The dashboard is served at
`http://localhost:8080/`.

**Disable sleep first.** A sleeping Mac stops the board:

```bash
sudo pmset -a sleep 0 disksleep 0
```

**The wall display is still a Pi job.** A Mac can't sensibly sit in kiosk mode
on its only monitor while you're also using it. If you want both, run
`setup-mac.sh` on the mini for the Pixoo and `setup.sh` on a Pi for the wall.
They can point at the same repo.

Useful commands:

```bash
tail -f pixoo.log
launchctl list | grep com.board
launchctl kickstart -k gui/$(id -u)/com.board.pixoo   # restart after a pull
launchctl bootout gui/$(id -u)/com.board.pixoo        # stop
```

## Files

| File | What it does |
| --- | --- |
| `config.py` | Shared settings, tracked by git |
| `local_config.py` | Machine-specific values, never committed |
| `board.py` | Draws and pushes the Pixoo-64 screens |
| `index.html` | The wall dashboard |
| `pihole.py`, `piholepage.py` | Reads one or two Pi-holes, and the panel's `/pihole` page that adds them up |
| `timelapse.py`, `timelapsepage.py` | A photo a minute from a camera at home, a video of each day, and the panel's `/timelapse` page |
| `control.py` | Web panel on :8081 — both displays, uploads, and the wall's two editors |
| `layout.py` | Wall slots, and the drag-and-drop layout editor |
| `wallmedia.py` | Wall-resolution photo/GIF/video processing |
| `wallpage.py` | Gallery page — uploads and per-image framing |
| `dirtcheck.py` | Reads DirtCheck's events + status into flag state and track rows |
| `nascar.py` | Next race per series |
| `jellyfin.py` | Now-playing state and artwork |
| `movies.py` | Intermissions, movies new to the library, and picking one to watch |
| `skywatch.py` | Space station passes, meteor showers, aurora and lunar eclipses, when the sky's clear |
| `signair.py` | Air quality, when it's bad |
| `signbattery.py` | The backup battery when it's low and Starlink when it's down, from GridWatch on another Pi |
| `updates.py` | Big new versions of Jellyfin, Home Assistant, Pi-hole and Uptime Kuma |
| `pixooscenes.py` | Moving pictures for the Pixoo: a storm, a sunset, the night sky |
| `kuma.py` | Uptime Kuma service health |
| `pihole.py` | Pi-hole v6/v5 stats |
| `pixoomodern.py` | Draws every Pixoo screen |
| `pixootype.py` | The Pixoo's lettering |
| `sysnet.py` | Pi health and network health; run standalone to inspect |
| `lifx_jf.py` | Lights a LIFX lamp in the poster's color, dimly, while Jellyfin plays |
| `ticker.py` | Clock and info ticker on the Bluetooth LED sign |
| `signlink.py` / `signfont.py` | Talks to the sign; also puts any text on it |
| `signpage.py` | The panel's `/sign` page: everything the sign can be told |
| `guest.py` | Messages, photos and short clips from people with a private link, reachable from outside |
| `guestphotos.py` | Guests' photos for the Pixoo, in `guest_photos/`, deleted after a day unless kept |
| `needed.py` | What has to be going on before some screens and cards bother showing |
| `modules.py` | One row on the settings page for each thing the displays show, with a switch and a picture for each |
| `pixoolook.py` | Those pictures of the Pixoo's screens |
| `shownow.py` | Something picked by hand for the Pixoo to show right away |
| `sundown.py` | Whether it's dark out, from the date and place |
| `backon.py` | Switching a card or screen off for a while, and when it comes back |
| `pixelart.py` | The little weather pictures they both use |
| `pixooterm.py` | The Pixoo's weather typed out like a terminal, after wttr.in |
| `photoedit.py` | The crop editor both pages use |
| `signemoji.py` | Pixel emoji for messages |
| `pictest.py` | Checks whether the sign can scroll in full color |
| `qrtest.py` | Checks whether a phone can read a QR code off the Pixoo |
| `signweather.py` | Draws three days of weather for the sign |
| `signsky.py` | Weather right now, with an icon that can move |
| `signtimer.py` / `signrain.py` | Kitchen timers, and rain or a freeze on the way |
| `signpages.py` | Long text as screens of two small lines instead of scrolling |
| `signsplit.py` | Two smaller cards sharing the LED sign |
| `signhome.py` | Sign cards for reminders and Pi health |
| `signholiday.py` | Holiday colors, greetings and the New Year's countdown |
| `signpower.py` | Estimates the risk of a power outage from the weather |
| `pixoohome.py` | What the Pixoo's house screens show |
| `together.py` | Lets the Pixoo match whatever the sign is showing |
| `backup.py` | The nightly copy to another computer, and putting it back |
| `safefile.py` | Saves settings so a power cut can't wipe them |
| `signstocks.py` | The day's biggest stock movers |
| `fetch.py` | Pulls RSS feeds and NWS alerts past CORS |
| `pixoo_client.py` | One HTTP POST to the device |
| `setup.sh` | Installs all of the above on a Pi |
| `setup-kiosk.sh` | Chromium kiosk + screen schedule on the wall Pi |
| `kiosk-run.sh` / `screen.sh` | Kiosk launcher and blanking helper |
| `setup-mac.sh` | Same as setup.sh, for a Mac mini (launchd instead of systemd) |

## The wall board

Modules are arranged into **slots** — rectangles on a 12x18 grid holding an
ordered list of modules. Slots cannot overlap. Each has a mode:

- **One** — a single module
- **Takeover** — first module with something to show; list order is priority
- **Rotate** — cycle those with something to show, N seconds each

Edit at `:8081/layout`. Gallery uploads and per-photo framing at `:8081/gallery`.

| Module | Shows |
| --- | --- |
| Flag strip | Racing tonight, rained out, or standby |
| Racing | 3 dirt tracks and 3 NASCAR series |
| Weather | Now, three-day forecast, and NWS alerts |
| Radar | Rain moving in, with the three tracks pinned |
| Wire | Headlines from the feeds picked at `:8081/sign`, or `NEWS_FEEDS` until then |
| Now playing | Jellyfin, only while something streams. The poster fills the Pixoo, and its colors go on the sign unless others are picked |
| Services | Uptime Kuma health |
| Pi-hole | Share of DNS blocked today, and traffic |
| Gallery | Photos, GIFs and clips you've uploaded |

## The screens

Drawn in `pixoomodern.py`: smooth type, soft gradients, and a color that says
how things are before you've read a word.

| Screen | Shows |
| --- | --- |
| `flag` | the three dirt tracks, the next date and the chance of rain |
| `weather` | now, high and low, and three days ahead |
| `nascar`, `podium` | the next races; the running order, grid or finish |
| `photo` | your uploads |
| `services`, `pi` | whether everything at home is up, and how the Pi is |
| `jellyfin` | what's playing |
| `agenda` | reminders that are due |
| `holiday`, `power` | only on or near a holiday, or when an outage is likelier |

Rotation has three moods: race nights give the tracks 30 seconds, mornings
lead with weather, and the rest of the day spreads evenly.

## Checking on things

```bash
systemctl status pixoo
journalctl -u pixoo -f
python3 board.py --screen weather      # force one screen
python3 board.py --preview out/        # render PNGs, no device needed
```

`--preview` works anywhere, including your MacBook. Useful for changing a
layout without touching the Pi.

## Wiring in real data

Demo data is only for `--preview`. A source that doesn't answer, or whose answer
makes no sense, leaves its last good numbers up, marked old after an hour. The
settings page says which one, under Settings > Where the data comes from.

**DirtCheck** — `events.json` (season schedule + track metadata) and
`status.json` (per-event flag, rain probability). Handled in `dirtcheck.py`.

**BathroomReport** — `analytics-data.json` at the site root, GA4 daily figures
and Google clicks. Handled in `brstats.py`.

If either moves, change `config.py`. If the shape changes, change the mapping
module, not the drawing code.

## Notes

- The Pixoo dims to 12% between 10pm and 6am. Adjust in `config.py`.
- Lettering is drawn dot by dot, so it stays crisp: small letters in `pixootype.py`,
  headings in Adobe's Helvetica screen fonts (`fonts/`, with their notice). Shapes are
  drawn eight times too big and shrunk, which is what makes them smooth.
- The Pixoo client is `pixoo_client.py` rather than the PyPI `pixoo` package,
  which needs Python 3.10+. The device API is one HTTP POST.
- If the Pixoo is unplugged, the board waits for it and carries on when it's back.
- The settings page only answers to this machine's IP address, `.local` or Tailscale
  name. Any other name gets a 403, so another website can't pass itself off as it.

### Backup

Every night at 3:40, `backup.py` copies the settings, guest links and pictures to another computer's own
drive (a `board-backup` folder in that account), over SSH. The settings page says when it last worked,
under Pi health. `setup.sh` installs the schedule. To say where it goes, once:

```bash
ssh-keygen -t ed25519 -N "" -f ~/.ssh/board_backup
ssh-copy-id -i ~/.ssh/board_backup.pub name@computer.local       # asks for that computer's password
echo 'BACKUP_TO = "name@computer.local"' >> local_config.py
python3 backup.py                        # do one now
```

On a Mac, that needs Remote Login switched on under Sharing. A path like `/mnt/stick` works too, for a drive
plugged in here.

After a dead card: set the Pi up as above, do those steps again, but instead of the last one:

```bash
python3 backup.py --list
python3 backup.py --restore              # or --restore 2026-12-28
sudo systemctl restart pixoo control ticker guest
```

The settings file has keys and guest links in it, so don't share that folder. Copies of the services
and the cron jobs are in it too, under `system/`, for reference. Jellyfin and Uptime Kuma aren't included.

### Time lapse

For a Wi-Fi camera that uses the EseeCloud, IP Pro or VR Cam kind of app, read over the house network:

```bash
./timelapse.sh 192.168.1.173
```

It takes photos in daylight, plus 45 minutes at dawn and dusk. Pick which time lapses to make at
`:8081/timelapse`, and it works out how often: every minute for a day's, every 10 for a week's, every 30 for the rest. Run it again with a new address to switch cameras, and reserve that address in the router.
`./timelapse.sh --off` stops it and keeps everything.

The same photos make every video: each day, week (from Sunday), month and year, and all of it since the start.
A day uses every photo, a week one every 10 minutes, and the rest one every half hour from
8 AM to 4 PM, so every day matches and none are dark, or one a day near noon.
They're made by themselves when the day, week, month or year is over, if they'd run 3 seconds or more. The ones
since the start are only made when you ask. The **Videos** tab lists
them all, to play, download or delete. Deleting a video leaves the photos alone, and a video you delete isn't made again
unless you ask or it has new photos.

The camera writes its name on every picture. Videos cover it, unless that's turned off on the page. Photos keep it.

Look through the photos themselves at `:8081/timelapse/photos`, by month, week, day and hour.

It's all in `/srv/timelapse`: photos for 400 days, and videos until you delete them. A year at a photo a minute is
about 60 GB. Photos stop if the drive gets under 10% free. None of it is in the nightly backup.

To watch in Jellyfin, add a library: type Home Videos and Photos, folder `/srv/timelapse/videos`.

### Colors on the sign

The usual ones, from the top of `ticker.py`. Any can be changed under Colors on the Modules tab.

| Color | Means |
|---|---|
| White | The words themselves |
| Red | Something's wrong, or a stock fell |
| Orange | Needs a look, or it's hot (80 and up) |
| Yellow | For you to do or watch out for: reminders, timers, weather watches |
| Green | Good, or mild out (50 to 79) |
| Blue | Cold (33 to 49), and rain |
| Icy blue | Freezing and below |
| Pink | Counting down to something |
| Teal | Pi-hole |
| Violet | Who a message is from, and when, and what's new in the library |

Now playing uses the poster's colors, and a holiday its own. Racing is only on the Pixoo.

### Pixoo scrolling race order

The `podium` screen now uses the full field for Cup, Xfinity and Trucks for running order, finishing
order, and the starting lineup. The large coloured header has been removed;
compact race context stays above the scrolling lower panel. Lists that fit
remain still. Longer lists scroll vertically and complete one full cycle
before rotation (about 74 seconds for 40 drivers at Normal speed). The existing `nascar`
schedule screen, wall display, result cache, and screen controls are unchanged.
Old top-three result caches still display until a full field is fetched.
Use `python3 -m unittest test_race_scroll` to run the offline regression checks.
Scrolling runs in `--loop`; `--once`, `--screen podium`, and PNG previews show
one still frame, as they do for other scrolling screens.

The Race field card in the control panel has Slow, Normal, Fast and Fastest
scroll-speed buttons. Changes save automatically and apply the next time
the race screen starts. Update both board.py and control.py, restart the
pixoo and control services, and reload the page to install this control.

Race field prioritizes the live series automatically. If multiple series
are live, it cycles through them on successive visits. When none are live,
it cycles through available grids and results. The compact context shows
CUP, XFN or TRK. Finished results are saved separately for each series.
Live order refreshes every 60 seconds, including while the screen is pinned.
Install board.py, nascar.py and control.py together for all-series support.

### LED sign clock and ticker

`ticker.py` drives a VEVOR S1696 (SpotLED, 96x16) over Bluetooth. It's a clock
with the weather outside, taking turns with whichever cards are switched on.

Both displays are set at `:8081`, in tabs (Now, Modules, Send, Settings), or on a computer with Now always open down the side: on and off, timers, messages, day and night
brightness, which cards show and how often, countdowns and guest links. Each
card has a live preview and a "Show it now" button.

The sign rests on the clock and the Pixoo on its photos until something matters. The weather, the forecast and
countdowns wait until they're worth seeing, and a new movie or update is said once. Each can be set to Always
instead. A severe weather warning
stays up for 10 minutes and is back 2 minutes later, for as long as it lasts, or 10 later at night. Outages,
watches, snow, rain about to start and power risk get 5 minutes and come back after 5; a freeze, bad air and Pi
trouble after 15. Several at once go by in one scroll, worst first, and take turns on the Pixoo. New messages and
timers still get through.

Pausing a movie for more than about 10 seconds makes it an intermission: how long is left on the sign, a
pause sign on the Pixoo, and warm white on the lamp. It ends with the pause, or after 10 minutes on the displays.

A movie new to Jellyfin pops up once by day, then takes its turn for 24 hours. More than three at once are
only counted. The first look just learns what's there, in `library.json`.

"Pick a movie" on the Now tab finds three unwatched ones that fit, and takes both displays through them for two minutes.

Snow or ice is on the sign up to 18 hours ahead: a fifth of an inch, any freezing rain, or a 50% chance of a
couple of hours of it. "Rain or snow soon" takes over for the last hour. Rain waits for morning if it's night;
snow and ice don't.

"Look up tonight" needs under 45% cloud. The space station counts if it gets 35 degrees up, 12 minutes ahead;
the rest show from 4 PM on the night. Its orbit is fetched once a day from CelesTrak, the aurora outlook every
three hours from NOAA, and both are kept in `sky.json`. Everything else is worked out here from `LAT` and `LON`.

A storm on its way, sunset and a guest's photo each have the sign, the Pixoo and the lamp do something together.
The lamp only joins in if it's already on (`lampcue.json` tells it when), and there's a switch for that under
Settings. Sunset is skipped while something is playing.

New versions are looked up once a day and mentioned for three days. Only a change in the first two numbers counts.

Stock movers need a free key from financialmodelingprep.com, in
`local_config.py` as `STOCKS_KEY`.

Set `SIGN_ADDR` in `local_config.py`, then:

```bash
python3 ticker.py --print                # preview, no sign needed
python3 ticker.py --tour                 # every card on the sign, 30 seconds each
sudo cp ticker.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now ticker
journalctl -u ticker -f
```

Close the sign's phone app first: the sign takes one connection at a time.
To put up your own text, stop the service, then
`python3 signlink.py "red:HELLO" "white: DAVE  "`.

#### Letting someone send messages from anywhere

A new message goes up by itself, right away. After that, everything one guest has up scrolls by together,
oldest first, each with the time it was sent. The Pixoo lists them under the name, sliding up if they don't all fit.

`guest.py` is a separate page that can only post a short message or a 64x64 photo for the Pixoo. It listens on
this machine alone; Tailscale Funnel gives it a public address. **Never point
Funnel at 8081** — the control panel has no password.

```bash
sudo cp guest.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now guest
curl -fsSL https://tailscale.com/install.sh | sh     # if it isn't installed
sudo tailscale up
sudo tailscale funnel --bg 8082                      # follow the link to allow it
```

Then make a link at `:8081/sign` and send it to them. "Turn off link" there ends
one person's access; `sudo tailscale funnel reset` closes the page to everyone.
