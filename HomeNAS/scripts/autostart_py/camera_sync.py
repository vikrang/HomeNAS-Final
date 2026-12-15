#!/usr/bin/env python3
"""HomeNAS camera sync - keeps the camera list identical on every HomeNAS hub.

Run as a HomeNAS boot script (scripts/autostart_py/camera_sync.py): the hub
starts it together with the hub and writes its output to
data/logs/camera_sync.log. It can also be run by hand:

    python camera_sync.py                   keep syncing (normal mode)
    python camera_sync.py --once            one pass, print what happened
    python camera_sync.py --no-scan --peer 192.168.1.18

How it works
------------
Each hub stores its cameras in data/cameras.json. This agent compares that
file with the other hubs it finds on the home LAN (port 8090, plus any hosts
listed in data/camera_sync.txt) through GET/POST /api/cameras/sync. When two
copies differ, the one edited last (file modification time) wins and is copied
to the other hub; equal timestamps are settled with a stable content hash so
every hub makes the same choice. The receiving hub backs up its old list to
data/cameras.json.bak before overwriting, and its running hub serves the new
list on the next request - no restart needed.

The hub only answers /api/cameras/sync for LAN / Tailscale / loopback callers;
the public API (/api/cameras) keeps hiding camera passwords.
"""

import argparse
import hashlib
import ipaddress
import json
import os
import shutil
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve()
if HERE.parent.name == "autostart_py" and (HERE.parents[2] / "hub" / "hub.py").is_file():
    ROOT = HERE.parents[2]
else:
    ROOT = Path.cwd()

DATA_DIR = ROOT / "data"
CAMERAS_FILE = DATA_DIR / "cameras.json"
BACKUP_FILE = DATA_DIR / "cameras.json.bak"
PEERS_FILE = DATA_DIR / "camera_sync.txt"
TMP_FILE = DATA_DIR / "cameras.sync.tmp"

CAMERA_DEFAULTS = {
    "snapshot_path": "/cgi-bin/snapshot.cgi",
    "mjpeg_path": "/cgi-bin/mjpg/video.cgi",
    "rtsp_path": "/cam/realmonitor",
    "rtsp_port": 554,
}


def configure(root):
    """Point the module at another HomeNAS folder (used by --root and tests)."""
    global ROOT, DATA_DIR, CAMERAS_FILE, BACKUP_FILE, PEERS_FILE, TMP_FILE
    ROOT = Path(root).resolve()
    DATA_DIR = ROOT / "data"
    CAMERAS_FILE = DATA_DIR / "cameras.json"
    BACKUP_FILE = DATA_DIR / "cameras.json.bak"
    PEERS_FILE = DATA_DIR / "camera_sync.txt"
    TMP_FILE = DATA_DIR / "cameras.sync.tmp"


# ---------------------------------------------------------------- camera data

def norm_cam(raw, idx=0):
    """Same normalisation the hub applies (hub.camera_norm)."""
    if not isinstance(raw, dict):
        return None
    host = str(raw.get("host") or "").strip()
    if not host:
        return None
    try:
        port = int(raw.get("port") or 80)
    except (TypeError, ValueError):
        port = 80
    try:
        channel = max(1, int(raw.get("channel") or 1))
    except (TypeError, ValueError):
        channel = 1
    subtype = 1 if str(raw.get("subtype") or "1") == "1" else 0
    try:
        rtsp_port = int(raw.get("rtsp_port") or CAMERA_DEFAULTS["rtsp_port"])
    except (TypeError, ValueError):
        rtsp_port = CAMERA_DEFAULTS["rtsp_port"]
    name = str(raw.get("name") or "").strip() or "Camera %d" % (idx + 1)
    return {
        "id": str(raw.get("id") or "").strip() or "cam%d" % (idx + 1),
        "name": name,
        "host": host,
        "port": max(1, min(65535, port)),
        "user": str(raw.get("user") or ""),
        "password": str(raw.get("password") or ""),
        "channel": channel,
        "subtype": subtype,
        "snapshot_path": str(raw.get("snapshot_path") or CAMERA_DEFAULTS["snapshot_path"]),
        "mjpeg_path": str(raw.get("mjpeg_path") or CAMERA_DEFAULTS["mjpeg_path"]),
        "rtsp_path": str(raw.get("rtsp_path") or CAMERA_DEFAULTS["rtsp_path"]),
        "rtsp_port": max(1, min(65535, rtsp_port)),
    }


def norm_list(items):
    out = []
    for idx, item in enumerate(items if isinstance(items, list) else []):
        cam = norm_cam(item, idx)
        if cam:
            out.append(cam)
    return out


def canon(cams):
    return json.dumps(cams, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(cams):
    return hashlib.sha1(canon(cams).encode("utf-8")).hexdigest()


def read_local():
    """Return {exists, updated (ms), cameras} for the local cameras.json."""
    try:
        st = CAMERAS_FILE.stat()
        raw = json.loads(CAMERAS_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        return {"exists": False, "updated": 0, "cameras": []}
    items = raw.get("cameras") if isinstance(raw, dict) else raw
    return {"exists": True, "updated": int(st.st_mtime * 1000),
            "cameras": norm_list(items)}


def write_local(cams, updated):
    """Replace the local list, keeping the original edit time, with a backup."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if CAMERAS_FILE.is_file():
        try:
            shutil.copy2(CAMERAS_FILE, BACKUP_FILE)
        except OSError:
            pass
    TMP_FILE.write_text(json.dumps({"cameras": cams}, indent=2), "utf-8")
    os.replace(TMP_FILE, CAMERAS_FILE)
    try:
        ts = min(float(updated or 0) / 1000.0, time.time())
        if ts > 0:
            os.utime(CAMERAS_FILE, (ts, ts))
    except (OSError, TypeError, ValueError):
        pass


# ---------------------------------------------------------------- hub client

def peer_url(host, port, path):
    if ":" in host:
        host, port = host.rsplit(":", 1)
        port = int(port)
    return "http://%s:%d%s" % (host, int(port), path)


def split_spec(spec, default_port):
    spec = str(spec or "").strip()
    if spec.startswith("http://"):
        spec = spec[len("http://"):]
    spec = spec.split("/", 1)[0]
    host, port = spec, int(default_port)
    if ":" in spec:
        h, p = spec.rsplit(":", 1)
        if p.isdigit():
            host, port = h, int(p)
    return host, port


def hub_get(host, port, timeout=3.0):
    req = urllib.request.Request(peer_url(host, port, "/api/cameras/sync"),
                                 headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8", "replace"))
    if not isinstance(data, dict) or not data.get("ok") or not isinstance(data.get("cameras"), list):
        raise ValueError("unexpected reply from %s" % host)
    return {"updated": int(data.get("updated") or 0), "cameras": norm_list(data["cameras"])}


def hub_post(host, port, cams, updated, timeout=5.0):
    body = json.dumps({"cameras": cams, "updated": updated}).encode("utf-8")
    req = urllib.request.Request(peer_url(host, port, "/api/cameras/sync"), data=body,
                                 headers={"Content-Type": "application/json",
                                          "Accept": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8", "replace"))
    if not isinstance(data, dict) or not data.get("ok"):
        raise ValueError("hub %s refused the list" % host)
    return data


def read_peer_list():
    """Hosts listed in data/camera_sync.txt (one per line or space separated)."""
    hosts = []
    try:
        text = PEERS_FILE.read_text("utf-8")
    except OSError:
        return hosts
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            hosts.extend(line.replace(",", " ").split())
    return hosts


# ---------------------------------------------------------------- LAN scan

def local_ipv4():
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    for target in ("10.255.255.255", "192.168.1.1"):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.2)
            s.connect((target, 9))
            ips.add(s.getsockname()[0])
            s.close()
        except OSError:
            pass
    out = []
    shared = ipaddress.ip_network("100.64.0.0/10")
    for ip in ips:
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if a.is_loopback or a.is_link_local or not a.is_private or a in shared:
            continue
        out.append(ip)
    return sorted(set(out))


def discover(port, timeout=0.5, max_workers=64):
    """Find other HomeNAS hubs on the local /24 subnets of this PC."""
    mine = set(local_ipv4())
    bases = []
    for ip in mine:
        base = ".".join(ip.split(".")[:3]) + "."
        if base not in bases:
            bases.append(base)
    targets = [b + str(i) for b in bases for i in range(1, 255) if (b + str(i)) not in mine]
    if not targets:
        return []
    from concurrent.futures import ThreadPoolExecutor

    def probe(ip):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            if s.connect_ex((ip, port)) == 0:
                return ip
        except OSError:
            pass
        finally:
            try:
                s.close()
            except OSError:
                pass
        return None

    found = []
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        for ip in ex.map(probe, targets):
            if ip and ip not in found:
                found.append(ip)
    found.sort(key=lambda s: tuple(int(x) for x in s.split(".")))
    return found


# ---------------------------------------------------------------- sync logic

def same(a, b):
    return canon(a) == canon(b)


def peer_wins(local, peer):
    if peer["updated"] != local["updated"]:
        return peer["updated"] > local["updated"]
    return digest(peer["cameras"]) > digest(local["cameras"])


def pass_once(peers, port=8090, log=print, timeout=2.5):
    """One sweep over the peers. Returns how many hubs were updated."""
    changed = 0
    for spec in peers:
        host, p = split_spec(spec, port)
        if not host:
            continue
        try:
            peer = hub_get(host, p, timeout=timeout)
        except Exception:
            continue
        local = read_local()
        if same(local["cameras"], peer["cameras"]):
            continue
        if not local["exists"] or peer_wins(local, peer):
            write_local(peer["cameras"], peer["updated"])
            log("pulled %d camera(s) from %s (updated %d)" % (
                len(peer["cameras"]), host, peer["updated"]))
            changed += 1
        else:
            try:
                hub_post(host, p, local["cameras"], local["updated"], timeout=max(timeout, 5.0))
                log("pushed %d camera(s) to %s (updated %d)" % (
                    len(local["cameras"]), host, local["updated"]))
                changed += 1
            except Exception as exc:
                log("push to %s failed: %s" % (host, exc))
    return changed


def main(argv=None):
    ap = argparse.ArgumentParser(description="HomeNAS camera list sync")
    ap.add_argument("--root", default=str(ROOT), help="HomeNAS folder (default: auto)")
    ap.add_argument("--port", type=int, default=8090, help="hub port (default 8090)")
    ap.add_argument("--peer", action="append", default=[],
                    help="extra hub host or host:port (repeatable)")
    ap.add_argument("--once", action="store_true", help="one sync pass, then exit")
    ap.add_argument("--no-scan", action="store_true", help="do not scan the LAN")
    ap.add_argument("--interval", type=float, default=8.0, help="seconds between passes")
    ap.add_argument("--scan-interval", type=float, default=300.0,
                    help="seconds between LAN scans")
    args = ap.parse_args(argv)
    configure(args.root)
    log = lambda msg: print("%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg), flush=True)

    discovered = []
    disc_lock = threading.Lock()

    def peers_now():
        with disc_lock:
            found = list(discovered)
        out = []
        for spec in list(args.peer) + read_peer_list() + found:
            if spec not in out:
                out.append(spec)
        return out

    if args.once:
        if not args.no_scan:
            with disc_lock:
                discovered.extend(discover(args.port))
        peers = peers_now()
        n = pass_once(peers, args.port, log=log, timeout=4.0)
        log("sync pass done: %d change(s), %d peer(s) checked" % (n, len(peers)))
        return 0

    log("camera sync started (root=%s port=%d pid=%d)" % (ROOT, args.port, os.getpid()))

    if not args.no_scan:
        def discover_loop():
            while True:
                try:
                    found = discover(args.port)
                    with disc_lock:
                        old = set(discovered)
                        discovered[:] = found
                    if set(found) != old:
                        log("hubs on LAN: %s" % (", ".join(found) or "none"))
                except Exception as exc:
                    log("LAN scan failed: %s" % exc)
                time.sleep(max(30.0, args.scan_interval))
        threading.Thread(target=discover_loop, daemon=True).start()

    while True:
        try:
            pass_once(peers_now(), args.port, log=log)
        except Exception as exc:
            log("sync error: %s" % exc)
        time.sleep(max(2.0, args.interval))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
