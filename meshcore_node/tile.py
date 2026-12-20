"""The launcher tile: the MeshCore node's status, statistics and settings.

It opens on Status. Left and right (or Z and C) page through the seven stats pages; ENTER opens
Settings (Node, Bluetooth, Network, Statistics, Service, Help). In Settings: F/X or up/down move,
ENTER goes in or sets, ESC goes back one level, H explains the row. ESC on Status leaves the app;
holding ESC three seconds leaves from anywhere.

It talks to the helper's socket for everything it shows or changes, and reads the statistics
store (SQLite, read only) for the graphs. It never shows a position except on the Position page.
"""

import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw

from . import emoji, helptext, store
from .client import Client, HelperError, HelperGone
from .config import KEEP_DAYS, PAIR_SECONDS, ROLES, SOCKET_PATH, Paths
from .screen import H, W, Keys, Screen, font
from .ui import (BAND, BG, BLUE, FAR, FG, GREEN, HINT, NEAR, RED, SLIDING, WARN, YELLOW, EntryPage,
                 HelpPage, Item, ListPage, Page, RollerPage, ValuePage, bar, boxed, clean, dots,
                 draw_marquee, fit, graph, off_box, slide, stat)

ESC, ENTER, KPENTER, UP, DOWN, LEFT, RIGHT = 1, 28, 96, 103, 108, 105, 106
K_F, K_X, K_Z, K_C, K_H, K_BACKSPACE = 33, 45, 44, 46, 35, 14
SHIFTS = (42, 54)
EXIT_HOLD, EXIT_HINT = 3.0, 0.5
STATUS_EVERY_S, LIVE_EVERY_S, INFO_EVERY_S, CONTACTS_EVERY_S, GRAPH_EVERY_S = 3.0, 5.0, 30.0, 30.0, 30.0
GRAPH_MINUTES = 60
LETTERS = dict(zip((16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 30, 31, 32, 33, 34, 35, 36, 37, 38,
                    44, 45, 46, 47, 48, 49, 50), "qwertyuiopasdfghjklzxcvbnm"))
DIGIT_KEYS = dict(zip(range(2, 12), "1234567890"))
PUNCT = {12: "-", 13: "=", 26: "[", 27: "]", 39: ";", 40: "'", 41: "`", 43: "\\", 51: ",", 52: ".",
         53: "/", 57: " "}
SHIFTED = dict(zip("1234567890-=[];'`\\,./", "!@#$%^&*()_+{}:\"~|<>?"))
DIGITS = "0123456789"
ADDRESS_CHARS = "0123456789abcdef./:"
DECIMAL = "0123456789."
SIGNED = "0123456789.-"
SNAP_DIR = os.environ.get("MCN_SNAP_DIR", ".")
STORE = os.environ.get("MCN_STORE", str(Paths().store))
PAIRING_NAMES = {"passkey": "Code", "justworks": "Button"}
CAP_NAMES = {"restore": "Turn off, on again when back", "stop": "Turn off and stay off",
             "keep": "Keep running"}
CAP_SHORT = {"restore": "Turn off, back on", "stop": "Turn off", "keep": "Keep running"}
BANDWIDTHS = (7.8, 10.4, 15.6, 20.8, 31.25, 41.7, 62.5, 125.0, 250.0, 500.0)
STATS_PAGES = ("Status", "Signal", "Traffic", "Packet types", "Airtime", "Mesh", "Clients", "System")
PAGER_HINT = "\x00\u2190\u2192 pages   ENTER settings   ESC back"


def cap_colour(cap: str) -> Tuple[int, int, int]:
    """Green when attached, yellow when the Cap is gone, neutral otherwise (e.g. Not watched)."""
    if cap == "attached":
        return GREEN
    return YELLOW if cap.startswith(("removed", "missing", "not found", "Cap removed", "Cap is on",
                                     "Another Cap")) else NEAR


def cap_chip_on(cap: str) -> bool:
    """The header's Cap chip: lit with the Cap seen, or unwatched (Keep running: nothing says it is gone)."""
    return cap in ("attached", "Not watched")


def ago(s: int) -> str:
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} m"
    if s < 86400:
        return f"{s // 3600} h"
    return f"{s // 86400} d"


def dur(s: int) -> str:
    d, r = divmod(int(s), 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    if d:
        return f"{d} d {h:02d}:{m:02d}"
    if h:
        return f"{h} h {m} m"
    return f"{m} min"


def num(v: Any, fmt: str = "{:g}", none: str = "-") -> str:
    return none if v is None else fmt.format(v)


def reach_text(reach: List[str]) -> str:
    return "this device" if not reach else " + ".join(reach)


class PairPage(Page):
    """The pairing window: a code in big digits (code method), or a plain instruction."""

    def __init__(self) -> None:
        self.info: Dict[str, Any] = {"open": True, "seconds": PAIR_SECONDS, "code": None}
        self.next = 0.0

    def draw(self, app: "App", d: ImageDraw.ImageDraw) -> str:
        d.text((8, 36), "Pair new phone", font=font(15), fill=BLUE, anchor="lm")
        left, code = int(self.info.get("seconds", 0)), self.info.get("code")
        method = app.st.get("pairing_method", "passkey")
        if not self.info.get("open"):
            d.text((W // 2, 92), "Pairing is closed", font=font(16), fill=NEAR, anchor="mm")
            return "\x00ESC:back"
        if code:
            d.text((W // 2, 62), "Type this code on your phone", font=font(13), fill=NEAR, anchor="mm")
            d.text((W // 2, 100), " ".join(code), font=font(36, True), fill=FG, anchor="mm")
        elif method == "passkey":
            d.text((W // 2, 62), "In the MeshCore app, connect to this node.", font=font(12),
                   fill=NEAR, anchor="mm")
            d.text((W // 2, 92), "A 6-digit code will show here", font=font(14), fill=FG, anchor="mm")
        else:
            d.text((W // 2, 62), "In the MeshCore app, connect to this node.", font=font(12),
                   fill=NEAR, anchor="mm")
            d.text((W // 2, 92), "Tap Pair on your phone", font=font(15), fill=FG, anchor="mm")
        d.text((W // 2, 130), f"Open for {left // 60}:{left % 60:02d}", font=font(14), fill=BLUE, anchor="mm")
        return "\x00ESC:close pairing"

    def tick(self, app: "App") -> bool:
        if time.monotonic() >= self.next:
            self.next = time.monotonic() + 1.0
            res = app.call("pair_status", quiet=True)
            if res is not None and res != self.info:
                self.info = res
                return True
        return False

    def key(self, app: "App", code: int) -> None:
        pass


class Pager(Page):
    """Status and the seven stats pages, paged with left and right."""

    full = True

    def __init__(self) -> None:
        self.i = 0
        self.scroll = 0
        self.since = time.monotonic()
        self.next_live = self.next_info = self.next_graph = 0.0
        self.last_contacts = 0.0

    def tick(self, app: "App") -> bool:
        changed = False
        t = time.monotonic()
        if t >= self.next_info:
            self.next_info = t + INFO_EVERY_S
            app.load_info()
            changed = True
        if t >= self.next_live:
            self.next_live = t + LIVE_EVERY_S
            want = STATS_PAGES[self.i] == "Mesh" and t - self.last_contacts >= CONTACTS_EVERY_S
            res = app.call("stats_live", quiet=True, contacts=want)
            if res is not None:
                if "contact_counts" in res:
                    self.last_contacts = t
                elif "contact_counts" in app.live:
                    res["contact_counts"] = app.live["contact_counts"]
                app.live = res
                changed = True
        if t >= self.next_graph:
            self.next_graph = t + GRAPH_EVERY_S
            app.load_graph()
            changed = True
        return changed

    def key(self, app: "App", code: int) -> None:
        if code in app.LEFT and self.i > 0:
            self.i -= 1
            self.scroll = 0
            self.next_live = 0.0 if STATS_PAGES[self.i] == "Mesh" else self.next_live
        elif code in app.RIGHT and self.i < len(STATS_PAGES) - 1:
            self.i += 1
            self.scroll = 0
            self.next_live = 0.0 if STATS_PAGES[self.i] == "Mesh" else self.next_live
        elif code in app.UP:
            self.scroll = max(0, self.scroll - 1)
        elif code in app.DOWN:
            self.scroll += 1
        elif code in app.OK:
            app.push(app.settings())
        elif code == app.K_HELP:
            app.push(HelpPage("Status", helptext.PAGES["Status"]))

    def draw(self, app: "App", d: ImageDraw.ImageDraw) -> str:
        name = STATS_PAGES[self.i]
        d.text((8, 12), name, font=font(17), fill=BLUE, anchor="lm")
        dots(d, len(STATS_PAGES), self.i)
        if app.gone:
            return ""
        return getattr(self, "p_" + name.lower().replace(" ", "_"))(app, d)

    # -- the pages -----------------------------------------------------------------------

    def p_status(self, app: "App", d: ImageDraw.ImageDraw) -> str:
        info, st, live = app.info, app.st, app.live
        name = clean(str(info.get("name") or live.get("self", {}).get("name") or "")) or "..."
        slide(d, (8, 35), name, font(17, True), 214, FG, self.since)
        running = st.get("node_running")
        d.ellipse((232, 30, 241, 39), fill=GREEN if running else (110, 110, 110))
        d.text((312, 35), "Running" if running else "Stopped", font=font(13), fill=FG if running else NEAR,
               anchor="rm")
        key = str(info.get("public_key", ""))
        fw = info.get("firmware")
        cap = str(st.get("cap", "?"))
        capc = cap_colour(cap)
        bt = "off"
        if st.get("bluetooth"):
            phones = live.get("bluetooth") or info.get("connected") or []
            bt = "on · " + PAIRING_NAMES.get(st.get("pairing_method"), "?") + (" · " + ", ".join(phones) if phones else "")
        radio = "-"
        if "freq_mhz" in info:
            radio = (f"{info['freq_mhz']:g} MHz · BW {info['bw_khz']:g} · SF{info['sf']} · CR{info['cr']}"
                     f" · {info['tx_power']} dBm")
        ports = sorted(app.ports, key=lambda p: p["port"])
        net = " · ".join(f"TCP {p['port']} {reach_text(p['reach'])}" for p in ports) or "no ports"
        # Two rows of label-over-value pairs, then Radio and Network as one line each (label on
        # the left, the value sliding when long), all clear of the hint line.
        pairs = [((8, 48, "Key", (key[:8] + "…" + key[-4:]) if key else "-", FG),
                  (164, 48, "Firmware", f"{fw} · {info.get('build_date', '')}" if fw else "-", FG)),
                 ((8, 78, "LoRa Cap", cap, capc), (164, 78, "Bluetooth", bt, FG))]
        for row in pairs:
            for x, y, label, value, color in row:
                d.text((x, y), label, font=font(10), fill=NEAR)
                if label == "LoRa Cap":      # the waiting texts are long: slide them
                    slide(d, (x, y + 22), value, font(13), 150, color, self.since)
                else:
                    d.text((x, y + 14), fit(d, value, font(13), 150), font=font(13), fill=color)
        for y, label, value in ((116, "Radio", radio), (138, "Network", net)):
            d.text((8, y), label, font=font(10), fill=NEAR, anchor="lm")
            slide(d, (62, y), value, font(13), 250, FG, self.since)
        return PAGER_HINT

    def _rows(self, app: "App") -> Optional[List[Tuple[int, Dict[str, Any]]]]:
        if not app.st.get("record", True):
            return None
        return app.rows or []

    def p_signal(self, app: "App", d: ImageDraw.ImageDraw) -> str:
        s = app.live.get("stats", {})
        stat(d, 8, 24, "Noise floor", num(s.get("noise_floor"), "{} dBm"), YELLOW)
        stat(d, 112, 24, "Last RSSI", num(s.get("last_rssi"), "{} dBm"), GREEN)
        stat(d, 216, 24, "Last SNR", num(s.get("last_snr"), "{:g} dB"), BLUE)
        d.text((8, 60), "RSSI and noise floor (dBm)", font=font(10), fill=NEAR)
        d.text((8, 114), "SNR (dB)", font=font(10), fill=NEAR)
        rows = self._rows(app)
        if rows is None:
            off_box(d, (8, 72, 312, 110))
            off_box(d, (8, 126, 312, 152))
        else:
            graph(d, (8, 72, 312, 110), [([v for _, v in store.series(rows, "nf")], YELLOW),
                                         ([v for _, v in store.series(rows, "rssi")], GREEN)])
            graph(d, (8, 126, 312, 152), [([v for _, v in store.series(rows, "snr")], BLUE)])
        return PAGER_HINT

    def p_traffic(self, app: "App", d: ImageDraw.ImageDraw) -> str:
        r = dict(app.live.get("rates", {}))
        for key, col in (("recv", "rx"), ("sent", "tx"), ("recv_errors", "rxe")):
            if r.get(key) is None and app.rows:
                last = store.rate(app.rows[-6:], col)
                if last:
                    r[key] = sum(v for _, v in last) / len(last)
        stat(d, 8, 24, "Received /min", num(r.get("recv"), "{:.1f}"), GREEN)
        stat(d, 112, 24, "Sent /min", num(r.get("sent"), "{:.1f}"), FG)
        stat(d, 216, 24, "Errors /min", num(r.get("recv_errors"), "{:.1f}"), YELLOW)
        x = 8
        d.text((x, 60), "Per minute:", font=font(10), fill=NEAR)
        x += 58
        series = (("flood in", "rxf", BLUE), ("direct in", "rxd", GREEN), ("flood out", "txf", YELLOW),
                  ("direct out", "txd", RED))
        for label, _, color in series:
            d.rectangle((x, 62, x + 6, 68), fill=color)
            d.text((x + 9, 60), label, font=font(10), fill=NEAR)
            x += 13 + int(d.textlength(label, font=font(10))) + 6
        rows = self._rows(app)
        if rows is None:
            off_box(d, (8, 74, 312, 152))
        else:
            graph(d, (8, 74, 312, 152), [([v for _, v in store.rate(rows, k)], c) for _, k, c in series], lo=0)
        return PAGER_HINT

    def p_packet_types(self, app: "App", d: ImageDraw.ImageDraw) -> str:
        px = app.live.get("proxy", {})
        types = sorted(px.get("rf_payload", {}).items(), key=lambda kv: -kv[1])
        if not types:
            d.text((W // 2, 90), "No packets counted yet (proxy metrics)", font=font(12), fill=HINT, anchor="mm")
            return PAGER_HINT
        shown, rest = types[:6], sum(v for _, v in types[6:])
        if rest:
            shown.append(("other", rest))
        top = max(v for _, v in shown) or 1
        for n, (label, v) in enumerate(shown):
            y = 26 + n * 15
            d.text((8, y), fit(d, label, font(11), 66), font=font(11), fill=NEAR)
            bar(d, 78, y + 2, 170, 10, v / top, BLUE)
            d.text((78 + max(2, int(170 * v / top)) + 5, y), f"{v:,}".replace(",", " "), font=font(11), fill=FG)
        ch = px.get("channels", {})
        k, u = ch.get("known", 0), ch.get("unknown", 0)
        y = 136
        d.text((8, y), "Channels:", font=font(11), fill=NEAR)
        if k + u:
            split = int(232 * k / (k + u))
            d.rectangle((78, y, 310, y + 13), fill=(60, 60, 60))
            d.rectangle((78, y, 78 + split, y + 13), fill=(40, 160, 70))
            d.text((81, y + 1), f"known {k}", font=font(10), fill=BG if split > 60 else FG)
            d.text((307, y + 1), f"unknown {u}", font=font(10), fill=FG, anchor="ra")
        return PAGER_HINT

    def p_airtime(self, app: "App", d: ImageDraw.ImageDraw) -> str:
        s = app.live.get("stats", {})
        up = s.get("uptime_s")
        txp = rxp = None
        if up:
            txp, rxp = 100.0 * s.get("tx_air_s", 0) / up, 100.0 * s.get("rx_air_s", 0) / up
        stat(d, 8, 24, "Up", dur(up) if up else "-", FG)
        stat(d, 112, 24, "Transmit", num(txp, "{:.1f} %"), GREEN)
        stat(d, 216, 24, "Receive", num(rxp, "{:.1f} %"), FG)
        stat(d, 8, 58, "TX air", dur(s["tx_air_s"]) if "tx_air_s" in s else "-", FG, 15)
        stat(d, 112, 58, "RX air", dur(s["rx_air_s"]) if "rx_air_s" in s else "-", FG, 15)
        stat(d, 216, 58, "Send queue", num(s.get("queue")), GREEN, 15)
        d.text((8, 92), "Airtime use (%): transmit, receive", font=font(10), fill=NEAR)
        rows = self._rows(app)
        if rows is None:
            off_box(d, (8, 104, 312, 152))
        else:
            tx = [v / 60.0 * 100 for _, v in store.rate(rows, "txa")]  # air seconds per minute
            rx = [v / 60.0 * 100 for _, v in store.rate(rows, "rxa")]
            graph(d, (8, 104, 312, 152), [(tx, FG), (rx, GREEN)], lo=0)
        return PAGER_HINT

    def p_mesh(self, app: "App", d: ImageDraw.ImageDraw) -> str:
        cc = app.live.get("contact_counts", {})
        for x, label, key, color in ((8, "Nodes", "total", FG), (84, "Repeaters", "repeater", BLUE),
                                     (160, "Rooms", "room", YELLOW), (236, "Companions", "companion", GREEN)):
            stat(d, x, 24, label, num(cc.get(key)), color, 17, 74)
        d.text((8, 61), "Heard lately", font=font(10), fill=NEAR)
        for x, label in ((206, "SNR"), (244, "RSSI"), (274, "Hops"), (312, "Ago")):
            d.text((x, 61), label, font=font(10), fill=NEAR, anchor="ra")
        marked = False
        for n, h in enumerate(app.live.get("heard", [])[:5]):
            y = 74 + n * 16
            emoji.draw(d, (8, y), fit(d, clean(str(h["name"])) or "?", font(12), 150), font(12), FG)
            snr = h["snr"]
            last_hop = h["hops"] not in (0, None)
            marked |= last_hop
            color = GREEN if snr >= 5 else (YELLOW if snr >= -5 else RED)
            d.text((206, y), f"{snr:g}" + ("*" if last_hop else ""), font=font(12),
                   fill=NEAR if last_hop else color, anchor="ra")
            d.text((244, y), str(h["rssi"]), font=font(12), fill=FG, anchor="ra")
            d.text((274, y), "-" if h["hops"] is None else str(h["hops"]), font=font(12), fill=FG, anchor="ra")
            d.text((312, y), ago(h["ago"]), font=font(12), fill=NEAR, anchor="ra")
        if not app.live.get("heard"):
            d.text((W // 2, 110), "Nothing heard yet", font=font(12), fill=HINT, anchor="mm")
        return "\x00* SNR of the last hop   \u2190\u2192 pages   ESC back" if marked else PAGER_HINT

    def p_clients(self, app: "App", d: ImageDraw.ImageDraw) -> str:
        live = app.live
        rows: List[Tuple[bool, str, str, str]] = []
        phones = live.get("bluetooth", [])
        rows.append((bool(phones), "Bluetooth", ", ".join(phones) or "no phone", "connected" if phones else
                     ("on" if app.st.get("bluetooth") else "off")))
        for p in sorted(live.get("ports", []), key=lambda p: p["port"]):
            n = p.get("clients") or 0
            remote = [a for a in p.get("peers", []) if a not in ("127.0.0.1", "::1")]
            local = len(p.get("peers", [])) - len(remote)
            sub = reach_text(p["reach"]) + (" only" if not p["reach"] else "")
            if remote:
                sub += " · from " + ", ".join(remote[:2])
            elif local:
                sub += " · an app here"
            right = f"{n} client{'s' if n != 1 else ''}" if n else "idle"
            if p.get("unread") is not None:
                right += f" · {p['unread']} unread"
            rows.append((n > 0, f"TCP {p['port']}", sub, right))
        px = live.get("proxy", {})
        rows.append((bool(px.get("upstream_connected")), "Node link", "proxy to node",
                     ("up" if px.get("upstream_connected") else "down") + f" · {px.get('reconnects', 0)} reconnects"))
        self.scroll = max(0, min(self.scroll, len(rows) - 4))
        for n, (on, title, sub, right) in enumerate(rows[self.scroll:self.scroll + 4]):
            y = 28 + n * 31
            d.ellipse((8, y + 4, 17, y + 13), fill=GREEN if on else (110, 110, 110))
            d.text((24, y), title, font=font(14, True), fill=FG)
            d.text((24, y + 16), fit(d, sub, font(10), 180), font=font(10), fill=NEAR)
            d.text((312, y + 2), right, font=font(11), fill=FG, anchor="ra")
        return "\x00\u2190\u2192 pages   F/X scroll   ESC back" if len(rows) > 4 else PAGER_HINT

    def p_system(self, app: "App", d: ImageDraw.ImageDraw) -> str:
        live, st, info = app.live, app.st, app.info
        cap = str(st.get("cap", "?"))
        stat(d, 8, 24, "LoRa Cap", cap[:1].upper() + cap[1:], cap_colour(cap), 15)
        pw = st.get("cap_power")
        stat(d, 112, 24, "Cap power", "5 V on" if pw else ("5 V off" if pw is False else "-"),
             GREEN if pw else NEAR, 15)
        b = live.get("battery", {})
        bt = (f"{b['percent']:g} %" if "percent" in b else "-") + (f"  {b['volts']:.1f} V" if "volts" in b else "")
        stat(d, 216, 24, "Battery", bt, FG, 15)
        stat(d, 8, 56, "Node CPU", num(live.get("cpu"), "{:.1f} %"), FG, 15)
        stat(d, 112, 56, "Node memory", num(live.get("rss_kb") and live["rss_kb"] / 1024, "{:.1f} MB"), FG, 15)
        sto = live.get("storage", {})
        stat(d, 216, 56, "Storage", num(sto.get("storage_used_kb"), "{} kB"), FG, 15)
        stat(d, 8, 88, "Restarts", num(live.get("node_unit", {}).get("restarts")), GREEN, 15)
        stat(d, 112, 88, "Firmware", str(info.get("firmware") or live.get("device", {}).get("firmware") or "-"), FG, 15)
        stat(d, 216, 88, "Built", str(info.get("build_date") or live.get("device", {}).get("build_date") or "-"), FG, 15)
        x = 8
        u = live.get("units", {})
        for label, key in (("Node", "node"), ("Proxy", "proxy"), ("BT", "bluetooth"), ("Helper", "helper"),
                           ("Recorder", "sampler"), ("Cap watch", "capwatch")):
            on = bool(u.get(key))
            w = int(d.textlength(label, font=font(10))) + 16
            d.rounded_rectangle((x, 126, x + w, 142), 5, fill=(20, 80, 40) if on else (55, 55, 55))
            d.ellipse((x + 4, 131, x + 9, 136), fill=GREEN if on else (120, 120, 120))
            d.text((x + 12, 134), label, font=font(10), fill=FG, anchor="lm")
            x += w + 3
        return PAGER_HINT


class App:
    UP, DOWN, OK = (UP, K_F), (DOWN, K_X), (ENTER, KPENTER)
    LEFT, RIGHT = (LEFT, K_Z), (RIGHT, K_C)
    LEFT_ARROW, RIGHT_ARROW = (105,), (106,)
    K_HELP, K_BACKSPACE = K_H, K_BACKSPACE

    def __init__(self, client: Client, screen: Screen, keys: Keys) -> None:
        self.c, self.screen, self.keys = client, screen, keys
        self.st: Dict[str, Any] = {}
        self.ports: List[Dict[str, Any]] = []
        self.metrics: Dict[str, Any] = {}
        self.info: Dict[str, Any] = {}
        self.live: Dict[str, Any] = {}
        self.rows: List[Tuple[int, Dict[str, Any]]] = []
        self.ifaces: List[Dict[str, Any]] = []
        self.gone = ""
        self.message, self.message_until, self.message_bad = "", 0.0, False
        self.confirm: Optional[Tuple[str, List[str], Callable[[], None], str]] = None
        self.esc_down: Optional[float] = None
        self.shift = False
        self.running = True
        self.sliding = False
        self.hint_text, self.hint_since = "", 0.0
        self.stack: List[Page] = []
        self.refresh()
        self.stack.append(Pager())

    # -- helper calls ----------------------------------------------------------

    def call(self, cmd: str, quiet: bool = False, **args: Any) -> Optional[Dict[str, Any]]:
        try:
            res = self.c.call(cmd, **args)
            self.gone = ""
            return res
        except HelperGone as exc:
            self.gone = str(exc)
        except HelperError as exc:
            if not quiet:
                self.say(str(exc), 5, bad=True)
        return None

    def refresh(self) -> None:
        st = self.call("status", quiet=True)
        if st is not None:
            self.st = st
        res = self.call("ports", quiet=True)
        if res is not None:
            self.ports, self.metrics = res["ports"], res["metrics"]

    def load_info(self) -> None:
        res = self.call("node_info", quiet=True)
        if res is not None:
            self.info = res

    def load_graph(self) -> None:
        if not self.st.get("record", True):
            self.rows = []
            return
        rows = store.read_recent(Path(STORE), int(time.time()) - GRAPH_MINUTES * 60)
        self.rows = rows or []

    def load_ifaces(self) -> None:
        res = self.call("interfaces", quiet=True)
        if res is not None:
            self.ifaces = res["interfaces"]

    def say(self, text: str, seconds: float = 3, bad: bool = False) -> None:
        self.message, self.message_until, self.message_bad = text, time.monotonic() + seconds, bad

    def ask(self, question: str, then: Callable[[], None], lines: Optional[List[str]] = None,
            warn: str = "") -> None:
        self.confirm = (question, lines or [], then, warn)

    def apply(self, cmd: str, note: str = "", **args: Any) -> bool:
        if note:
            self.say(note, 6)
            self.draw()
        ok = self.call(cmd, **args) is not None
        self.refresh()
        if ok and note:
            self.message_until = 0
        return ok

    def char_for(self, code: int, free: bool = False) -> str:
        ch = LETTERS.get(code) or DIGIT_KEYS.get(code) or PUNCT.get(code, "")
        if not ch:
            return ""
        if self.shift:
            return ch.upper() if ch.isalpha() else SHIFTED.get(ch, ch)
        return ch

    def help_for(self, item: Item, page: Page) -> None:
        cat = None
        if isinstance(page, RollerPage) and page.side and page.side[0] == list(self.CATS):
            cat = self.CATS[page.side[1]]
        if item.label in helptext.PAGES:
            self.push(HelpPage(item.label, helptext.PAGES[item.label]))
        elif cat in helptext.PAGES:
            self.push(HelpPage(cat, helptext.PAGES[cat]))
        elif item.help:
            self.say(item.help, 6)

    # -- navigation ------------------------------------------------------------

    def push(self, page: Page) -> None:
        self.message_until = 0  # an old toast does not follow you into the next page
        self.stack.append(page)

    def pop(self) -> None:
        if len(self.stack) > 1:
            self.stack.pop()
        else:
            self.running = False

    def back(self) -> None:
        if self.confirm:
            self.confirm = None
            return
        page = self.stack[-1]
        if isinstance(page, PairPage):
            self.call("pair_close", quiet=True)
        self.pop()

    # -- Settings --------------------------------------------------------------

    CATS = ("Node", "Bluetooth", "Network", "Statistics", "Service", "Help")

    def settings(self) -> RollerPage:
        builders = {"Node": self.node_items, "Bluetooth": self.bt_items, "Network": self.net_items,
                    "Statistics": self.stats_items, "Service": self.service_items, "Help": self.help_items}
        cats = list(self.CATS)

        def state(name: str) -> Callable[[], str]:
            def f() -> str:
                st, info = self.st, self.info
                if name == "Node":
                    return clean(str(info.get("name", ""))) or ("off" if not st.get("node_running") else "...")
                if name == "Bluetooth":
                    return ("On · " + PAIRING_NAMES.get(st.get("pairing_method"), "?")) if st.get("bluetooth") else "Off"
                if name == "Network":
                    ps = sorted(self.ports, key=lambda p: p["port"])
                    if not ps:
                        return "no ports"
                    opened = [p for p in ps if p["reach"]]
                    return f"TCP {ps[0]['port']}" + (f" +{len(ps) - 1}" if len(ps) > 1 else "") + \
                        (" · open" if opened else " · this device")
                if name == "Statistics":
                    return f"On · {st.get('keep_days', 7)} d" if st.get("record") else "Off"
                if name == "Service":
                    return "Running" if st.get("node_running") else "Stopped"
                return ""
            return f

        items = []
        for i, name in enumerate(cats):
            def go(i: int = i, name: str = name) -> None:
                self.push(RollerPage(builders[name], side=(cats, i)))
            items.append(Item(name, "page", state(name), go, helptext.ROW[name]))
        return RollerPage(lambda: items)

    def switch(self, label: str, key: str, cmd: str, note: str = "") -> Item:
        def flip() -> None:
            self.apply(cmd, note, value=not self.st.get(key))
        return Item(label, "switch", lambda: bool(self.st.get(key)), flip, helptext.ROW[label])

    def need_node(self) -> bool:
        if not self.st.get("node_running"):
            self.say("Turn the node on first (Service).", 4, bad=True)
            return False
        if not self.info.get("name") and "freq_mhz" not in self.info:
            self.load_info()
        if "freq_mhz" not in self.info:
            self.say("The node does not answer yet. Try again in a moment.", 4, bad=True)
            return False
        return True

    def change(self, what: str, old: str, new: str, cmd: str, warn: str = "", **args: Any) -> None:
        def go() -> None:
            if self.apply(cmd, "Applying...", **args):
                self.load_info()
                self.say(f"{what}: done", 3)
        noun = what if what[1:2].isupper() else what.lower()
        self.ask(f"Change {noun}?", go, [f"Now:  {old}", f"New:  {new}"], warn)

    # Node ----------------------------------------------------------------------

    def node_items(self) -> List[Item]:
        info = self.info

        def name() -> None:
            if not self.need_node():
                return
            old = str(self.info.get("name", ""))

            def ok(text: str) -> None:
                if text == old:
                    return self.say("The name is unchanged.")
                self.change("Name", boxed(old), boxed(text), "node_set_name", name=text)
            self.push(EntryPage("Name", "What other nodes see. A \u25a1 is a character this "
                                "keyboard cannot type: it stays unless you delete it.", None, ok, old,
                                maxlen=31, max_bytes=31))

        def tx() -> None:
            if not self.need_node():
                return
            cur, top = int(self.info["tx_power"]), int(self.info.get("max_tx_power", 22))

            def ok(v: int) -> None:
                if v != cur:
                    self.change("TX power", f"{cur} dBm", f"{v} dBm", "node_set_tx_power", dbm=v)
            self.push(ValuePage("TX power", [(v, f"{v} dBm") for v in range(top, -10, -1)], cur, ok,
                                helptext.ROW["TX power"]))

        def advert() -> None:
            if not self.need_node():
                return

            def ok(v: str) -> None:
                self.ask("Send an advert?", lambda: self.apply("node_send_advert", "Sending...", flood=v == "flood")
                         and self.say("Advert sent", 3),
                         ["Nearby: nodes in direct range" if v == "nearby" else "Flood: passed on by repeaters"])
            self.push(ValuePage("Send advert", [("nearby", "Nearby"), ("flood", "Flood")], "nearby", ok,
                                helptext.ROW["Send advert"]))

        def radio_text(i: Dict[str, Any]) -> str:
            return f"{i['freq_mhz']:g} MHz" if "freq_mhz" in i else "-"
        return [
            Item("Name", "choice", lambda: clean(str(self.info.get("name", ""))) or "-", name, helptext.ROW["Name"]),
            Item("Radio", "choice", lambda: radio_text(self.info), self.radio_page, helptext.ROW["Radio"]),
            Item("TX power", "choice", lambda: num(self.info.get("tx_power"), "{} dBm"), tx, helptext.ROW["TX power"]),
            Item("Position", "choice", lambda: ("Set" if self.info.get("position_set") else "Not set")
                 if "position_set" in self.info else "-", self.position_page, helptext.ROW["Position"]),
            Item("Send advert", "page", run=advert, help=helptext.ROW["Send advert"]),
        ]

    def radio_page(self) -> None:
        if not self.need_node():
            return
        i = self.info
        cur = {"freq": float(i["freq_mhz"]), "bw": float(i["bw_khz"]), "sf": int(i["sf"]), "cr": int(i["cr"])}
        draft = dict(cur)

        def text(r: Dict[str, Any]) -> str:
            return f"{r['freq']:g} MHz · BW {r['bw']:g} · SF{r['sf']} · CR{r['cr']}"

        def freq() -> None:
            def ok(t: str) -> None:
                try:
                    v = float(t)
                except ValueError:
                    return self.say("Not a number", 3, bad=True)
                if not 150 <= v <= 2500:
                    return self.say("150 to 2500 MHz", 3, bad=True)
                draft["freq"] = round(v, 3)
            self.push(EntryPage("Frequency (MHz)", "For example 869.618 or 910.525. The same as "
                                "the other nodes of your mesh.", DECIMAL, ok, f"{draft['freq']:g}", maxlen=9))

        def choose(key: str, label: str, choices: List[Tuple[Any, str]]) -> Callable[[], None]:
            def go() -> None:
                self.push(ValuePage(label, choices, draft[key], lambda v: draft.__setitem__(key, v)))
            return go

        def apply() -> None:
            if draft == cur:
                return self.say("Nothing changed", 3)
            self.change("Radio", text(cur), text(draft), "node_set_radio",
                        "Until the other nodes use the same settings, this node hears no one.",
                        freq=draft["freq"], bw=draft["bw"], sf=draft["sf"], cr=draft["cr"])
        items = [
            Item("Frequency", "choice", lambda: f"{draft['freq']:g}", freq, "MHz, 150 to 2500."),
            Item("Bandwidth", "choice", lambda: f"{draft['bw']:g} kHz",
                 choose("bw", "Bandwidth", [(b, f"{b:g} kHz") for b in BANDWIDTHS]), "kHz."),
            Item("Spreading factor", "choice", lambda: f"SF{draft['sf']}",
                 choose("sf", "Spreading factor", [(v, f"SF{v}") for v in range(5, 13)]), "5 to 12."),
            Item("Coding rate", "choice", lambda: f"CR{draft['cr']}",
                 choose("cr", "Coding rate", [(v, f"CR{v} (4/{v})") for v in range(5, 9)]), "5 to 8."),
            Item("Apply changes", "action", run=apply, help="Shows the old and new settings and asks first."),
        ]
        self.push(RollerPage(lambda: items, title="Node › Radio"))

    def position_page(self) -> None:
        if not self.need_node():
            return
        pos = self.call("node_position")
        if pos is None:
            return
        cur = {"lat": float(pos["lat"]), "lon": float(pos["lon"])}
        draft = dict(cur)

        def text(p: Dict[str, float]) -> str:
            return "not set" if not (p["lat"] or p["lon"]) else f"{p['lat']:.6f}, {p['lon']:.6f}"

        def entry(key: str, label: str, lim: float) -> Callable[[], None]:
            def go() -> None:
                def ok(t: str) -> None:
                    try:
                        v = float(t)
                    except ValueError:
                        return self.say("Not a number", 3, bad=True)
                    if not -lim <= v <= lim:
                        return self.say(f"-{lim:g} to {lim:g}", 3, bad=True)
                    draft[key] = round(v, 6)
                self.push(EntryPage(label, f"Decimal degrees, -{lim:g} to {lim:g}.", SIGNED, ok,
                                    f"{draft[key]:.6f}".rstrip("0").rstrip("."), maxlen=11))
            return go

        def apply(p: Dict[str, float]) -> None:
            if p == cur:
                return self.say("Nothing changed", 3)
            self.change("Position", text(cur), text(p), "node_set_position", lat=p["lat"], lon=p["lon"])
        items = [
            Item("Latitude", "choice", lambda: f"{draft['lat']:.6f}", entry("lat", "Latitude", 90), "North is +."),
            Item("Longitude", "choice", lambda: f"{draft['lon']:.6f}", entry("lon", "Longitude", 180), "East is +."),
            Item("Apply changes", "action", run=lambda: apply(draft), help="Shows the old and new position first."),
            Item("Clear position", "action", run=lambda: apply({"lat": 0.0, "lon": 0.0}),
                 help="The node says nothing about where it is."),
        ]
        self.push(RollerPage(lambda: items, title="Node › Position"))

    # Bluetooth -------------------------------------------------------------------

    def bt_items(self) -> List[Item]:
        def pair() -> None:
            if not self.st.get("node_running"):
                self.say("Turn the node on first (Service).", 4, bad=True)
            elif not self.st.get("bluetooth"):
                self.say("Turn on Use Bluetooth first.", 4, bad=True)
            elif self.call("pair_open") is not None:
                self.push(PairPage())

        def method() -> None:
            def set_method(v: str) -> None:
                self.apply("pairing_method", "Applying... (the node restarts)", value=v)
            self.push(ValuePage("Pairing method", [("passkey", "Code on screen"), ("justworks", "Pair button")],
                                self.st.get("pairing_method"), set_method, helptext.ROW["Pairing method"]))
        return [
            self.switch("Use Bluetooth", "bluetooth", "bluetooth", "Applying... (the node restarts)"),
            Item("Pairing method", "choice", lambda: PAIRING_NAMES.get(self.st.get("pairing_method"), "?"),
                 method, helptext.ROW["Pairing method"]),
            Item("Pair new phone", "page", run=pair, help=helptext.ROW["Pair new phone"]),
        ]

    # Network ---------------------------------------------------------------------

    def find(self, name: str) -> Optional[Dict[str, Any]]:
        return next((p for p in self.ports if p["name"] == name), None)

    def net_items(self) -> List[Item]:
        out = []
        for p in sorted(self.ports, key=lambda p: p["port"]):
            def go(n: str = p["name"]) -> None:
                self.push(RollerPage(lambda: self.port_items(n), side=([self.port_label(n)], 0)))
            out.append(Item(f"TCP {p['port']}", "choice", lambda n=p["name"]: self.port_value(n), go,
                            f"{helptext.ROLE_NAMES.get(p['role'], p['role'])}. ENTER to change it."))
        m = self.metrics

        def metrics() -> None:
            self.push(RollerPage(self.metrics_items, side=(["Metrics port"], 0)))
        out += [Item("Add port", "action", run=self.add_port, help=helptext.ROW["Add port"]),
                Item("Metrics port", "choice", lambda: f"{self.metrics.get('port') or 'off'} · "
                     + reach_text(self.metrics.get("reach", [])), metrics, helptext.ROW["Metrics port"])]
        return out

    def port_label(self, name: str) -> str:
        p = self.find(name)
        return f"TCP {p['port']}" if p else name

    def port_value(self, name: str) -> str:
        p = self.find(name)
        return reach_text(p["reach"]) if p else ""

    def add_port(self) -> None:
        def made(text: str) -> None:
            res = self.call("port_add", port=int(text))
            self.refresh()
            if res is not None:
                n = res["name"]
                self.push(RollerPage(lambda: self.port_items(n), side=([self.port_label(n)], 0)))
        self.push(EntryPage("New TCP port", "Port number, 1024 to 65535. It starts on this device "
                            "only and read only.", DIGITS, made, maxlen=5))

    def remove_port(self, name: str) -> None:
        if self.call("port_remove", name=name) is not None:
            self.refresh()
            while len(self.stack) > 1 and isinstance(self.stack[-1], RollerPage) \
                    and self.stack[-1].side is not None and self.stack[-1].side[0][0].startswith("TCP") \
                    and self.find(name) is None and self.stack[-1].side[0] != ["Network"]:
                if not any(isinstance(s, RollerPage) and s.side and s.side[0] == list(self.CATS)
                           for s in self.stack[-1:]):
                    self.stack.pop()
                else:
                    break

    def port_items(self, name: str) -> List[Item]:
        p = self.find(name)
        if p is None:
            return [Item("(removed)", "info")]

        def set_port() -> None:
            def ok(text: str) -> None:
                self.apply("port_update", name=name, port=int(text))
            self.push(EntryPage("Port", "Port number, 1024 to 65535. 5990 and 5991 are kept for "
                                "the node and this app.", DIGITS, ok, str(self.find(name)["port"]), maxlen=5))

        def set_role() -> None:
            def ok(v: str) -> None:
                self.apply("port_update", name=name, role=v)
            self.push(ValuePage("Permissions", [(r, helptext.ROLE_NAMES[r]) for r in ROLES],
                                self.find(name)["role"], ok, "Read only, Chat, Manage contacts, Full control."))

        def remove() -> None:
            self.ask(f"Remove TCP {self.find(name)['port']}?", lambda: self.remove_port(name),
                     ["Apps using it lose their connection."])
        label = f"TCP {p['port']}"
        return [
            Item("Port", "choice", lambda: str(self.find(name)["port"]), set_port, helptext.ROW["Port"]),
            Item("Permissions", "choice", lambda: helptext.ROLE_NAMES.get(self.find(name)["role"], "?"),
                 set_role, helptext.ROW["Permissions"]),
            Item("Reachable from", "choice", lambda: reach_text(self.find(name)["reach"]),
                 lambda: self.push(self.reach_page(label, lambda: self.find(name)["reach"],
                                                   lambda r: self.apply("port_reach", "Applying...", name=name,
                                                                        interfaces=r))),
                 helptext.ROW["Reachable from"]),
            Item("Allowed from", "choice", lambda: self.allowed_text(self.find(name)),
                 lambda: self.push(self.allowed_list(label, lambda: list(self.find(name)["allowed"]),
                                                     lambda a: self.apply("allowed_set", name=name, addresses=a))),
                 helptext.ROW["Allowed from"]),
            Item("Remove", "action", run=remove, help=helptext.ROW["Remove"]),
        ]

    @staticmethod
    def allowed_text(p: Optional[Dict[str, Any]]) -> str:
        if not p:
            return ""
        if p["allowed"]:
            return f"{len(p['allowed'])} listed"
        return "Anyone" if p["reach"] else "-"

    def metrics_items(self) -> List[Item]:
        def set_port() -> None:
            def ok(text: str) -> None:
                self.apply("metrics_port", port=int(text))
            self.push(EntryPage("Metrics port", "Port number, 1024 to 65535.", DIGITS, ok,
                                str(self.metrics.get("port") or 9091), maxlen=5))
        return [
            Item("Port", "choice", lambda: str(self.metrics.get("port") or "off"), set_port, "The HTTP port of /metrics."),
            Item("Reachable from", "choice", lambda: reach_text(self.metrics.get("reach", [])),
                 lambda: self.push(self.reach_page("Metrics", lambda: self.metrics.get("reach", []),
                                                   lambda r: self.apply("metrics_reach", "Applying...", interfaces=r))),
                 helptext.ROW["Reachable from"]),
            Item("Allowed from", "choice", lambda: self.allowed_text(self.metrics),
                 lambda: self.push(self.allowed_list("Metrics", lambda: list(self.metrics.get("allowed", [])),
                                                     lambda a: self.apply("metrics_allowed", addresses=a))),
                 helptext.ROW["Allowed from"]),
        ]

    def reach_page(self, label: str, cur: Callable[[], List[str]], save: Callable[[List[str]], Any]) -> ListPage:
        self.load_ifaces()

        def names() -> List[str]:
            have = [i["name"] for i in self.ifaces]
            return have + [n for n in cur() if n not in have]

        def rows() -> List[Tuple[str, str, str]]:
            r = cur()
            out = [("This device only", "Only apps on this Cardputer", "On" if not r else "")]
            by = {i["name"]: i for i in self.ifaces}
            for n in names():
                i = by.get(n)
                sub = ("joined " + i["network"]) if i and i.get("network") else \
                    (("up" if i["up"] else i.get("state") or "down") if i else "not on this device now")
                out.append((n, sub, "Open" if n in r else ""))
            return out

        def ok(idx: int) -> None:
            old = list(cur())
            if idx == 0:
                new: List[str] = []
            else:
                n = names()[idx - 1]
                new = sorted(set(old) ^ {n})
            if new == old:
                return
            opening = [n for n in new if n not in old]
            warn = ("No password: anyone on that network can use this port, unless Allowed from "
                    "lists addresses.") if opening else ""
            q = f"Open {label} on {', '.join(opening)}?" if opening else f"Close {label} on {', '.join(sorted(set(old) - set(new)))}?"
            self.ask(q, lambda: save(new), [f"Now:  {reach_text(old)}", f"New:  {reach_text(new)}"], warn)
        return ListPage(lambda: f"{label}: reachable from", rows, ok, "OK:tick ESC:back")

    def allowed_list(self, label: str, cur: Callable[[], List[str]], save: Callable[[List[str]], Any]) -> ListPage:
        def rows() -> List[Tuple[str, str, str]]:
            out = [(a, "may connect over the network", "") for a in cur()]
            return out + [("Add address", "A computer, or a network like 192.168.1.0/24", "")]

        def add() -> None:
            def ok(text: str) -> None:
                save(cur() + [text])
            self.push(EntryPage("Allow an address", "An address like 192.168.1.20 or a network "
                                "like 192.168.1.0/24.", ADDRESS_CHARS, ok))

        def ok(i: int) -> None:
            if i >= len(cur()):
                add()

        def on_key(code: int, i: int) -> None:
            if code == 32 and i < len(cur()):  # D
                gone = cur()[i]
                self.ask(f"Remove {gone}?", lambda: save([a for a in cur() if a != gone]))
        return ListPage(lambda: f"{label}: allowed from " + ("anyone" if not cur() else f"{len(cur())} listed"),
                        rows, ok, "OK:add D:remove ESC:back", on_key)

    # Statistics and Service --------------------------------------------------------

    def stats_items(self) -> List[Item]:
        def keep() -> None:
            self.push(ValuePage("Keep for", [(d, f"{d} day{'s' if d > 1 else ''}") for d in KEEP_DAYS],
                                self.st.get("keep_days", 7), lambda v: self.apply("stats_keep", days=v),
                                helptext.ROW["Keep for"]))
        return [
            self.switch("Record statistics", "record", "stats_record"),
            Item("Keep for", "choice", lambda: f"{self.st.get('keep_days', 7)} days", keep, helptext.ROW["Keep for"]),
        ]

    def service_items(self) -> List[Item]:
        def restart() -> None:
            self.ask("Restart the node?", lambda: self.apply("node_restart", "Restarting the node..."))

        def cap() -> None:
            self.push(ValuePage("When the Cap is removed", list(CAP_NAMES.items()), self.st.get("cap_policy", "restore"),
                                lambda v: self.apply("cap_policy", value=v), ""))
        return [
            self.switch("Node running", "node_running", "node_running"),
            self.switch("Start at boot", "node_boot", "node_boot"),
            Item("When the Cap is removed", "choice",
                 lambda: CAP_SHORT.get(self.st.get("cap_policy", "restore"), "Turn off"), cap,
                 helptext.ROW["When the Cap is removed"]),
            Item("Restart", "action", run=restart, help=helptext.ROW["Restart"]),
        ]

    def help_items(self) -> List[Item]:
        return [Item(name, "page", run=(lambda name=name: self.push(HelpPage(name, helptext.PAGES[name]))),
                     help="Longer explanation in plain words.") for name in helptext.PAGES]

    # -- drawing ---------------------------------------------------------------

    def draw(self) -> None:
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        page = self.stack[-1]
        SLIDING["on"] = False
        if not page.full:
            d.text((8, 5), getattr(page, "title", "MeshCore") if isinstance(page, RollerPage) else "MeshCore",
                   font=font(17), fill=BLUE)
            self.chips(d)
        hint = ""
        if self.gone:
            d.text((W // 2, 80), "The settings helper is not running", font=font(14), fill=WARN, anchor="mm")
            d.text((W // 2, 104), self.gone[:44], font=font(11), fill=NEAR, anchor="mm")
        else:
            hint = page.draw(self, d)
        self.sliding = SLIDING["on"]
        if self.confirm:
            q, lines, _, warn = self.confirm
            top = 30 if (lines or warn) else 52
            d.rounded_rectangle((10, top, W - 10, 156), 8, fill=(30, 30, 30), outline=BLUE)
            d.text((W // 2, top + 14), fit(d, q, font(15), 290), font=font(15), fill=FG, anchor="mm")
            y = top + 34
            for line in lines:
                d.text((20, y), fit(d, line, font(12), 280), font=font(12), fill=FG, anchor="lm")
                y += 17
            if warn:
                from .ui import wrap
                for wl in wrap(d, warn, font(11), 284)[:2]:
                    d.text((20, y), wl, font=font(11), fill=YELLOW, anchor="lm")
                    y += 14
            d.text((W // 2, 144), "ENTER yes   ESC no", font=font(12), fill=NEAR, anchor="mm")
        elif time.monotonic() < self.message_until:
            self.sliding |= draw_marquee(d, self.message, H - 8, self.message_until - 5,
                                         WARN if self.message_bad else BLUE)
        elif hint.startswith("\x00"):
            d.text((6, H - 8), hint[1:], font=font(11), fill=HINT, anchor="lm")
        elif hint:
            if hint != self.hint_text:
                self.hint_text, self.hint_since = hint, time.monotonic()
            self.sliding |= draw_marquee(d, hint, H - 8, self.hint_since)
        held = time.monotonic() - self.esc_down if self.esc_down is not None else 0.0
        if held >= EXIT_HINT:
            box = (40, 104, W - 40, 146)
            d.rounded_rectangle(box, 8, fill=(30, 30, 30), outline=FG)
            d.text((W // 2, box[1] + 13), f"Hold ESC to return home  {max(0.0, EXIT_HOLD - held):.1f} s",
                   font=font(11), fill=FG, anchor="mm")
            x0, x1, y = box[0] + 12, box[2] - 12, box[1] + 27
            d.rounded_rectangle((x0, y, x1, y + 6), 3, fill=BG)
            d.rounded_rectangle((x0, y, x0 + max(6, (x1 - x0) * min(1.0, held / EXIT_HOLD)), y + 6), 3, fill=BLUE)
        self.screen.show(img)

    def chips(self, d: ImageDraw.ImageDraw) -> None:
        x = W - 8
        for label, on in (("BT", self.st.get("bluetooth")), ("Cap", cap_chip_on(str(self.st.get("cap", "?")))),
                          ("Node", self.st.get("node_running"))):
            x -= int(d.textlength(label, font=font(11)))
            d.text((x, 11), label, font=font(11), fill=FG if on else HINT, anchor="lm")
            x -= 10
            d.ellipse((x, 7, x + 8, 15), fill=GREEN if on else (70, 70, 70))
            x -= 8

    # -- loop ------------------------------------------------------------------

    def on_key(self, code: int) -> None:
        if self.confirm:
            if code in self.OK:
                _, _, then, _ = self.confirm
                self.confirm = None
                then()
            return
        self.stack[-1].key(self, code)

    def snap(self, name: str) -> None:
        self.draw()
        if self.screen.last is not None:
            os.makedirs(SNAP_DIR, exist_ok=True)
            self.screen.last.save(os.path.join(SNAP_DIR, name + ".png"))

    def run(self) -> None:
        last_poll = time.monotonic()
        self.draw()
        while self.running:
            changed = False
            for code, down in self.keys.read(0.1 if (self.esc_down is not None or self.sliding) else 0.25):
                if code == "snap":
                    self.snap(str(down))
                    continue
                if code in SHIFTS:
                    self.shift = bool(down)
                    continue
                if code == ESC:
                    if down:
                        self.esc_down = time.monotonic()
                    else:
                        if self.esc_down is not None and time.monotonic() - self.esc_down < EXIT_HINT:
                            self.back()
                        self.esc_down = None
                    changed = True
                elif down:
                    self.on_key(int(code))
                    changed = True
            if self.esc_down is not None and time.monotonic() - self.esc_down >= EXIT_HOLD:
                break
            if self.esc_down is not None and time.monotonic() - self.esc_down >= EXIT_HINT:
                changed = True
            if self.stack[-1].tick(self):
                changed = True
            if time.monotonic() - last_poll > STATUS_EVERY_S and not isinstance(self.stack[-1], EntryPage):
                last_poll = time.monotonic()
                before = (self.st, self.ports, self.metrics)
                self.refresh()
                changed |= (self.st, self.ports, self.metrics) != before
            if self.message_until and time.monotonic() >= self.message_until:
                self.message_until = 0
                changed = True
            if changed or self.sliding:
                self.draw()
        if isinstance(self.stack[-1], PairPage):
            self.call("pair_close", quiet=True)


def main() -> int:
    screen = Screen()
    keys = Keys()
    client = Client(os.environ.get("MCN_SOCKET", SOCKET_PATH))
    try:
        app = App(client, screen, keys)
        app.run()
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
