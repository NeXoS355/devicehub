# huesync

Local control for Philips Hue lights (Bridge, CLIP v2) from the terminal, plus
screen-to-light and music-to-light sync via the Entertainment API. Python 3.10+, standard library
only — no cloud account, no third-party packages. Screen sync additionally uses
the system's PyGObject and GStreamer (`python-gobject`, `gst-plugin-pipewire`),
which KDE already ships.

## Quick start

```sh
python3 -m huesync discover          # find devices on the LAN
python3 -m huesync pair              # press the bridge's round link button
python3 -m huesync tui               # interactive UI
```

Optional install so `huesync` is on PATH: `pipx install .` or `pip install --user -e .`

Credentials, the portal restore token and the saved screen-sync settings land in
`~/.config/huesync/config.json` (mode 0600).

### Development

```sh
python3 -m venv --system-site-packages .venv   # system packages: PyGObject, GStreamer
.venv/bin/pip install pytest numpy
.venv/bin/python -m pytest tests -q
```

`numpy` is optional and only speeds up the zone averaging; `--system-site-packages`
is required because PyGObject is not installed from PyPI here.

## Discovery

Three strategies, merged and deduplicated:

1. **mDNS** — queries `_hue._tcp.local.` (own minimal DNS-SD implementation, so
   no `zeroconf` dependency).
2. **N-UPnP** — `https://discovery.meethue.com` (needs internet).
3. **Subnet probe** — only if 1 and 2 found nothing: parallel fingerprint of
   every host on the local subnets. A bridge answers `GET /api/config`
   unauthenticated.

Override with `huesync pair --bridge-ip 192.168.x.y`.

## Pairing

`POST https://<ip>/api` returns error type 101 until the round link button is
pressed, then hands back an application key (sent as `hue-application-key`) and
a client key — the DTLS pre-shared key for the Entertainment API, which is
issued **only** at pairing time and cannot be read back later. Without it,
screen sync is unavailable and you have to pair again.

Note: the bridge's link button gives **no visible feedback** — the LED neither
blinks nor changes colour. A press silently opens a ~30 s window.

The bridge uses a self-signed certificate bound to its bridge id, so TLS
verification is disabled (`huesync/http.py`) — fine on a LAN link, not over WAN.

## The terminal UI

```sh
huesync tui
```

Every function is a row showing its current value, and the footer explains the
selected row in plain words — there is no key vocabulary to memorise. Lights and
groups come first, then every screen-sync setting.

```
 H U E S Y N C                                           bridge 192.168.0.10  
 ──────────────────────────────────────────────────────────────────────────────
 L I G H T S   &   G R O U P S           W H A T   Y O U R   R O O M   S E E S
   ▣ Deckenlampe      ██········  25%
   ▣ TV               off                screen · 8×1 zones
   ▣ Wohnzimmer       ██········  25%    ┌──────────────────────────────┐
     Hue color lamp 1 ██········  21%    │ ░░░░░░░░▒▒▒▒▒▒▓▓▓▓░░░░░░░░░░ │
     Hue color lamp 2 ███·······  29%    └──────────────────────────────┘
     Hue play 1       off                     ▲                    ▲
 S C R E E N   S Y N C                   Hue color lamp 1
   Screen sync        streaming · 25 fps x -0.70  y -0.60   7% of full
 > Zones across       8                  Hue color lamp 2
   Zone blend         0.50               x +0.70  y -0.60   9% of full
   Exposure           1.00
   ...
 ──────────────────────────────────────────────────────────────────────────────
 How many columns the picture is split into. Splitting only pays off along an
 ↑↓ move · ←→ change · a all off · r reload · q quit
```

The right-hand panel is the point: the zone strip is painted in the colours
being streamed right now (16-bit RGB quantised onto the 6×6×6 xterm cube, or the
24-step grey ramp for neutral colours — desktop content is usually near-grey),
and the `▲` markers sit under the column each lamp actually **samples** — which
is its room position scaled by the sample spread, not the room position itself.
Each lamp's line names both. The mapping is shown, not described.

The header carries the process's CPU cost next to the bridge address, in both
units that matter:

```
cpu 0.9%  ·  0.15 core
```

The first figure is the share of the whole machine, which is what a task
manager shows (KDE's System Monitor divides by every core). The second is cores
actually used, which is what tells you whether one thread is saturating. On a
16-core box the same load reads 0.9 % one way and 15 % of a core the other —
both correct, and quoting only one of them invites exactly that confusion.

Measured while streaming one 2560×1440 screen at 25 fps: **0.15 core, about
0.9 % of a 16-core machine**, cross-checked against `/proc/<pid>/stat` over an
18-second window (0.91 %). Idle reads 0 %. The reading is smoothed with a
3-second time constant, because polling the bridge every few seconds is a real
CPU spike and a raw one-second window swings between 0 and half a core.

Keys adapt to the selected row and are listed in the footer: `↑↓` move,
`←→` change (`⇧←→` for a bigger step), `enter`/`space` act, `0-9` set a light's
brightness, `[ ]` its warmth, `a` all groups off, `r` reload, `q` quit.

The frame rate stops at 25: the bridge streams 25 updates per second per area
and coalesces anything faster, so higher values would only cost CPU and Zigbee
airtime. Measured locally the pipeline itself sustains 60 fps (16.7 ms median
between frames), which is why the ceiling is stated rather than discovered.

Changing zones, blend, zone pick, depth flip, exposure, gamma, saturation or
smoothing takes effect **while the stream runs** — `Mapping` and `Tuning` are
re-read every frame, and the weights are rebuilt only when the mapping actually
changed. Changing the area, the frame rate or the captured screen restarts the
stream by itself.

When the grid splits an axis the lamps do not spread along, the footer turns the
explanation into a warning instead:

```
 all lights share nearly the same depth (y) (spread 0.00); rows=3 samples
 unevenly across a span of 1.33 -- consider rows=1
```

### Leaving the room in a usable state

A stream can end on any colour at any level, including nearly black, which looks
broken rather than off. So when screen sync stops — whether by `q`, by Ctrl-C or
by the row toggle — the lamps in the area are set to a neutral warm white at
medium brightness (mirek 370, about 2700 K, at 50 %).

The three "When sync ends" rows change that: `warm white`, `lamps off`, or
`last colour` to leave it untouched. On the command line it is
`--on-exit warm|off|keep` with `--exit-mirek` and `--exit-brightness`.

This only works after the stream is released — while one is active the next
frame overwrites any ordinary command.

## Screen sync (monitor → lights)

Mirrors the screen onto an entertainment area. Nothing enters the video path, so
the monitors keep DisplayPort at full refresh rate — no HDMI hop, no 4K60 cap.

```sh
huesync area create Monitor --lights "color lamp 1,color lamp 2"
huesync area place Monitor --light "color lamp 1" --x -0.7 --y -0.6   # back-left
huesync area show  Monitor --zones 8x1        # print the mapping and check it
huesync screensync --zones 8x1 --save         # --save makes the TUI use these too
```

### The projection

The screen is laid flat onto the room's floor plan:

```
    screen x (left -> right)   ->  room x (-1 left .. +1 right)
    screen y (top  -> bottom)  ->  room y (-1 back .. +1 front)
```

Top-left of the picture therefore drives lights at the back-left of the room.
Room z (height) is deliberately ignored — a flat projection has no height axis,
and folding it in would make two lights at different heights but the same floor
position fight over one zone. Pass `--flip-y` if the top of the picture should
drive the lights nearest you instead.

`huesync area show` prints which channel dominates which zone:

```
screen, 8x1 zones  (top row = back of room)
| H | H | H | H | A | A | A | A |
H = ch0 Hue color lamp 1 at x=-0.70, y=-0.60, A = ch1 ... at x=+0.70, y=-0.60
```

...and warns when the grid does not fit the placement (see below).

### How wide each lamp reads

`--blend` (TUI row "Zone blend") is the width of each lamp's window **in zone
widths**, per axis. 1.00 means a lamp reads mostly its own zone; higher mixes
neighbours in.

It is relative on purpose. It used to be an absolute distance, which quietly
changed meaning whenever the grid changed — 0.5 spanned two zones across an
8-column grid but one across a 4-column grid. Worse, at two zones wide a lamp
standing over a black half of the screen still drew 11 % of its colour from a
red half elsewhere, so it glowed red while its marker sat on black:

```
left half black, right half red, 8 columns
  blend 2.0 → left lamp mixes (27,0,0) → sends (8991,0,0)   = 13.7 % red
  blend 1.0 → left lamp mixes  (0,0,0) → sends     (0,0,0)   = off
```

A stored absolute value is converted on load, so an old config keeps the window
it had rather than silently narrowing.

Because the window is what decides a lamp's colour, the panel draws it: under
each lamp's name is a shaded bar aligned with the zone strip, dense where that
lamp reads most.

```
        ▲                                ▲          ▲ = sampling centre
▲ centre · shading below = window (2.00 zones)
Hue color lamp 1
 ████████████▓▓▓▓▓▓▒▒▒▒▒▒░░░░░░                     reads well past its own zone
```

### How far apart the lamps sample

A lamp's room position decides which part of the picture it reads, but the two
need not be identical. `--spread` (TUI row "Sample spread") scales the sampled
points outwards or inwards before they meet the zone grid:

| spread | sampled at | measured on one screen |
|---|---|---|
| 0.60 | ∓0.42 (towards the centre) | both lamps 29 %, nearly identical |
| 1.00 | ∓0.70 (the room positions) | 7 % and 5 % |
| 1.40 | ∓0.98 (towards the edges) | 15 % and 13 % |

Raise it to make two lamps that stand close together still pick up clearly
different parts of the picture; lower it to keep them reading the middle, at the
cost of telling them apart. Values are clamped to the grid, so a large spread
parks a lamp on the outermost zone instead of off the screen. It scales depth
too, which only matters once the lamps differ in depth.

`spread` is part of the mapping identity, so changing it rebuilds the weights
immediately — the markers in the panel move as you hold the key.

### Zones vs. channels

`--zones COLSxROWS` is the *sampling* grid, not the number of outputs. A bridge
drives one channel per light (one per segment on a gradient device), so two
lamps give two independently controllable outputs no matter how fine the grid
is. More zones sharpen *which* pixels each lamp averages; `--blend` sets how
wide a lamp's window over the grid is.

### Only split an axis the lights spread along

Splitting an axis the lights do not spread along does not add resolution, it
adds bias. Two lamps both standing behind the monitor share one depth, so with
`rows=4` both sit 0.15 away from the back row and 1.35 from the front one; at
a one-zone window that weights the back row far higher and the bottom of the picture
all but disappears. `rows=1` weights every zone of that axis equally, which is
what "distinguish left from right, average top and bottom" means:

```
left half red, right half green   ->  lamp 1 red,     lamp 2 green
top blue, bottom yellow           ->  both neutral, identical
red only in the top-left corner   ->  lamp 1 red (diluted), lamp 2 off
```

`huesync area show` and `huesync screensync` print a warning when a grid splits
an axis whose lights are closer together than 0.2, naming the axis to collapse.

### Making it brighter

`--brightness` is an **exposure applied before gamma**, so the output scales by
roughly `brightness ** gamma` — 1.5 gives about 2.5x, not 1.5x. Applying it
after gamma (the first implementation) barely registered: a dark desktop yields
zone means of 3-8% of full scale, which gamma 2.2 has already crushed, so a
1.5x gain moved 148/65535 to 222/65535 — both visually off.

`--gamma` defaults to **1.0**, i.e. the sRGB zone mean is passed straight
through. An earlier default of 2.2 (on the assumption that the bridge wants
linear light) was simply wrong: measured on the same frozen frame, a normal
desktop came out at 0.5-0.8% of full scale with gamma 2.2 versus 9-11% at 1.0 —
visually off versus visibly lit. Raise gamma above 1.0 only to deepen contrast
on purpose.

| setting | peak output on one frozen desktop frame |
|---|---|
| `--gamma 2.2` (old default) | 0.5 % / 0.8 % |
| `--gamma 2.2 --brightness 1.5` | 1.1 % / 1.9 % |
| `--gamma 1.6 --brightness 1.2` | 2.7 % / 4.0 % |
| `--gamma 1.0` (default) | 8.7 % / 11.1 % |

```sh
huesync screensync --verbose                 # watch the values being sent
huesync screensync --brightness 1.4          # exposure, ~1.4x at gamma 1.0
huesync screensync --gamma 1.8               # darker mids, more contrast
```

`--verbose` prints the 16-bit RGB triples once a second, which is the quickest
way to tell "too dark" from "not running".

### Adjusting while it runs

A streaming light ignores ordinary CLIP v2 commands — `huesync light bri`, the
Hue app, the TUI arrow keys — because the next frame overwrites them 40 ms
later. The only live control is the stream's own tuning, and `Tuning` is
re-read every frame, so `screensync` takes keys while it runs (when stdin is a
terminal; piped or headless runs simply skip this):

| Key | Action |
|---|---|
| `+` `-` | exposure ∓0.1 |
| `[` `]` | gamma ∓0.1 |
| `s` `S` | saturation ∓0.05 |
| `m` `M` | smoothing ∓0.05 |
| `w` | write the current values to the config |
| `q` | stop |

Each change prints the full set, so you can dial it in and press `w` once it
looks right.

### Pipeline

1. **Capture** — `xdg-desktop-portal` ScreenCast hands out a PipeWire node;
   GStreamer downscales to a small RGB grid (default ~12 px per zone edge)
   before anything reaches Python. KDE asks which screen to share on the first
   run; the portal's restore token is saved per capture mode, so later runs
   start silently.
2. **Zones** — `zone_colors` averages each zone with integer edges, so every
   pixel belongs to exactly one zone. numpy's `add.reduceat` does it when numpy
   is installed; the pure-Python path is equivalent and tested against it.
3. **Weights** — each channel gets a normalised Gaussian window over the zone
   grid, centred on the light's room position (`--mapping nearest` assigns one
   zone instead). Weighting is steadier than hard assignment, which makes a
   light flip between zones whenever the picture shifts slightly.
4. **Colour shaping** — saturation boost around luma (greys stay grey), then an
   exposure, then gamma, then exponential smoothing. At 25 fps the default
   `--smoothing 0.6` has a time constant of −1/ln(0.6) ≈ 2 frames ≈ 78 ms.
5. **Stream** — HueStream v2 frames over DTLS-PSK to `<bridge>:2100` at 25 fps.

Measured on a 5120×1440 desktop: 40.1 ms median between frames (24.9 fps), zone
maths 0.06 ms, one `SSL_write` 0.1 ms.

### Picking the screen

The portal decides what gets captured, and KDE remembers that choice in the
restore token. Selecting "entire desktop" on a two-monitor setup arrives as a
single wide node (e.g. 5120×1440), so the zone grid spans both screens; picking
one screen gives just that monitor (e.g. 2560×1440+2560+0). `screensync` prints
the geometry it actually received:

```
capturing: 2560x1440+2560+0
```

Use `--pick` to discard the stored selection and get the dialog again. There is
no software crop: `videocrop`/`videobox` are not part of the GStreamer install
here, and letting the portal hand over one screen avoids moving the other
screen's pixels around only to throw them away.

If the portal offers the screens separately instead, `--all-screens` selects
several and composites them back into their real desktop layout via GStreamer's
`compositor`, using the position and size each stream reports. One PipeWire fd
is opened per source: the fd is a socket to the daemon, so sharing one (or a
dup, which is the same socket) between two `pipewiresrc` elements would
interleave two readers on one protocol stream.

### DTLS without a dependency

Python has no DTLS in the standard library and there is no packaged binding
here, so `huesync/dtls.py` binds the needed OpenSSL symbols through `ctypes`.
Two things that are easy to get wrong:

- `BIO_CTRL_DGRAM_SET_CONNECTED` takes an opaque `BIO_ADDR*`
  (`BIO_ADDR_rawmake`), not a bare `struct sockaddr`.
- In a `ctypes` callback, a `c_char_p` parameter arrives as an immutable Python
  `bytes`, which destroys the address the PSK callback must write into. Out
  pointers have to be declared `c_void_p`.

## Music sync (audio → brightness)

The music playing on the computer drives the lamps' **brightness only** — it
never picks a colour:

- with screen sync running, the screen sets the **hue** and the music the
  **whole brightness** (see *Base and swing* below). A dark scene therefore
  pulses as hard as a bright one; near-black zones fall back to warm white.
  Just scaling the screen colours, as earlier versions did, barely showed on
  a dark picture;
- without screen sync, the lamps use a neutral warm white (370 mirek, about
  2700 K) that pulses with the music;
- with no music playing, screen sync looks exactly as it does without music,
  and the warm white rests on the base. Music starting or
  stopping glides between the two; at intensity ≤ 30 % that glide obeys the
  same slew limit as the beats.

```sh
huesync screensync --music                # screen colours, music brightness
huesync audiosync                         # warm white, music brightness
huesync audiosync --music-mode spectrum   # (screensync) / --mode (audiosync)
```

In the TUI, music has its own section, "music sync" (lavender), below "screen
sync" (blue); each section head shows whether that sync is on, and a coloured
stripe marks every row that belongs to it. "Music sync" switches it on;
"Reacts", "Intensity", "Base", "Bass focus" and "Sensitivity" are live. Area,
frame rate and what happens when sync ends apply to both and sit under "for
both".

While the cursor is on a music setting, the right-hand panel switches from
the room to **what the music drives**:

- **wave** — the loudest sample of each frame over the last seconds. Each bar
  is stacked bottom-up: bright lavender is the share of the sound that drives
  the lamps (the bass), dim lavender the share that counts less (mids, by bass
  focus), grey whatever is ignored or filtered out;
- **light sent** — the brightness streamed to the lamps, large and zoomed to
  the range actually seen (at least 10 points, padded, labelled every 5 %),
  so you can read off between which levels it jumps; ┄ is the base, ▾ marks
  detected beats above it.

It is fed by `audiosync.Scope`, which the modulator updates every frame.

### Base and swing

The brightness swings around a **base** (TUI "Base", `--base`, default
55 %): quiet moments dip below it, hits rise above it. The **intensity** sets
how far, as a share of the room on the nearer side of the base. Turning the
intensity down therefore makes the lamps *calmer, not brighter*: the peaks
come down as the dips come up. (Earlier versions kept the peak at full and
only raised the dips, so less depth meant a brighter room.) The separate
"Music depth" / `--floor` is gone; intensity covers it.

Audio comes from PipeWire: a stream with `stream.capture.sink=true` records
the **monitor of the default output** — whatever is audible, after the mixer,
with no portal dialog. `--device` names another output node.

### Photosensitivity

`--intensity` (TUI: "Intensity" under music sync, 5 % per arrow step) is a percentage,
default **30 %**. Up to 30 % it is safe for people with photosensitive
epilepsy: WCAG 2.3.1 allows at most three flashes (pairs of opposing ≥ 10 %
luminance changes) per second, and the music cannot exceed that for *any*
input, because the level may change by at most 0.6 per second — a 10 % step
takes ≥ 1/6 s, a flash ≥ 1/3 s. The limiter runs last, so no other knob gets
around it. Above 30 % the lamps **can** flash faster; the TUI shows
"flashes" next to the value and the CLI prints a warning.

Between the anchors 0 / 30 / 60 / 100 % the limits are interpolated (slew
geometrically); `gentle` / `medium` / `strong` are still accepted as 30 / 60 /
100.

| intensity | swing at base 55 % | beat flash | max change | worst case measured* |
|---|---|---|---|---|
| 0 % | 50–60 % | none | 0.3 / s | 0 flashes/s |
| **30 %** (default, last safe) | 42–68 % | none | 0.6 / s | 1.5 flashes/s |
| 45 % | 35–75 % | 0.07 | 0.9 / s | 3 flashes/s (not guaranteed) |
| 60 % | 28–82 % | 0.15 | 1.5 / s | 5 flashes/s |
| 80 % | 19–91 % | 0.57 | 6.1 / s | 8 flashes/s |
| 100 % | 10–100 % | as set | unlimited | 9 flashes/s |

\* random full-scale hits every frame, the worst one-second window
(`tests/test_audiosync.py::PhotosensitivityTest`, which checks every value
from 0 to 30 %). Screen sync itself is not limited: a flashing video still
flashes the lamps.

| Setting | Meaning |
|---|---|
| `--intensity 30` (default) | percent; ≤ 30 is flash-safe, see above |
| `--bass-focus 50` | percent: how much the kick outweighs everything else; cancels centre-panned vocals by the same amount (TUI: one "Bass focus" row) |
| `--vocal-filter` | percent: optional, sets the vocal half of bass focus separately |
| `--mode pulse` (default) | every lamp on the kick drum, mids filling in |
| `--mode spectrum` | each lamp its own pitch range, bass on the left lamp |
| `--base 55` | percent: the brightness the music swings around |
| `--sensitivity 1.0` | higher reaches full brightness on smaller hits |
| `--release 0.15` | seconds for a lamp to fade back after a hit |
| `--beat-flash 0.3` | extra level on a detected beat |
| `--warmth` | audiosync only: mirek of the white |

`audiosync` keys while running: `n` mode, `i/I` intensity ∓5 %, `x/X` bass focus, `+/-` base, `{ }` warmth,
`[ ]` sensitivity, `r/R` release, `b/B` beat flash, `w` save.
Saved values (`w`, `--save`, TUI "Save settings") are shared by `audiosync`,
`screensync --music` and the TUI.

### Analysis

Per frame: the newest 1024 samples (46 ms at 22 kHz), Hann window, one real
FFT (numpy, or a small pure-Python radix-2 FFT), summed into bands — log-spaced
per lamp for spectrum mode, plus fixed bass/mid/treble.

**Auto gain** is relative to each band's own mean and mean deviation over the
last ~2 s. A fixed dB window does not work: measured on real music, a band
spends 90 % of its time within 5–10 dB, and a 30 dB window kept every lamp at
0.9–1.0. With the adaptive mapping the same music measured p10 0.15 / p50 0.38
/ p90 0.75. A band more than 45 dB below the loudest one counts as absent, so
a band fed only leakage does not mirror its neighbour.

**Vocals out.** Audio is captured in stereo and split into mid (L+R)/2 and
side (L−R)/2. Side cancels everything panned dead centre — on nearly every
record the lead vocal, but also kick and bass. So below 150 Hz the analysis
always uses mid; above it, the vocal filter blends towards side, linearly in
dB (a linear power blend would stay almost all mid, because side is typically
~8 dB weaker). Measured on one track: in 500–3000 Hz side sat 8 dB below mid,
in the bass 13.5 dB below — the bass really is centred. With the filter at
100 % the mid-band trace correlated −0.07 with the unfiltered one, i.e. what
drove the mids before was almost entirely centre content. Mono records have
no side signal; the mids then go quiet and only the bass drives the lamps.
Silence is judged on mid² + side², so a hard-panned instrument is not silence.

**Bass focus.** The bass band is 40–150 Hz (kick and bass line; 250 Hz let
male vocals in). Pulse mode uses max(bass, (1 − focus) · mids); measured,
the pulse followed the bass with correlation 0.70 at 0 %, 0.98 at 50 %, 1.00
at 100 %. Spectrum mode tones the upper lamps' swing down by up to 70 %.

**One knob.** Vocals out and bass focus overlap: in pulse mode at full focus
the mids are ignored, so the vocal filter has nothing left to act on, and
both push towards the bass. The TUI row and `x/X` therefore move both
together (`audiosync.set_focus`); `--vocal-filter` remains for setting the
vocal half apart.

**Envelope**: instant attack, exponential release. **Beats**: bass power above
1.6× its one-second average, at most one per 0.25 s. While silent (< −60
dBFS) the gain statistics are frozen, so the next song starts at the last
song's gain.

Analysis cost: about 0.3 ms per frame with numpy, both FFTs included.

## CLI

```sh
huesync light list
huesync light on  "Wohnzimmer"      # name substring, matches groups and lights
huesync light bri "Schreibtisch" 40
huesync light ct  "Schreibtisch" 350   # mirek, 153 (cool) .. 500 (warm)
huesync scene                        # list scenes
huesync scene "Entspannen"           # recall
huesync area list
huesync area show Monitor --zones 8x4
huesync area create Monitor --lights "color lamp 1,color lamp 2"
huesync area place Monitor --light "play 1" --x -0.7 --y 0.6
huesync area delete Monitor
```

## Layout

| File | Role |
|---|---|
| `huesync/discovery.py` | mDNS / N-UPnP / subnet probe |
| `huesync/bridge.py` | CLIP v2 client, pairing, lights / groups / scenes |
| `huesync/entertainment.py` | areas, HueStream v2 frames, stream lifecycle |
| `huesync/dtls.py` | DTLS 1.2 PSK client over ctypes/OpenSSL |
| `huesync/capture.py` | portal ScreenCast + PipeWire + GStreamer capture |
| `huesync/zones.py` | zone grid, screen→room projection, weighting |
| `huesync/palette.py` | stream colour → terminal colour |
| `huesync/metrics.py` | process CPU share for the header |
| `huesync/keys.py` | single-key reader for the CLI |
| `huesync/screensync.py` | frame → zones → colour shaping → stream |
| `huesync/audio.py` | PipeWire output-monitor capture into a ring buffer |
| `huesync/audiosync.py` | FFT, auto gain, beats → per-lamp brightness |
| `huesync/tui.py` | curses UI |
| `huesync/cli.py` | argparse front end |
| `huesync/http.py` | tiny HTTPS helper, self-signed certs |
| `huesync/config.py` | credential store |
