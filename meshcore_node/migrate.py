"""The 0.2.0 migration: idempotent, run by postinst on every configure.

1. The node's own companion port moves from 5000 to NODE_PORT (5990): ``tcp_port`` in the
   node's settings file and the proxy's ``upstream.address`` change together.
2. The app's own proxy listener (TOOL_LISTENER, 127.0.0.1:5991) is added.
3. 0.1.0's ``allowed.json`` is folded into the app's ``settings.json``.

Existing listeners are kept exactly. A file is copied to ``<name>.pre-0.2.0`` before its first
change (never overwritten, so the copy is the file as it was before 0.2.0). A second run finds
nothing to do and writes nothing. When the files are not what this expects (the node on a port
other than 5000, the proxy pointed elsewhere, or 5990 or 5991 already used by a listener) it
changes nothing and says why: the app then cannot reach the node until an administrator fixes it.

The proxy file is edited as text where it can be (its comments stay), and the result is checked
by parsing it; when the check fails, the file is rewritten from the parsed data instead.
"""

import copy
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import yaml

from . import appsettings, confile, validate
from .atomic import write_atomic
from .config import LEGACY_NODE_PORT, NODE_PORT, TOOL_LISTENER, TOOL_PORT, Paths
from .proxycfg import TOOL_LISTENER_ENTRY, load as load_proxy, save as save_proxy

SUFFIX = ".pre-0.2.0"
NEW_UPSTREAM = f"127.0.0.1:{NODE_PORT}"
OLD_UPSTREAMS = (f"127.0.0.1:{LEGACY_NODE_PORT}", f"localhost:{LEGACY_NODE_PORT}")
NODE_COMMENT = ("# The node's own port, loopback only: the proxy's upstream. Set by "
                "cardputerzero-meshcore-node 0.2.0 (it was 5000).")


def _backup(path: Path) -> None:
    dst = path.with_name(path.name + SUFFIX)
    if not dst.exists():
        shutil.copy2(path, dst)


_ADDRESS = re.compile(r"^(\s+address:\s*)([\"']?)([^\"'\s#]+)([\"']?)(.*)$")
_TOP = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*):")


def _tool_block(indent: str) -> List[str]:
    t = TOOL_LISTENER_ENTRY
    return [f'{indent}- name: "{t["name"]}"     # this app (settings helper, sampler); do not change',
            f'{indent}  role: "{t["role"]}"',
            f'{indent}  bind: "{t["bind"]}"',
            f'{indent}  cursor_group: "{t["cursor_group"]}"',
            f"{indent}  replay_rx_log_on_sync: false",
            f"{indent}  allow_private_key_export: false",
            f"{indent}  allow_factory_reset: false"]


def _edit_text(text: str, set_upstream: bool, add_tool: bool) -> str:
    lines = text.splitlines()
    top = ""
    last_top = ""
    item_indent = None
    for i, line in enumerate(lines):
        m = _TOP.match(line)
        if m:
            top = last_top = m.group(1)
            continue
        if set_upstream and top == "upstream":
            a = _ADDRESS.match(line)
            if a and a.group(3) in OLD_UPSTREAMS:
                lines[i] = f"{a.group(1)}{a.group(2)}{NEW_UPSTREAM}{a.group(4)}{a.group(5)}"
        if top == "listeners" and item_indent is None:
            s = line.lstrip(" ")
            if s.startswith("- "):
                item_indent = line[:len(line) - len(s)]
    if add_tool:
        if last_top != "listeners":
            raise ValueError("listeners is not the last key")
        while lines and not lines[-1].strip():
            lines.pop()
        lines += [""] + _tool_block(item_indent if item_indent is not None else "  ")
    return "\n".join(lines) + "\n"


def _proxy_change(path: Path, set_upstream: bool, add_tool: bool) -> str:
    text = path.read_text()
    data = load_proxy(path)
    want = copy.deepcopy(data)
    if set_upstream:
        want.setdefault("upstream", {})["address"] = NEW_UPSTREAM
    if add_tool:
        want["listeners"].append(dict(TOOL_LISTENER_ENTRY))
    _backup(path)
    try:
        new = _edit_text(text, set_upstream, add_tool)
        if yaml.safe_load(new) != want:
            raise ValueError("the edited text does not parse to the wanted settings")
        write_atomic(path, new)
        return "edited in place (comments kept)"
    except (ValueError, yaml.YAMLError):
        save_proxy(path, want)
        return "rewritten (comments dropped)"


def check(paths: Paths) -> Tuple[Dict[str, bool], List[str]]:
    """What the migration would do, and why it must not (problems)."""
    conf = confile.read(paths.node_conf)
    node_port = conf.get("tcp_port", str(LEGACY_NODE_PORT))
    try:
        data = load_proxy(paths.proxy_conf)
    except validate.Invalid as exc:
        return {}, [f"proxy settings: {exc}"]
    upstream = str((data.get("upstream") or {}).get("address", f"127.0.0.1:{LEGACY_NODE_PORT}"))
    has_tool = any(isinstance(ln, dict) and ln.get("name") == TOOL_LISTENER for ln in data["listeners"])
    todo = {"node_port": node_port != str(NODE_PORT), "upstream": upstream != NEW_UPSTREAM,
            "tool": not has_tool}
    problems = []
    if todo["node_port"] or todo["upstream"]:
        if node_port not in (str(LEGACY_NODE_PORT), str(NODE_PORT)):
            problems.append(f"the node's tcp_port is {node_port}, not {LEGACY_NODE_PORT}")
        if upstream not in OLD_UPSTREAMS + (NEW_UPSTREAM,):
            problems.append(f"the proxy's upstream is {upstream}, not 127.0.0.1:{LEGACY_NODE_PORT}")
    for ln in data["listeners"]:
        if not isinstance(ln, dict) or ln.get("name") == TOOL_LISTENER:
            continue
        _, p = validate.bind_parts(str(ln.get("bind", ":0")))
        if p in (NODE_PORT, TOOL_PORT):
            problems.append(f"listener {ln.get('name')} already uses port {p}")
    m = data.get("metrics") if isinstance(data.get("metrics"), dict) else {}
    if m.get("bind") and validate.bind_parts(str(m["bind"]))[1] in (NODE_PORT, TOOL_PORT):
        problems.append("the metrics port is 5990 or 5991")
    return todo, problems


def migrate(paths: Paths) -> List[str]:
    done: List[str] = []
    allowed = paths.state_dir / "allowed.json"
    if allowed.exists():
        try:
            raw = json.loads(allowed.read_text())
        except ValueError:
            raw = {}
        st = appsettings.load(paths)
        for name, addrs in (raw.items() if isinstance(raw, dict) else []):
            try:
                st["ports"][name] = {"reach": appsettings.access(st, name)["reach"],
                                     "allowed": validate.addresses(addrs)}
            except validate.Invalid:
                continue
        appsettings.save(paths, st)
        allowed.rename(allowed.with_name(allowed.name + SUFFIX))
        done.append("allowed.json folded into settings.json")
    if not paths.proxy_conf.exists() or not paths.node_conf.exists():
        return done
    todo, problems = check(paths)
    if problems:
        raise RuntimeError("not migrated: " + "; ".join(problems))
    if todo.get("upstream") or todo.get("tool"):
        how = _proxy_change(paths.proxy_conf, todo["upstream"], todo["tool"])
        what = ([f"upstream {NEW_UPSTREAM}"] if todo["upstream"] else []) + \
            ([f"listener {TOOL_LISTENER} 127.0.0.1:{TOOL_PORT}"] if todo["tool"] else [])
        done.append(f"{paths.proxy_conf}: {', '.join(what)}; {how}")
    if todo.get("node_port"):
        _backup(paths.node_conf)
        confile._write_key(paths.node_conf, "tcp_port", str(NODE_PORT), NODE_COMMENT)
        done.append(f"{paths.node_conf}: tcp_port = {NODE_PORT}")
    return done


def main(argv: List[str]) -> int:
    paths = Paths()
    if argv and argv[0] == "--check":
        todo, problems = check(paths)
        print(json.dumps({"todo": todo, "problems": problems}))
        return 0
    try:
        for line in migrate(paths):
            print(f"cardputerzero-meshcore-node: {line}")
    except RuntimeError as exc:
        sys.stderr.write(f"cardputerzero-meshcore-node: {exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
