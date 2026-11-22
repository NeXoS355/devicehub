"""Command line entry point: discover, pair, light, scene, area, screensync,
audiosync, tui."""

from __future__ import annotations

import argparse
import signal
import sys
import threading

from . import bridge as bridge_mod
from . import config
from . import discovery
from .bridge import Bridge


def ss_max() -> int:
    from . import screensync
    return screensync.MAX_FPS


def _safe(fn, *args) -> bool:
    """Run a bridge write, reporting success instead of raising."""
    try:
        fn(*args)
        return True
    except Exception:
        return False


def _bridge() -> Bridge:
    br = config.load().get("bridge") or {}
    if not (br.get("ip") and br.get("key")):
        sys.exit("no bridge paired -- run: huesync pair")
    return Bridge(br["ip"], br["key"])


def cmd_discover(args) -> int:
    devs = discovery.discover(scan=not args.no_scan, timeout=args.timeout)
    if not devs:
        print("nothing found (try --timeout 6, or check you are on the same subnet)")
        return 1
    for dev in devs:
        print(dev)
    return 0


def cmd_pair(args) -> int:
    devs = discovery.discover(scan=not args.no_scan, timeout=args.timeout)
    if args.bridge_ip:
        devs = [d for d in devs if d.kind != "bridge"]
        devs.append(discovery.Device("bridge", args.bridge_ip, source="manual"))
    rc = 0
    for dev in devs:
        if dev.kind == "bridge":
            print(f"Bridge {dev.ip}: press the round link button now…")
            try:
                key, clientkey = bridge_mod.pair(dev.ip, wait=args.wait)
            except (bridge_mod.NotPressed, RuntimeError) as exc:
                print(f"  {exc}")
                rc = 1
                continue
            config.set_device(
                "bridge", ip=dev.ip, key=key, clientkey=clientkey, name=dev.name
            )
            print(f"  paired, key stored in {config.PATH}"
                  f"{'' if clientkey else '  (no clientkey -- screen sync unavailable)'}")
    return rc


def cmd_light(args) -> int:
    br = _bridge()
    items = br.groups() + br.lights()
    if args.light_action == "list":
        for light in items:
            kind = "group" if light.is_group else "light"
            state = f"{light.brightness:3.0f}%" if light.on else " off"
            ct = f" {light.mirek}mk" if light.mirek else ""
            print(f"{kind:5s} {state}{ct:8s} {light.name}  ({light.id})")
        return 0

    matches = [l for l in items if args.name.lower() in l.name.lower()]
    if not matches:
        sys.exit(f"no light or group matching {args.name!r}")
    for light in matches:
        if args.light_action == "on":
            br.set_on(light, True)
        elif args.light_action == "off":
            br.set_on(light, False)
        elif args.light_action == "toggle":
            br.set_on(light, not light.on)
        elif args.light_action == "bri":
            br.set_brightness(light, args.value)
        elif args.light_action == "ct":
            br.set_mirek(light, int(args.value))
        print(f"{light.name}: {args.light_action} ok")
    return 0


def cmd_scene(args) -> int:
    br = _bridge()
    scenes = br.scenes()
    if not args.name:
        for sid, name, _ in scenes:
            print(f"{name}  ({sid})")
        return 0
    match = next((s for s in scenes if args.name.lower() in s[1].lower()), None)
    if not match:
        sys.exit(f"no scene matching {args.name!r}")
    br.recall_scene(match[0])
    print(f"scene {match[1]} recalled")
    return 0


def cmd_area(args) -> int:
    from . import entertainment as ent
    br = _bridge()
    if args.area_action == "list":
        for area in ent.areas(br):
            print(area)
        return 0
    if args.area_action == "show":
        from . import screensync as ss
        area = ent.find_area(br, args.name)
        cols, rows = ss.parse_zones(args.zones)
        mapping = ss.Mapping(cols=cols, rows=rows, blend=args.blend,
                             mode=args.mapping, flip_y=args.flip_y,
                             spread=args.spread)
        print(area)
        print(ss.describe(br, area, mapping))
        return 0
    if args.area_action == "place":
        if not args.light:
            sys.exit("pass --light with a name substring")
        area = ent.find_area(br, args.name)
        match = next(
            (l for l in br.lights() if args.light.lower() in l.name.lower()), None
        )
        if not match:
            sys.exit(f"no light matching {args.light!r}")
        for value, label in ((args.x, "--x"), (args.y, "--y")):
            if not -1.0 <= value <= 1.0:
                sys.exit(f"{label} must be between -1 and 1")
        ent.set_positions(br, area.id, {match.id: (args.x, args.y, args.z)})
        print(f"{match.name} -> x={args.x:+.2f} y={args.y:+.2f} z={args.z:+.2f}")
        return 0
    if args.area_action == "delete":
        area = ent.find_area(br, args.name)
        ent.delete_area(br, area.id)
        print(f"deleted {area.name}")
        return 0
    # create
    wanted = [w.strip().lower() for w in args.lights.split(",") if w.strip()]
    if not wanted:
        sys.exit("pass --lights with comma-separated name substrings")
    lights = br.lights()
    chosen = []
    for want in wanted:
        match = next((l for l in lights if want in l.name.lower()), None)
        if not match:
            sys.exit(f"no light matching {want!r}")
        chosen.append(match.id)
    aid = ent.create_area(br, args.name, chosen)
    print(f"created {args.name} ({aid}) with {len(chosen)} channels")
    return 0


def _leave_lights(br, area, args) -> None:
    """Apply --on-exit once a stream has been released.

    After the stream is released, not before: while it is active the next
    frame overwrites any CLIP v2 write. A stream can end on any colour at any
    level, so leaving the room on a neutral warm white beats leaving it on a
    near-black blue.
    """
    from . import entertainment as ent
    if args.on_exit == "keep":
        return
    light_ids = ent.area_light_ids(br, area.id)
    if args.on_exit == "off":
        failed = [l for l in light_ids
                  if not _safe(br._put, f"light/{l}", {"on": {"on": False}})]
        print(f"lights off ({len(light_ids) - len(failed)}/{len(light_ids)})")
    else:
        failed = br.rest_state(light_ids, mirek=args.exit_mirek,
                               percent=args.exit_brightness)
        print(f"lights back to warm white {args.exit_mirek} mirek at "
              f"{args.exit_brightness:.0f}% "
              f"({len(light_ids) - len(failed)}/{len(light_ids)})")
    if failed:
        print(f"  could not set: {len(failed)}")


def cmd_screensync(args) -> int:
    from . import entertainment as ent
    from . import keys as ss_keys
    from . import screensync as ss
    from .capture import ScreenCapture

    cfg = config.load()
    br = _bridge()
    clientkey = (cfg.get("bridge") or {}).get("clientkey")
    if not clientkey:
        sys.exit("no clientkey stored -- re-run: huesync pair")

    fps, note = ss.clamp_fps(args.fps)
    if note:
        print(f"note: {note}")

    area = ent.find_area(br, args.area)
    tuning = ss.Tuning(
        gamma=args.gamma, saturation=args.saturation,
        brightness=args.brightness, smoothing=args.smoothing,
    )
    try:
        cols, rows = ss.parse_zones(args.zones)
    except ValueError as exc:
        sys.exit(str(exc))
    mapping = ss.Mapping(cols=cols, rows=rows,
                         blend=args.blend, mode=args.mapping,
                         flip_y=args.flip_y, spread=args.spread)

    # One token per capture mode: a token taken for a single screen restores a
    # single screen, so reusing it for --all-screens would silently capture the
    # wrong set.
    token_key = "restore_token_all" if args.all_screens else "restore_token"

    def remember(token: str) -> None:
        config.set_device("capture", **{token_key: token})

    # Keep at least ~12 captured pixels per zone edge, so a zone mean is not
    # decided by a handful of pixels. Explicit flags win.
    grid_w = args.grid_width or max(64, cols * 12)
    grid_h = args.grid_height or max(36, rows * 12)

    cap = ScreenCapture(
        fps=fps,
        restore_token=None if args.pick else (cfg.get("capture") or {}).get(token_key),
        on_restore_token=remember,
        grid=(grid_w, grid_h),
        multiple=args.all_screens,
    )
    if args.save:
        config.set_device(
            "screensync", area=area.name, zones=args.zones, blend=args.blend,
            mapping=args.mapping, flip_y=args.flip_y, spread=args.spread, fps=fps,
            gamma=args.gamma, saturation=args.saturation,
            brightness=args.brightness, smoothing=args.smoothing,
        )
        print(f"settings saved to {config.PATH}")

    print(f"area {area.name}: {len(area.channels)} channels, "
          f"{cols}x{rows} zones, capture {grid_w}x{grid_h}, {fps} fps "
          f"-- ctrl-c to stop")
    print(ss.describe(br, area, mapping))

    def show() -> None:
        print(f"  brightness {tuning.brightness:.2f}  gamma {tuning.gamma:.2f}  "
              f"saturation {tuning.saturation:.2f}  smoothing {tuning.smoothing:.2f}",
              flush=True)

    with cap:
        print("capturing: " + ", ".join(
            f"{m['w']}x{m['h']}+{m['x']}+{m['y']}" for m in cap.layout
        ))
        # Stop on a flag rather than letting the signal raise: an exception
        # arriving mid-teardown can skip releasing the area, which locks the
        # bridge's single entertainment slot until its own timeout expires.
        stop = threading.Event()
        previous = {
            sig: signal.signal(sig, lambda *_a: stop.set())
            for sig in (signal.SIGINT, signal.SIGTERM)
        }
        reporter = None
        if args.verbose:
            state = {"n": 0}

            def reporter(colors):
                state["n"] += 1
                if state["n"] % max(1, args.fps) == 0:
                    pretty = "  ".join(
                        f"ch{i}={r:5d},{g:5d},{b:5d}"
                        for i, (r, g, b) in enumerate(colors)
                    )
                    print(f"{state['n']:6d} frames  {pretty}", flush=True)

        # Tuning is re-read every frame, so these keys take effect at once.
        # While the stream runs the lights ignore ordinary CLIP v2 commands
        # (the next frame overwrites them), so this is the only live control.
        def on_key(ch: str) -> None:
            if ch in "+=":
                tuning.brightness = min(8.0, round(tuning.brightness + 0.1, 2))
            elif ch == "-":
                tuning.brightness = max(0.1, round(tuning.brightness - 0.1, 2))
            elif ch == "]":
                tuning.gamma = min(4.0, round(tuning.gamma + 0.1, 2))
            elif ch == "[":
                tuning.gamma = max(0.4, round(tuning.gamma - 0.1, 2))
            elif ch == "S":
                tuning.saturation = min(4.0, round(tuning.saturation + 0.05, 2))
            elif ch == "s":
                tuning.saturation = max(1.0, round(tuning.saturation - 0.05, 2))
            elif ch == "M":
                tuning.smoothing = min(0.95, round(tuning.smoothing + 0.05, 2))
            elif ch == "m":
                tuning.smoothing = max(0.0, round(tuning.smoothing - 0.05, 2))
            elif ch in ("q", "\x1b"):
                stop.set()
                return
            elif ch == "w":
                config.set_device(
                    "screensync", gamma=tuning.gamma, saturation=tuning.saturation,
                    brightness=tuning.brightness, smoothing=tuning.smoothing,
                )
                print(f"  saved to {config.PATH}", flush=True)
                return
            else:
                return
            show()

        keys = ss_keys.KeyReader(on_key)
        if keys.start():
            print("keys: +/- brightness  [ ] gamma  s/S saturation  "
                  "m/M smoothing  w save  q quit")
            show()
        try:
            if args.music:
                from .audio import AudioCapture
                from . import audiosync as aus
                music = _music_tuning(args, cfg.get("audiosync") or {})
                with AudioCapture(target=args.device) as audio:
                    print(f"music: {music.mode}, brightness from {audio.describe()}")
                    ss.run(br, clientkey, area, cap, tuning=tuning,
                           mapping=mapping, fps=fps, stop=stop.is_set,
                           on_tick=reporter,
                           modulate=aus.MusicModulator(
                               audio, ent.channel_positions(br, area.id), music))
            else:
                ss.run(br, clientkey, area, cap, tuning=tuning,
                       mapping=mapping, fps=fps, stop=stop.is_set,
                       on_tick=reporter)
        finally:
            keys.close()
            for sig, handler in previous.items():
                signal.signal(sig, handler)

    _leave_lights(br, area, args)
    print("stopped")
    return 0


AUDIO_KNOBS = ("mode", "intensity", "vocal_filter", "bass_focus", "base",
               "sensitivity", "release", "beat_flash", "warmth")


def _music_tuning(args, saved: dict):
    """Flags win, then what `w` / --save stored, then the built-in defaults."""
    from . import audiosync as aus
    tuning = aus.AudioTuning()
    for name in AUDIO_KNOBS:
        value = getattr(args, name, None)
        from_flag = value is not None
        if value is None and name in saved:
            value = saved[name]
        if value is None:
            continue
        if name == "intensity":
            try:
                value = aus.parse_intensity(value)
            except ValueError:
                sys.exit(f"--intensity: expected 0-100, got {value!r}")
        elif name in ("vocal_filter", "bass_focus", "base") and from_flag:
            # flags are percent, the config stores 0..1
            value = max(0.0, min(100.0, float(value))) / 100.0
        setattr(tuning, name, type(getattr(tuning, name))(value))
    # --bass-focus is the one knob (like the TUI row); --vocal-filter, given
    # as well, overrides its vocal half.
    if getattr(args, "bass_focus", None) is not None and \
            getattr(args, "vocal_filter", None) is None:
        tuning.vocal_filter = tuning.bass_focus
    if tuning.mode not in aus.MODES:
        tuning.mode = aus.MODES[0]
    if not aus.flash_safe(tuning.intensity):
        print(f"note: intensity {tuning.intensity:.0f}% can flash faster than "
              f"three times a second -- stay at {aus.SAFE_INTENSITY:.0f}% or "
              f"below around anyone photosensitive")
    return tuning


def cmd_audiosync(args) -> int:
    from . import audiosync as aus
    from . import entertainment as ent
    from . import keys as ss_keys
    from . import screensync as ss
    from .audio import AudioCapture

    cfg = config.load()
    br = _bridge()
    clientkey = (cfg.get("bridge") or {}).get("clientkey")
    if not clientkey:
        sys.exit("no clientkey stored -- re-run: huesync pair")

    saved = cfg.get("audiosync") or {}
    tuning = _music_tuning(args, saved)

    area_name = args.area or saved.get("area") or "Monitor"
    area = ent.find_area(br, area_name)
    # The bridge has one entertainment slot. Trying anyway costs five failed
    # handshakes, and the release sent afterwards can end the other stream.
    busy = [a for a in ent.areas(br) if a.status == "active"]
    if busy:
        sys.exit(f"area {busy[0].name} is already streaming (screen sync, the "
                 f"TUI or a Sync Box) -- stop that first")
    fps, note = ss.clamp_fps(args.fps)
    if note:
        print(f"note: {note}")

    def save_now() -> None:
        config.set_device("audiosync", area=area.name,
                          **{n: getattr(tuning, n) for n in AUDIO_KNOBS})

    if args.save:
        save_now()
        print(f"settings saved to {config.PATH}")

    cap = AudioCapture(target=args.device)
    print(f"area {area.name}: {len(area.channels)} channels, {fps} fps, "
          f"warm white {tuning.warmth} mirek, brightness from "
          f"{cap.describe()} -- ctrl-c to stop")

    def show() -> None:
        print(f"  mode {tuning.mode}  intensity {tuning.intensity:.0f}%  "
              f"vocals out {tuning.vocal_filter:.0%}  bass focus {tuning.bass_focus:.0%}  "
              f"base {tuning.base:.0%}  "
              f"warmth {tuning.warmth}  "
              f"sensitivity {tuning.sensitivity:.2f}  release {tuning.release:.2f} s  "
              f"flash {tuning.beat_flash:.2f}",
              flush=True)

    def on_key(ch: str) -> None:
        if ch in "+=":
            tuning.base = min(0.9, round(tuning.base + 0.05, 2))
        elif ch == "-":
            tuning.base = max(0.1, round(tuning.base - 0.05, 2))
        elif ch == "[":
            tuning.sensitivity = max(0.3, round(tuning.sensitivity - 0.1, 2))
        elif ch == "]":
            tuning.sensitivity = min(3.0, round(tuning.sensitivity + 0.1, 2))
        elif ch == "r":
            tuning.release = max(0.03, round(tuning.release - 0.03, 2))
        elif ch == "R":
            tuning.release = min(1.5, round(tuning.release + 0.03, 2))
        elif ch == "b":
            tuning.beat_flash = max(0.0, round(tuning.beat_flash - 0.1, 2))
        elif ch == "B":
            tuning.beat_flash = min(1.0, round(tuning.beat_flash + 0.1, 2))
        elif ch == "i":
            tuning.intensity = max(0.0, tuning.intensity - 5.0)
        elif ch == "I":
            tuning.intensity = min(100.0, tuning.intensity + 5.0)
        elif ch == "x":
            aus.set_focus(tuning, tuning.bass_focus - 0.1)
        elif ch == "X":
            aus.set_focus(tuning, tuning.bass_focus + 0.1)
        elif ch == "{":
            tuning.warmth = max(153, tuning.warmth - 20)
        elif ch == "}":
            tuning.warmth = min(500, tuning.warmth + 20)
        elif ch in ("n", "\t"):
            i = aus.MODES.index(tuning.mode) if tuning.mode in aus.MODES else 0
            tuning.mode = aus.MODES[(i + 1) % len(aus.MODES)]
        elif ch in ("q", "\x1b"):
            stop.set()
            return
        elif ch == "w":
            save_now()
            print(f"  saved to {config.PATH}", flush=True)
            return
        else:
            return
        show()

    reporter = None
    if args.verbose:
        state = {"n": 0}

        def reporter(reading, colors):
            state["n"] += 1
            if reading.beat or state["n"] % fps == 0:
                bands = " ".join(f"{v:4.2f}" for v in reading.bands)
                mark = "BEAT" if reading.beat else "    "
                print(f"{reading.rms_db:6.1f} dBFS  {mark}  bass {reading.bass:4.2f} "
                      f"mid {reading.mid:4.2f} treble {reading.treble:4.2f}  "
                      f"bands {bands}", flush=True)

    with cap:
        stop = threading.Event()
        previous = {
            sig: signal.signal(sig, lambda *_a: stop.set())
            for sig in (signal.SIGINT, signal.SIGTERM)
        }
        keys = ss_keys.KeyReader(on_key)
        if keys.start():
            print("keys: n mode  i/I intensity  x/X bass focus  +/- base  { } warmth  [ ] sensitivity  "
                  "r/R release  b/B beat flash  w save  q quit")
        show()
        try:
            aus.run(br, clientkey, area, cap, tuning=tuning, fps=fps,
                    stop=stop.is_set, on_tick=reporter)
        finally:
            keys.close()
            for sig, handler in previous.items():
                signal.signal(sig, handler)

    _leave_lights(br, area, args)
    print("stopped")
    return 0


def cmd_tui(_args) -> int:
    from .tui import main
    return main()


def _add_exit_args(sp) -> None:
    sp.add_argument("--on-exit", choices=["warm", "off", "keep"], default="warm",
                    help="what the lights do when the stream ends "
                         "(default: neutral warm white)")
    sp.add_argument("--exit-mirek", type=int, default=370,
                    help="colour temperature for --on-exit warm "
                         "(153 cool .. 500 warm; 370 is about 2700 K)")
    sp.add_argument("--exit-brightness", type=float, default=50.0,
                    help="brightness percent for --on-exit warm")


def _add_music_args(sp) -> None:
    sp.add_argument("--intensity", default=None, metavar="PERCENT",
                    help="0-100 (default 30). Up to 30 the lamps never flash "
                         "more than three times a second, safe for "
                         "photosensitive viewers; above that they can. "
                         "gentle/medium/strong = 30/60/100")
    sp.add_argument("--vocal-filter", type=float, default=None,
                    dest="vocal_filter", metavar="PERCENT",
                    help="0-100: fine-tune only the vocal half of "
                         "--bass-focus (cancels what is panned dead centre "
                         "above 150 Hz)")
    sp.add_argument("--bass-focus", type=float, default=None,
                    dest="bass_focus", metavar="PERCENT",
                    help="0-100 (default 50): how much the kick outweighs "
                         "everything else; also cancels centre-panned vocals "
                         "by the same amount")
    sp.add_argument("--base", type=float, default=None, metavar="PERCENT",
                    help="10-90 (default 55): the brightness the music swings "
                         "around; the intensity sets how far")
    sp.add_argument("--sensitivity", type=float, default=None,
                    help="higher = lamps reach full on smaller hits (default 1.0)")
    sp.add_argument("--release", type=float, default=None,
                    help="seconds for a lamp to fade back after a hit (default 0.15)")
    sp.add_argument("--beat-flash", type=float, default=None, dest="beat_flash",
                    help="extra brightness on a detected beat, 0 = off")
    sp.add_argument("--device", default=None,
                    help="PipeWire output to listen to (node name; default: "
                         "the default output)")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="huesync",
        description="Control Hue lights and sync them to the screen, from the terminal.",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    for name, help_text in (("discover", "find bridges"),
                            ("pair", "register with the bridge")):
        sp = sub.add_parser(name, help=help_text)
        sp.add_argument("--timeout", type=float, default=3.0, help="mDNS listen seconds")
        sp.add_argument("--no-scan", action="store_true", help="skip the subnet probe")
        if name == "pair":
            sp.add_argument("--bridge-ip", help="skip discovery for the bridge")
            sp.add_argument("--wait", type=float, default=30.0,
                            help="seconds to wait for the button press")
        sp.set_defaults(func=cmd_discover if name == "discover" else cmd_pair)

    lp = sub.add_parser("light", help="control a light or group by name")
    lp.add_argument("light_action", choices=["list", "on", "off", "toggle", "bri", "ct"])
    lp.add_argument("name", nargs="?", default="", help="substring of the light/group name")
    lp.add_argument("value", nargs="?", type=float, default=50.0,
                    help="percent for bri, mirek (153-500) for ct")
    lp.set_defaults(func=cmd_light)

    scp = sub.add_parser("scene", help="list or recall scenes")
    scp.add_argument("name", nargs="?", default="")
    scp.set_defaults(func=cmd_scene)

    ap = sub.add_parser("area", help="manage entertainment areas")
    ap.add_argument("area_action", choices=["list", "show", "create", "place", "delete"])
    ap.add_argument("name", nargs="?", default="", help="area name")
    ap.add_argument("--lights", default="",
                    help="create: comma-separated light name substrings, left to right")
    ap.add_argument("--light", default="", help="place: light name substring")
    ap.add_argument("--x", type=float, default=0.0,
                    help="place: -1 left .. +1 right")
    ap.add_argument("--y", type=float, default=0.0,
                    help="place: -1 back .. +1 front")
    ap.add_argument("--z", type=float, default=0.0,
                    help="place: -1 floor .. +1 ceiling (unused by screen sync)")
    ap.add_argument("--zones", default="8x1", help="show: COLSxROWS")
    ap.add_argument("--blend", type=float, default=1.0,
                    help="show: window width in zone widths")
    ap.add_argument("--mapping", choices=["weighted", "nearest"], default="weighted")
    ap.add_argument("--spread", type=float, default=1.0,
                    help="scale the sampled points apart (>1) or together (<1)")
    ap.add_argument("--flip-y", action="store_true", dest="flip_y",
                    help="top of screen drives the front of the room")
    ap.set_defaults(func=cmd_area)

    ssp = sub.add_parser("screensync", help="sync an area to the screen contents")
    ssp.add_argument("--area", default="Monitor", help="entertainment area name")
    ssp.add_argument("--fps", type=int, default=25,
                     help=f"frames per second, {ss_max()} at most "
                          "(the bridge coalesces anything faster)")
    ssp.add_argument("--gamma", type=float, default=1.0,
                     help="1.0 passes sRGB through; above 1.0 darkens mid-tones "
                          "and deepens contrast")
    ssp.add_argument("--saturation", type=float, default=1.35)
    ssp.add_argument("--brightness", type=float, default=1.0,
                     help="exposure applied before gamma; output scales by "
                          "roughly brightness**gamma")
    ssp.add_argument("--smoothing", type=float, default=0.6,
                     help="0 = instant, 0.9 = very slow")
    ssp.add_argument("--zones", default="8x1",
                     help="zone grid as COLSxROWS (per captured canvas)")
    ssp.add_argument("--blend", type=float, default=1.0,
                     help="window width in zone widths (1.0 = one zone)")
    ssp.add_argument("--mapping", choices=["weighted", "nearest"], default="weighted")
    ssp.add_argument("--spread", type=float, default=1.0,
                    help="scale the sampled points apart (>1) or together (<1)")
    ssp.add_argument("--flip-y", action="store_true", dest="flip_y",
                     help="top of screen drives the front of the room")
    ssp.add_argument("--pick", action="store_true",
                     help="ignore the stored portal selection and ask again")
    ssp.add_argument("--save", action="store_true",
                     help="store these settings as the defaults the TUI uses")
    ssp.add_argument("--all-screens", action="store_true", dest="all_screens",
                     help="capture several monitors and composite them")
    ssp.add_argument("--music", action="store_true",
                     help="let the music playing scale the brightness; colours "
                          "stay the screen's (settings shared with audiosync)")
    ssp.add_argument("--music-mode", choices=["pulse", "spectrum"], default=None,
                     dest="mode")
    _add_music_args(ssp)
    _add_exit_args(ssp)
    ssp.add_argument("--verbose", action="store_true",
                     help="print the colours being sent once a second")
    ssp.add_argument("--grid-width", type=int, default=None,
                     help="capture width handed to the zone maths (default: from zones)")
    ssp.add_argument("--grid-height", type=int, default=None)
    ssp.set_defaults(func=cmd_screensync)

    asp = sub.add_parser("audiosync",
                         help="warm white whose brightness follows the music "
                              "(use screensync --music for screen colours)")
    asp.add_argument("--area", default=None,
                     help="entertainment area name (default: saved, else Monitor)")
    asp.add_argument("--mode", choices=["spectrum", "pulse"], default=None,
                     help="pulse: all lamps on the bass; spectrum: one "
                          "frequency band per lamp, bass on the left")
    asp.add_argument("--fps", type=int, default=25)
    asp.add_argument("--warmth", type=int, default=None,
                     help="mirek of the white (153 cool .. 500 warm; 370 = 2700 K)")
    _add_music_args(asp)
    asp.add_argument("--save", action="store_true",
                     help="store these settings as the defaults")
    _add_exit_args(asp)
    asp.add_argument("--verbose", action="store_true",
                     help="print levels once a second and on every beat")
    asp.set_defaults(func=cmd_audiosync)

    sub.add_parser("tui", help="interactive terminal UI").set_defaults(func=cmd_tui)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
