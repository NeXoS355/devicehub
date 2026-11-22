"""Screen capture on Wayland via xdg-desktop-portal ScreenCast + PipeWire.

There is no way to grab a Wayland screen without going through the portal, so
this walks the ScreenCast handshake (CreateSession / SelectSources / Start /
OpenPipeWireRemote), then feeds the PipeWire nodes into a GStreamer pipeline
that downscales hard before anything reaches Python. A 64x36 frame is plenty to
derive zone colours from and costs almost nothing to average.

Several monitors can be captured at once; they are composited back into their
real desktop layout so the zone grid spans the whole arrangement.

KDE shows a screen picker on the first run. The portal hands back a restore
token so later runs can skip the dialog; it is stored in the config file.
"""

from __future__ import annotations

import secrets
import threading

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstApp", "1.0")
from gi.repository import Gio, GLib, Gst, GstApp  # noqa: E402

PORTAL_BUS = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
SCREENCAST_IFACE = "org.freedesktop.portal.ScreenCast"

SOURCE_MONITOR = 1
CURSOR_HIDDEN = 1
PERSIST_UNTIL_REVOKED = 2

GRID_W, GRID_H = 64, 36  # default capture resolution handed to Python


class PortalError(RuntimeError):
    pass


class ScreenCapture:
    """Latest downscaled frame from one monitor, refreshed in a GLib thread.

    frame() returns (width, height, bytes) in RGB, or None before the first
    frame arrives.
    """

    def __init__(self, fps: int = 25, restore_token: str | None = None,
                 on_restore_token=None, grid: tuple[int, int] = (GRID_W, GRID_H),
                 multiple: bool = False):
        self.fps = fps
        self.grid_w, self.grid_h = grid
        self.multiple = multiple
        self.layout: list[dict] = []   # what the portal handed back, for logging
        self.restore_token = restore_token
        self.on_restore_token = on_restore_token
        self._frame: tuple[int, int, bytes] | None = None
        self._lock = threading.Lock()
        self._loop = GLib.MainLoop()
        self._thread: threading.Thread | None = None
        self._pipeline = None
        self._ready = threading.Event()
        self._error: Exception | None = None
        self._session: str | None = None
        self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self._proxy = Gio.DBusProxy.new_sync(
            self._bus, Gio.DBusProxyFlags.NONE, None,
            PORTAL_BUS, PORTAL_PATH, SCREENCAST_IFACE, None,
        )

    # -- portal handshake --------------------------------------------------- #

    def _token(self) -> str:
        return "huesync_" + secrets.token_hex(8)

    def _request_path(self, token: str) -> str:
        """The object path the portal will use for a request with this token.

        Documented as /org/freedesktop/portal/desktop/request/SENDER/TOKEN with
        the leading colon stripped from the unique bus name and dots turned into
        underscores. Predicting it matters: CreateSession answers faster than a
        subscription made after the call would be set up, so subscribing to the
        returned path would miss the signal and hang forever.
        """
        sender = self._bus.get_unique_name().lstrip(":").replace(".", "_")
        return f"{PORTAL_PATH}/request/{sender}/{token}"

    def _call_request(self, method: str, token: str, args: GLib.Variant,
                      timeout: float = 300.0) -> dict:
        """Invoke a portal method and block on its Request::Response signal.

        The response is a D-Bus signal, and signals are only dispatched while a
        GLib main loop runs -- so spin one here instead of waiting on a plain
        threading.Event, which would never be woken.
        """
        result: dict = {}
        loop = GLib.MainLoop()

        def on_response(_c, _s, _p, _i, _sig, params):
            code, results = params.unpack()
            result["code"] = code
            result["results"] = results
            loop.quit()

        def on_timeout():
            result["timeout"] = True
            loop.quit()
            return False

        sub = self._bus.signal_subscribe(
            PORTAL_BUS, "org.freedesktop.portal.Request", "Response",
            self._request_path(token), None, Gio.DBusSignalFlags.NONE, on_response,
        )
        timer = GLib.timeout_add_seconds(int(timeout), on_timeout)
        try:
            self._proxy.call_sync(method, args, Gio.DBusCallFlags.NONE, -1, None)
            loop.run()
        finally:
            self._bus.signal_unsubscribe(sub)
            GLib.source_remove(timer) if not result.get("timeout") else None
        if result.get("timeout"):
            raise PortalError(f"{method}: portal did not respond")
        if result["code"] != 0:
            raise PortalError(f"{method}: cancelled or denied (code {result['code']})")
        return result["results"]

    def _open_remote(self) -> int:
        """A fresh PipeWire connection fd.

        One fd per source, never shared: the fd is a socket to the PipeWire
        daemon, so two pipewiresrc elements on the same one (or on a dup of it,
        which is the same socket) would interleave on one protocol stream.
        """
        reply, fd_list = self._proxy.call_with_unix_fd_list_sync(
            "OpenPipeWireRemote",
            GLib.Variant("(oa{sv})", (self._session, {})),
            Gio.DBusCallFlags.NONE, -1, None, None,
        )
        return fd_list.get(reply.unpack()[0])

    def _open_session(self) -> tuple[list[int], list[dict]]:
        token = self._token()
        res = self._call_request(
            "CreateSession", token,
            GLib.Variant("(a{sv})", [{
                "handle_token": GLib.Variant("s", token),
                "session_handle_token": GLib.Variant("s", self._token()),
            }]),
        )
        self._session = res["session_handle"]

        token = self._token()
        opts = {
            "handle_token": GLib.Variant("s", token),
            "types": GLib.Variant("u", SOURCE_MONITOR),
            "multiple": GLib.Variant("b", self.multiple),
            "cursor_mode": GLib.Variant("u", CURSOR_HIDDEN),
            "persist_mode": GLib.Variant("u", PERSIST_UNTIL_REVOKED),
        }
        if self.restore_token:
            opts["restore_token"] = GLib.Variant("s", self.restore_token)
        self._call_request(
            "SelectSources", token,
            GLib.Variant("(oa{sv})", (self._session, opts)),
        )

        token = self._token()
        res = self._call_request(
            "Start", token,
            GLib.Variant("(osa{sv})", (
                self._session, "",
                {"handle_token": GLib.Variant("s", token)},
            )),
        )
        token = res.get("restore_token")
        if token and token != self.restore_token:
            self.restore_token = token
            if self.on_restore_token:
                self.on_restore_token(token)

        streams = res.get("streams") or []
        if not streams:
            raise PortalError("portal returned no stream")

        # KDE reports each stream's desktop geometry, which is what lets several
        # monitors be composited back into their real side-by-side layout.
        self.layout = []
        for node_id, props in streams:
            pos = props.get("position") or (0, 0)
            size = props.get("size") or (0, 0)
            self.layout.append({
                "node": node_id,
                "x": int(pos[0]), "y": int(pos[1]),
                "w": int(size[0]), "h": int(size[1]),
            })

        fds = [self._open_remote() for _ in self.layout]
        return fds, self.layout

    # -- gstreamer ---------------------------------------------------------- #

    def _on_sample(self, sink) -> int:
        sample = sink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.OK
        buf = sample.get_buffer()
        caps = sample.get_caps().get_structure(0)
        w, h = caps.get_value("width"), caps.get_value("height")
        ok, info = buf.map(Gst.MapFlags.READ)
        if ok:
            try:
                # GStreamer pads each row to a 4-byte boundary; strip it here so
                # downstream code can assume a tight w*h*3 buffer.
                stride = (w * 3 + 3) & ~3
                data = bytes(info.data)
                if stride != w * 3:
                    data = b"".join(
                        data[r * stride : r * stride + w * 3] for r in range(h)
                    )
                with self._lock:
                    self._frame = (w, h, data)
            finally:
                buf.unmap(info)
        self._ready.set()
        return Gst.FlowReturn.OK

    def _single_desc(self, fd: int, node: int) -> str:
        return (
            f"pipewiresrc fd={fd} path={node} always-copy=true ! "
            f"videorate ! videoconvert ! videoscale ! "
            f"video/x-raw,format=RGB,width={self.grid_w},height={self.grid_h},"
            f"framerate={self.fps}/1 ! "
            f"appsink name=sink emit-signals=true max-buffers=1 drop=true sync=false"
        )

    def _composite_desc(
        self, fds: list[int], layout: list[dict]
    ) -> tuple[str, list[dict]]:
        """Lay several monitors out on one canvas that mirrors the desktop.

        Each source is scaled by one common factor derived from the desktop
        bounding box, so a 2x2560x1440 setup becomes one wide canvas and the
        zone grid spans both screens exactly as it spans the desktop.
        """
        min_x = min(m["x"] for m in layout)
        min_y = min(m["y"] for m in layout)
        span_x = max(m["x"] + m["w"] for m in layout) - min_x
        span_y = max(m["y"] + m["h"] for m in layout) - min_y
        if span_x <= 0 or span_y <= 0:
            raise PortalError(f"portal reported unusable geometry: {layout}")

        # Compose at a multiple of the target grid, then let one videoscale do
        # the final step; scaling straight to the grid would round each monitor
        # to a different size and leave seams.
        scale = max(1, round(span_x / self.grid_w))
        canvas_w = max(self.grid_w, span_x // scale)
        canvas_h = max(self.grid_h, span_y // scale)

        placed = []
        branches = []
        for i, mon in enumerate(layout):
            w = max(2, mon["w"] // scale)
            h = max(2, mon["h"] // scale)
            x = (mon["x"] - min_x) // scale
            y = (mon["y"] - min_y) // scale
            placed.append({**mon, "cx": x, "cy": y, "cw": w, "ch": h})
            branches.append(
                f"pipewiresrc fd={fds[i]} path={mon['node']} always-copy=true ! "
                f"videorate ! videoconvert ! videoscale ! "
                f"video/x-raw,width={w},height={h} ! comp.sink_{i}"
            )
        desc = (
            f"compositor name=comp background=black ! "
            f"video/x-raw,width={canvas_w},height={canvas_h},framerate={self.fps}/1 ! "
            f"videoconvert ! videoscale ! "
            f"video/x-raw,format=RGB,width={self.grid_w},height={self.grid_h} ! "
            f"appsink name=sink emit-signals=true max-buffers=1 drop=true sync=false "
            + " ".join(branches)
        )
        return desc, placed

    def _run(self, fds: list[int], layout: list[dict]) -> None:
        if len(layout) == 1:
            self._pipeline = Gst.parse_launch(
                self._single_desc(fds[0], layout[0]["node"])
            )
        else:
            desc, placed = self._composite_desc(fds, layout)
            self._pipeline = Gst.parse_launch(desc)
            comp = self._pipeline.get_by_name("comp")
            for i, mon in enumerate(placed):
                pad = comp.get_static_pad(f"sink_{i}")
                if pad is None:
                    raise RuntimeError(f"compositor pad sink_{i} missing")
                pad.set_property("xpos", mon["cx"])
                pad.set_property("ypos", mon["cy"])
        sink = self._pipeline.get_by_name("sink")
        sink.connect("new-sample", self._on_sample)

        bus = self._pipeline.get_bus()
        bus.add_signal_watch()

        def on_message(_bus, msg):
            if msg.type == Gst.MessageType.ERROR:
                err, _dbg = msg.parse_error()
                self._error = RuntimeError(f"gstreamer: {err.message}")
                self._ready.set()
                self._loop.quit()
            elif msg.type == Gst.MessageType.EOS:
                self._loop.quit()

        bus.connect("message", on_message)
        self._pipeline.set_state(Gst.State.PLAYING)
        self._loop.run()
        self._pipeline.set_state(Gst.State.NULL)

    # -- public ------------------------------------------------------------- #

    def start(self, timeout: float = 300.0) -> None:
        Gst.init(None)
        fds, layout = self._open_session()
        self._thread = threading.Thread(
            target=self._run, args=(fds, layout), daemon=True
        )
        self._thread.start()
        if not self._ready.wait(timeout):
            raise RuntimeError("no frame from the capture pipeline")
        if self._error:
            raise self._error

    def frame(self) -> tuple[int, int, bytes] | None:
        with self._lock:
            return self._frame

    def stop(self) -> None:
        if self._loop.is_running():
            self._loop.quit()
        if self._thread:
            self._thread.join(timeout=2.0)

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *_exc):
        self.stop()
