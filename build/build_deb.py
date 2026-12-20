#!/usr/bin/env python3
"""Build cardputerzero-meshcore-node_<version>-1_arm64.deb without dpkg (runs on macOS or Linux).

Usage: build_deb.py --node <meshcore-node binary> --proxy <meshcore-proxy binary> --out <dir>

The two binaries are checked against build/binaries.json (sha256) before they go in. The archive
is reproducible: entries sorted, owners root, every timestamp SOURCE_DATE_EPOCH or the commit
date of this repository's HEAD.
"""

import argparse
import gzip
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from meshcore_node import __version__  # noqa: E402

PKG = "cardputerzero-meshcore-node"
LIB = f"usr/lib/{PKG}"
DEPENDS = ("python3 (>= 3.13), python3 (<< 3.14), python3-pil, python3-numpy, python3-yaml, bluez, "
           "gpiod, fonts-noto-color-emoji, nftables, iproute2, libsystemd0, libc6 (>= 2.38), libstdc++6, libgcc-s1")
EXECUTABLE = (f"{LIB}/meshcore-node", f"{LIB}/meshcore-proxy", f"{LIB}/cap-lora-1262",
              f"{LIB}/meshcore-node-start", f"usr/bin/{PKG}")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_date_epoch() -> int:
    if os.environ.get("SOURCE_DATE_EPOCH"):
        return int(os.environ["SOURCE_DATE_EPOCH"])
    return int(subprocess.run(["git", "log", "-1", "--format=%ct"], cwd=ROOT, check=True,
                              capture_output=True, text=True).stdout.strip())


def stage(tree: Path, node: Path, proxy: Path, meta: dict) -> None:
    lib = tree / LIB
    shutil.copytree(ROOT / "meshcore_node", lib / "meshcore_node",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copy(node, lib / "meshcore-node")
    shutil.copy(proxy, lib / "meshcore-proxy")
    shutil.copy(HERE.parent / "packaging" / "cap-lora-1262", lib / "cap-lora-1262")
    shutil.copy(HERE.parent / "packaging" / "meshcore-node-start", lib / "meshcore-node-start")
    (lib / "VENDORED").write_text(
        f"meshcore-node {meta['node']['commit']} sha256 {sha256(node)}\n"
        f"  {meta['node']['source']}\n  {meta['node']['built']}\n"
        f"meshcore-proxy {meta['proxy']['commit']} sha256 {sha256(proxy)}\n"
        f"  {meta['proxy']['source']}\n  {meta['proxy']['built']}\n")
    (tree / "usr/bin").mkdir(parents=True)
    shutil.copy(ROOT / "packaging" / PKG, tree / "usr/bin" / PKG)
    unit = tree / "usr/lib/systemd/system"
    unit.mkdir(parents=True)
    for f in (ROOT / "packaging/systemd").iterdir():
        shutil.copy(f, unit / f.name)
    apps = tree / "usr/share/APPLaunch/applications"
    apps.mkdir(parents=True)
    shutil.copy(ROOT / f"packaging/{PKG}.desktop", apps / f"{PKG}.desktop")
    img = tree / "usr/share/APPLaunch/share/images"
    img.mkdir(parents=True)
    shutil.copy(ROOT / "assets/icon.png", img / f"{PKG}.png")
    defaults = tree / f"usr/share/{PKG}/defaults"
    defaults.mkdir(parents=True)
    shutil.copy(ROOT / "packaging/meshcore.conf.default", defaults / "meshcore.conf")
    shutil.copy(ROOT / "packaging/proxy-config.yaml.default", defaults / "proxy-config.yaml")
    doc = tree / "usr/share/doc" / PKG
    doc.mkdir(parents=True)
    for f in ("README.md", "LICENSE", "NOTICE", "copyright"):
        shutil.copy(ROOT / f, doc / f)
    shutil.copytree(ROOT / "licenses", doc / "licenses")


def _tar(root: Path, mode_fn, mtime: int) -> bytes:
    buf = io.BytesIO()
    entries = sorted(("./" + p.relative_to(root).as_posix(), p) for p in root.rglob("*"))
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=mtime) as gz, \
            tarfile.open(fileobj=gz, mode="w", format=tarfile.GNU_FORMAT) as tar:
        for rel, path in entries:
            info = tar.gettarinfo(str(path), rel)
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            info.mtime = mtime
            info.mode = mode_fn(rel, path)
            if path.is_file():
                with open(path, "rb") as f:
                    tar.addfile(info, f)
            else:
                tar.addfile(info)
    return buf.getvalue()


def data_mode(rel: str, path: Path) -> int:
    if path.is_dir():
        return 0o755
    return 0o755 if rel.lstrip("./") in EXECUTABLE else 0o644


def build(node: Path, proxy: Path, out: Path) -> Path:
    meta = json.loads((HERE / "binaries.json").read_text())
    for name, path in (("node", node), ("proxy", proxy)):
        if sha256(path) != meta[name]["sha256"]:
            sys.exit(f"{path} is not the {name} binary named in build/binaries.json "
                     f"(sha256 {sha256(path)[:16]}...)")
    mtime = source_date_epoch()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        tree = tmp / "data"
        stage(tree, node, proxy, meta)
        size_kb = sum(f.stat().st_size for f in tree.rglob("*") if f.is_file()) // 1024 + 1
        ctrl = tmp / "control"
        ctrl.mkdir()
        (ctrl / "control").write_text(
            f"Package: {PKG}\nVersion: {__version__}-1\nArchitecture: arm64\n"
            f"Maintainer: Hao Liu <noreply@github.com>\nInstalled-Size: {size_kb}\n"
            f"Depends: {DEPENDS}\nConflicts: meshcore-companion\nReplaces: meshcore-companion\n"
            "Section: comm\nPriority: optional\n"
            f"Homepage: https://github.com/TheRealHaoLiu/{PKG}\n"
            "Description: MeshCore node, proxy and settings app for the CardputerZero (Cap LoRa-1262)\n"
            " The MeshCore node (native Linux build) for the Cap LoRa-1262, meshcore-proxy to share it\n"
            " between apps, a statistics recorder, and a launcher tile: the node's status and\n"
            " statistics, its name, radio, TX power and position, Bluetooth pairing, and the TCP\n"
            " ports apps use (this device only, or chosen network interfaces). Settings are in\n"
            " /etc/meshcore, /etc/meshcore-proxy and /etc/cardputerzero-meshcore-node and are never\n"
            " replaced by an upgrade.\n"
            f" Node {meta['node']['commit'][:12]}, meshcore-proxy {meta['proxy']['commit'][:12]}.\n"
            " Not affiliated with or endorsed by the MeshCore project or M5Stack.\n")
        md5 = [f"{hashlib.md5(f.read_bytes()).hexdigest()}  {f.relative_to(tree)}"
               for f in sorted(tree.rglob("*")) if f.is_file()]
        (ctrl / "md5sums").write_text("\n".join(md5) + "\n")
        for script in ("postinst", "prerm", "postrm"):
            shutil.copy(ROOT / "packaging" / script, ctrl / script)
        control_tar = _tar(ctrl, lambda rel, p: 0o755 if p.is_dir() or rel.lstrip("./") in (
            "postinst", "prerm", "postrm") else 0o644, mtime)
        data_tar = _tar(tree, data_mode, mtime)
        out.mkdir(parents=True, exist_ok=True)
        deb = out / f"{PKG}_{__version__}-1_arm64.deb"
        with open(deb, "wb") as f:
            f.write(b"!<arch>\n")
            for name, payload in (("debian-binary", b"2.0\n"), ("control.tar.gz", control_tar),
                                  ("data.tar.gz", data_tar)):
                header = (f"{name + '/':<16}{mtime:<12}0     0     100644  "
                          f"{len(payload):<10}`\n").encode()
                f.write(header + payload + (b"\n" if len(payload) % 2 else b""))
        return deb


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--node", type=Path, required=True)
    ap.add_argument("--proxy", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    print(build(a.node.resolve(), a.proxy.resolve(), a.out.resolve()))
