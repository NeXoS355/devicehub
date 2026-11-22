# huesync

Philips Hue control for DeviceHub: lights, rooms, scenes, and screen-to-light and
music-to-light sync over the Entertainment API. The user interface lives in
`devicehub/devices/hue`; this package has none of its own.

Standard library only. Screen sync additionally uses the system's PyGObject and
GStreamer (`python-gobject`, `gst-plugin-pipewire`); `numpy` is optional and only
speeds up the zone averaging and the FFT.

Pairing data and saved sync settings live in `~/.config/huesync/config.json`
(mode 0600).

## Layout

| File | Role |
|---|---|
| `discovery.py` | mDNS / N-UPnP / subnet probe |
| `bridge.py` | CLIP v2 client, pairing, lights / groups / scenes |
| `entertainment.py` | areas, HueStream v2 frames, stream lifecycle |
| `dtls.py` | DTLS 1.2 PSK client over ctypes/OpenSSL |
| `capture.py` | portal ScreenCast + PipeWire + GStreamer capture |
| `zones.py` | zone grid, screen→room projection, weighting |
| `screensync.py` | frame → zones → colour shaping → stream |
| `audio.py` | PipeWire output-monitor capture into a ring buffer |
| `audiosync.py` | FFT, auto gain, beats → per-lamp brightness |
| `http.py` | tiny HTTPS helper, self-signed certs |
| `config.py` | credential and settings store |

Tests: `python3 -m unittest discover -s tests` from the repository root.

## Discovery and pairing

Discovery merges three strategies: mDNS (`_hue._tcp.local.`, own minimal DNS-SD,
no `zeroconf`), N-UPnP (`https://discovery.meethue.com`, needs internet), and —
only if both found nothing — a parallel probe of every host on the local subnets,
since a bridge answers `GET /api/config` unauthenticated.

`POST https://<ip>/api` returns error type 101 until the round link button is
pressed, then hands back an application key (sent as `hue-application-key`) and a
client key — the DTLS pre-shared key for the Entertainment API, issued **only** at
pairing time and never readable later. Without it screen sync is impossible and
the bridge has to be paired again. The link button gives no visible feedback; a
press silently opens a window of about 30 s.

The bridge uses a self-signed certificate bound to its bridge id, so TLS
verification is disabled (`http.py`) — fine on a LAN link, not over WAN.

## Screen sync

Mirrors the screen onto an entertainment area. Nothing enters the video path, so
the monitors keep DisplayPort at full refresh rate.

**Projection.** The screen is laid flat onto the room's floor plan: screen x
(left→right) maps to room x (−1 left … +1 right), screen y (top→bottom) to room y
(−1 back … +1 front). Room z is ignored — two lamps at different heights but the
same floor position would otherwise fight over one zone. `flip_y` reverses depth.

**Zones vs. channels.** The zone grid is the *sampling* grid, not the number of
outputs: the bridge drives one channel per light (one per segment on a gradient
device). More zones sharpen which pixels each lamp averages.

**Blend** is the width of each lamp's reading window **in zone widths**, per axis
(1.0 = mostly its own zone). It is relative on purpose: an absolute distance meant
something different for every grid, and at two zones wide a lamp over a black half
of the screen still drew 11 % of its colour from a red half elsewhere.

**Spread** scales the sampled points outwards (> 1) or inwards (< 1) before they
meet the grid, so two lamps standing close together can still read clearly
different parts of the picture. Values are clamped to the grid.

**Only split an axis the lights spread along.** Two lamps behind a monitor share
one depth; with several rows they both sit near the back row and the bottom of
the picture all but disappears. `zones.mapping_warnings` reports such grids.

**Brightness and gamma.** Brightness is an exposure applied *before* gamma, so the
output scales by roughly `brightness ** gamma`. Gamma defaults to **1.0** (the sRGB
zone mean passed straight through): measured on one desktop frame, gamma 2.2 put
the lamps at 0.5–0.8 % of full scale — visually off — against 9–11 % at 1.0.

**Live changes.** `Tuning` and `Mapping` are re-read every frame and the weights
are rebuilt only when the mapping changed, so every knob except area, frame rate
and captured screen works while the stream runs. The frame rate stops at 25: the
bridge coalesces anything faster, which would only cost CPU and Zigbee airtime.

**When sync ends** the lamps are set to warm white (mirek 370, about 2700 K) at a
chosen brightness, switched off, or left on their last colour. A stream can end on
any colour including nearly black, which looks broken rather than off. This only
works after the stream is released — while one is active the next frame wins.

### Pipeline

1. **Capture** — `xdg-desktop-portal` ScreenCast hands out a PipeWire node;
   GStreamer downscales to a small RGB grid (about 12 px per zone edge) before
   anything reaches Python. KDE asks which screen to share on the first run; the
   portal's restore token is saved, so later runs start silently.
2. **Zones** — `zone_colors` averages each zone with integer edges, so every pixel
   belongs to exactly one zone (numpy `add.reduceat`, or an equivalent pure-Python path).
3. **Weights** — each channel gets a normalised Gaussian window over the grid,
   centred on the light's (spread-scaled) room position. Weighting is steadier
   than hard assignment, which makes a light flip between zones on small changes.
4. **Colour shaping** — saturation around luma (greys stay grey), exposure, gamma,
   then exponential smoothing (0.6 at 25 fps ≈ 78 ms time constant).
5. **Stream** — HueStream v2 frames over DTLS-PSK to `<bridge>:2100`.

Measured on a 5120×1440 desktop: 24.9 fps, zone maths 0.06 ms, one `SSL_write`
0.1 ms; about 0.15 core while streaming one 2560×1440 screen at 25 fps.

### DTLS without a dependency

Python has no DTLS in the standard library, so `dtls.py` binds the needed OpenSSL
symbols through `ctypes`. Two things that are easy to get wrong:

- `BIO_CTRL_DGRAM_SET_CONNECTED` takes an opaque `BIO_ADDR*` (`BIO_ADDR_rawmake`),
  not a bare `struct sockaddr`.
- In a `ctypes` callback a `c_char_p` parameter arrives as an immutable `bytes`,
  which destroys the address the PSK callback must write into. Out pointers have
  to be declared `c_void_p`.

## Music sync

The music on the computer drives the lamps' **brightness only**. With screen sync
running the screen sets the hue and the music the whole brightness, so a dark
scene pulses as hard as a bright one. Without screen sync the lamps use a neutral
warm white. With no music playing, screen sync looks exactly as without music.

Audio comes from PipeWire: a stream with `stream.capture.sink=true` records the
monitor of the default output — whatever is audible — with no portal dialog.

**Base and swing.** Brightness swings around a base (default 55 %): quiet moments
dip below it, hits rise above it. The intensity sets how far, so less intensity
makes the lamps *calmer, not brighter*.

### Photosensitivity

Intensity is a percentage, default **30 %**. Up to 30 % it is safe for people with
photosensitive epilepsy: WCAG 2.3.1 allows at most three flashes (pairs of opposing
≥ 10 % luminance changes) per second, and the music cannot exceed that for *any*
input, because the level may change by at most 0.6 per second. The limiter runs
last, so no other knob gets around it. Above 30 % the lamps **can** flash faster.
Screen sync itself is not limited: a flashing video still flashes the lamps.

| intensity | swing at base 55 % | beat flash | max change | worst case measured* |
|---|---|---|---|---|
| 0 % | 50–60 % | none | 0.3 / s | 0 flashes/s |
| **30 %** (default, last safe) | 42–68 % | none | 0.6 / s | 1.5 flashes/s |
| 45 % | 35–75 % | 0.07 | 0.9 / s | 3 flashes/s (not guaranteed) |
| 60 % | 28–82 % | 0.15 | 1.5 / s | 5 flashes/s |
| 80 % | 19–91 % | 0.57 | 6.1 / s | 8 flashes/s |
| 100 % | 10–100 % | as set | unlimited | 9 flashes/s |

\* random full-scale hits every frame, worst one-second window
(`tests/test_audiosync.py::PhotosensitivityTest`, which checks every value from 0 to 30 %).

### Analysis

Per frame: the newest 1024 samples (46 ms at 22 kHz), Hann window, one real FFT
(numpy or a small pure-Python radix-2 FFT), summed into bands — log-spaced per lamp
for spectrum mode, plus fixed bass/mid/treble.

- **Auto gain** is relative to each band's own mean and mean deviation over the last
  ~2 s. A fixed dB window does not work: a band spends 90 % of its time within
  5–10 dB, and a 30 dB window kept every lamp at 0.9–1.0.
- **Vocals out.** Audio is split into mid (L+R)/2 and side (L−R)/2; side cancels
  whatever is panned dead centre — on nearly every record the lead vocal. Below
  150 Hz the analysis always uses mid (the bass is centred too); above it the vocal
  filter blends towards side, linearly in dB.
- **Bass focus.** The bass band is 40–150 Hz (250 Hz let male vocals in). Pulse mode
  uses max(bass, (1 − focus) · mids). Bass focus and the vocal filter push the same
  way and are moved together by one control (`audiosync.set_focus`).
- **Envelope**: instant attack, exponential release. **Beats**: bass power above
  1.6× its one-second average, at most one per 0.25 s. While silent the gain
  statistics are frozen, so the next song starts at the last song's gain.

Analysis cost: about 0.3 ms per frame with numpy.
