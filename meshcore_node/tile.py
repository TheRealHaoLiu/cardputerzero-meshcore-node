"""The launcher tile: MeshCore node settings. Talks only to the helper's socket.

Keys: F/X or up/down move, ENTER goes in or sets, ESC goes back one level (and leaves the app at
the top), H explains the row, holding ESC three seconds leaves from anywhere.
"""

import os
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw

from . import helptext
from .client import Client, HelperError, HelperGone
from .config import PAIR_SECONDS, ROLES, SOCKET_PATH
from .screen import H, W, Keys, Screen, font
from .ui import (BG, BLUE, FG, HINT, NEAR, WARN, EntryPage, HelpPage, InfoPage, Item, ListPage,
                 Page, RollerPage, ValuePage, clean, draw_marquee)

ESC, ENTER, KPENTER, UP, DOWN, K_F, K_X, K_H, K_BACKSPACE = 1, 28, 96, 103, 108, 33, 45, 35, 14
SHIFTS = (42, 54)
EXIT_HOLD, EXIT_HINT = 3.0, 0.5
STATUS_EVERY_S = 3.0
DIGIT_KEYS = {2: "1", 3: "2", 4: "3", 5: "4", 6: "5", 7: "6", 8: "7", 9: "8", 10: "9", 11: "0"}
CHAR_KEYS = {**DIGIT_KEYS, 30: "a", 48: "b", 46: "c", 32: "d", 18: "e", 33: "f", 52: ".", 53: "/"}
DIGITS = "0123456789"
ADDRESS_CHARS = "0123456789abcdef./:"
SNAP_DIR = os.environ.get("MCN_SNAP_DIR", ".")
PAIRING_NAMES = {"passkey": "Code", "justworks": "Button"}


class PairPage(Page):
    """The pairing window: a code in big digits (code method), or a plain instruction."""

    title = "Pair new phone"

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


class App:
    UP, DOWN, OK = (UP, K_F), (DOWN, K_X), (ENTER, KPENTER)
    K_HELP, K_BACKSPACE = K_H, K_BACKSPACE

    def __init__(self, client: Client, screen: Screen, keys: Keys) -> None:
        self.c, self.screen, self.keys = client, screen, keys
        self.st: Dict[str, Any] = {}
        self.ports: List[Dict[str, Any]] = []
        self.node: Dict[str, Any] = {}
        self.gone = ""
        self.message, self.message_until, self.message_bad = "", 0.0, False
        self.confirm: Optional[Tuple[str, Callable[[], None]]] = None
        self.esc_down: Optional[float] = None
        self.shift = False
        self.running = True
        self.sliding = False
        self.hint_text, self.hint_since = "", 0.0
        self.stack: List[Page] = []
        self.refresh()
        self.stack.append(self.top())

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
            self.ports = res["ports"]

    def say(self, text: str, seconds: float = 3, bad: bool = False) -> None:
        self.message, self.message_until, self.message_bad = text, time.monotonic() + seconds, bad

    def ask(self, question: str, then: Callable[[], None]) -> None:
        self.confirm = (question, then)

    def apply(self, cmd: str, note: str = "", **args: Any) -> bool:
        if note:
            self.say(note, 6)
            self.draw()
        ok = self.call(cmd, **args) is not None
        self.refresh()
        if ok and note:
            self.message_until = 0
        return ok

    def char_for(self, code: int) -> str:
        if code == 39:  # the key with ; and :
            return ":" if self.shift else ""
        return CHAR_KEYS.get(code, "")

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

    # -- the menu tree ---------------------------------------------------------

    def top(self) -> RollerPage:
        cats = ["Node", "Phone app", "Shared access", "Help"]
        builders = [self.node_items, self.phone_items, self.access_items, self.help_items]
        helps = ["The MeshCore radio program on this device.",
                 "Connect the MeshCore phone app over Bluetooth.",
                 "Let several apps use the node at once.",
                 "What every setting does, in plain words."]
        items = []
        for i, name in enumerate(cats):
            def go(i=i, name=name) -> None:
                self.push(RollerPage(builders[i], side=(cats, i)))
            items.append(Item(name, "page", run=go, help=helps[i]))
        return RollerPage(lambda: items)

    def switch(self, label: str, key: str, cmd: str, help: str, note: str = "") -> Item:
        def flip() -> None:
            self.apply(cmd, note, value=not self.st.get(key))
        return Item(label, "switch", lambda: bool(self.st.get(key)), flip, helptext.ROW[label])

    def node_items(self) -> List[Item]:
        def restart() -> None:
            self.ask("Restart the node?", lambda: self.apply("node_restart", "Restarting the node..."))

        def status() -> None:
            self.node = {}
            self.push(InfoPage("Node status", self.status_lines, self.load_node_info))
        return [
            self.switch("Running", "node_running", "node_running", ""),
            self.switch("Start at boot", "node_boot", "node_boot", ""),
            Item("Restart", "action", run=restart, help=helptext.ROW["Restart"]),
            Item("Status", "page", run=status, help=helptext.ROW["Status"]),
        ]

    def load_node_info(self) -> None:
        self.refresh()
        res = self.call("node_info", quiet=True)
        if res is not None:
            self.node = res

    def status_lines(self) -> List[Tuple[str, str]]:
        n = self.node
        name = clean(str(n.get("name", ""))) or ("..." if not n else "not known")
        phones = n.get("connected") or []
        return [("Node", "Running" if self.st.get("node_running") else "Stopped"),
                ("Name", name),
                ("Contacts", str(n["contacts"]) if "contacts" in n else ("..." if not n else "?")),
                ("Phone app", ", ".join(phones) if phones else "no phone connected"),
                ("Shared access", ("Running, %d port(s)" % len(self.ports))
                 if self.st.get("proxy_running") else "Stopped")]

    def phone_items(self) -> List[Item]:
        def pair() -> None:
            if not self.st.get("node_running"):
                self.say("Turn on Running first (Node).", 4, bad=True)
            elif not self.st.get("bluetooth"):
                self.say("Turn on Use Bluetooth first.", 4, bad=True)
            elif self.call("pair_open") is not None:
                self.push(PairPage())

        def method() -> None:
            def set_method(v: str) -> None:
                self.apply("pairing_method", "Applying... (the node restarts)", value=v)
            self.push(ValuePage("Pairing method", [("passkey", "Code on screen"),
                                                   ("justworks", "Pair button")],
                                self.st.get("pairing_method"), set_method,
                                helptext.ROW["Pairing method"]))
        return [
            self.switch("Use Bluetooth", "bluetooth", "bluetooth", "", "Applying... (the node restarts)"),
            Item("Pair new phone", "page", run=pair, help=helptext.ROW["Pair new phone"]),
            Item("Pairing method", "choice", lambda: PAIRING_NAMES.get(self.st.get("pairing_method"), "?"),
                 method, helptext.ROW["Pairing method"]),
        ]

    def access_items(self) -> List[Item]:
        def ports_page() -> None:
            self.push(self.ports_list())
        return [
            self.switch("Enabled", "proxy_running", "proxy_running", ""),
            Item("Access ports", "page", lambda: str(len(self.ports)), ports_page,
                 helptext.ROW["Access ports"]),
            Item("Add port", "action", run=self.add_port, help=helptext.ROW["Add port"]),
        ]

    def help_items(self) -> List[Item]:
        return [Item(name, "page", run=(lambda name=name: self.push(HelpPage(name, helptext.PAGES[name]))),
                     help="Longer explanation in plain words.") for name in helptext.PAGES]

    @staticmethod
    def port_sub(p: Dict[str, Any]) -> str:
        who = "Local only" if p["local_only"] else ("%d allowed" % len(p["allowed"]) if p["allowed"] else "Anyone")
        return f"Port {p['port']}  ·  {helptext.ROLE_NAMES.get(p['role'], p['role'])}  ·  {who}"

    def ports_list(self) -> ListPage:
        def rows() -> List[Tuple[str, str, str]]:
            out = [(p["name"], self.port_sub(p), "") for p in self.ports]
            return out + [("Add port", "A new door into the node", "")]

        def ok(i: int) -> None:
            if i < len(self.ports):
                self.push(RollerPage(lambda n=self.ports[i]["name"]: self.port_items(n),
                                     side=([self.ports[i]["name"]], 0)))
            else:
                self.add_port()

        def on_key(code: int, i: int) -> None:
            if code == 32 and i < len(self.ports):  # D
                name = self.ports[i]["name"]
                self.ask(f"Remove {name}?", lambda: self.remove_port(name))
        return ListPage(lambda: "Access ports: %d" % len(self.ports), rows, ok,
                        "OK:open D:remove ESC:back", on_key)

    def find(self, name: str) -> Optional[Dict[str, Any]]:
        return next((p for p in self.ports if p["name"] == name), None)

    def add_port(self) -> None:
        def made(text: str) -> None:
            res = self.call("port_add", port=int(text))
            self.refresh()
            if res is not None:
                self.push(RollerPage(lambda n=res["name"]: self.port_items(n), side=([res["name"]], 0)))
        self.push(EntryPage("New access port", "Port number, 1024 to 65535. It starts read only and "
                            "local only.", DIGITS, made, maxlen=5))

    def remove_port(self, name: str) -> None:
        if self.call("port_remove", name=name) is not None:
            self.refresh()
            while len(self.stack) > 1 and isinstance(self.stack[-1], RollerPage) \
                    and self.stack[-1].side is not None and self.stack[-1].side[0] == [name]:
                self.stack.pop()  # leave the removed port's own page

    def port_items(self, name: str) -> List[Item]:
        p = self.find(name)
        if p is None:
            return [Item("(removed)", "info")]

        def set_port() -> None:
            def ok(text: str) -> None:
                self.apply("port_update", name=name, port=int(text))
            self.push(EntryPage("Port", "Port number, 1024 to 65535.", DIGITS, ok,
                                str(self.find(name)["port"]), maxlen=5))

        def set_role() -> None:
            def ok(v: str) -> None:
                self.apply("port_update", name=name, role=v)
            self.push(ValuePage("Permissions", [(r, helptext.ROLE_NAMES[r]) for r in ROLES],
                                self.find(name)["role"], ok,
                                "Read only, Chat, Manage contacts, Full control."))

        def allowed() -> None:
            self.push(self.allowed_list(name))

        def remove() -> None:
            self.ask(f"Remove {name}?", lambda: self.remove_port(name))
        n_allowed = len(p["allowed"])
        return [
            Item("Port", "choice", lambda: str(self.find(name)["port"]), set_port, helptext.ROW["Port"]),
            Item("Permissions", "choice", lambda: helptext.ROLE_NAMES.get(self.find(name)["role"], "?"),
                 set_role, helptext.ROW["Permissions"]),
            Item("Allowed from", "page", lambda: "%d addresses" % n_allowed if n_allowed else "Anyone",
                 allowed, helptext.ROW["Allowed from"]),
            Item("Reachable from", "info", lambda: "", None, helptext.ROW["Reachable from"]),
            Item("Remove", "action", run=remove, help=helptext.ROW["Remove"]),
        ]

    def allowed_list(self, name: str) -> ListPage:
        def cur() -> List[str]:
            p = self.find(name)
            return list(p["allowed"]) if p else []

        def rows() -> List[Tuple[str, str, str]]:
            out = [(a, "may connect", "") for a in cur()]
            return out + [("Add address", "A computer, or a network like 192.168.1.0/24", "")]

        def add() -> None:
            def ok(text: str) -> None:
                self.apply("allowed_set", name=name, addresses=cur() + [text])
            self.push(EntryPage("Allow an address", "An address like 192.168.1.20 or a network "
                                "like 192.168.1.0/24.", ADDRESS_CHARS, ok))

        def ok(i: int) -> None:
            if i >= len(cur()):
                add()

        def on_key(code: int, i: int) -> None:
            if code == 32 and i < len(cur()):
                gone = cur()[i]
                self.ask(f"Remove {gone}?", lambda: self.apply(
                    "allowed_set", name=name, addresses=[a for a in cur() if a != gone]))
        return ListPage(lambda: "Allowed from: " + ("Anyone" if not cur() else "%d listed" % len(cur())),
                        rows, ok, "OK:add D:remove ESC:back", on_key)

    # -- drawing ---------------------------------------------------------------

    def draw(self) -> None:
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        page = self.stack[-1]
        d.text((8, 5), "MeshCore", font=font(17), fill=BLUE)
        self.chips(d)
        hint = ""
        if self.gone:
            d.text((W // 2, 80), "The settings helper is not running", font=font(14), fill=WARN, anchor="mm")
            d.text((W // 2, 104), self.gone[:44], font=font(11), fill=NEAR, anchor="mm")
        else:
            hint = page.draw(self, d)
        self.sliding = False
        if self.confirm:
            d.rounded_rectangle((20, 52, W - 20, 122), 8, fill=(30, 30, 30), outline=BLUE)
            d.text((W // 2, 74), self.confirm[0], font=font(15), fill=FG, anchor="mm")
            d.text((W // 2, 104), "ENTER yes   ESC no", font=font(12), fill=NEAR, anchor="mm")
        elif time.monotonic() < self.message_until:
            self.sliding = draw_marquee(d, self.message, H - 8, self.message_until - 5,
                                        WARN if self.message_bad else BLUE)
        elif hint.startswith("\x00"):
            d.text((6, H - 8), hint[1:], font=font(11), fill=HINT, anchor="lm")
        elif hint:
            if hint != self.hint_text:
                self.hint_text, self.hint_since = hint, time.monotonic()
            self.sliding = draw_marquee(d, hint, H - 8, self.hint_since)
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
        for label, on in (("BT", self.st.get("bluetooth")), ("Proxy", self.st.get("proxy_running")),
                          ("Node", self.st.get("node_running"))):
            x -= int(d.textlength(label, font=font(11)))
            d.text((x, 11), label, font=font(11), fill=FG if on else HINT, anchor="lm")
            x -= 10
            d.ellipse((x, 7, x + 8, 15), fill=(40, 200, 90) if on else (70, 70, 70))
            x -= 8

    # -- loop ------------------------------------------------------------------

    def on_key(self, code: int) -> None:
        if self.confirm:
            if code in self.OK:
                _, then = self.confirm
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
            if time.monotonic() - last_poll > STATUS_EVERY_S and not isinstance(self.stack[-1], (EntryPage,)):
                last_poll = time.monotonic()
                before = (self.st, self.ports)
                self.refresh()
                changed |= (self.st, self.ports) != before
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
