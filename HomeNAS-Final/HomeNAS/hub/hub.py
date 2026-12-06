#!/usr/bin/env python3
"""HomeNAS Hub - cross-platform dashboard and control plane.

Stdlib only. Runs on Windows and Linux.
  hub.py                 serve the dashboard on :8090
  hub.py --init          create folders, config, password, sources, devices
  hub.py --build-config  regenerate config/config.yaml from sources.txt
  hub.py --ensure-engine start the file engine if it is not running
  hub.py --restart-engine
"""

import argparse
import ctypes
import glob
import json
import mimetypes
import os
import platform
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = "2.1"
ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
DATA = ROOT / "data"
WEB = Path(__file__).resolve().parent / "web"
APK = ROOT / "apps" / "HomeWOL.apk"
IS_WIN = os.name == "nt"
HUB_PORT = 8090


# ---------------------------------------------------------------- helpers

def log(message):
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        with open(DATA / "hub.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + message + "\n")
    except Exception:
        pass


def host_name():
    if IS_WIN:
        return os.environ.get("COMPUTERNAME") or platform.node()
    return platform.node()


def read_text(path, default=""):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except Exception:
        return default


def write_text(path, text):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8", newline="")


def engine_port():
    m = re.search(r"^\s*port:\s*(\d+)", read_text(CONFIG / "config.yaml"), re.M)
    if m:
        return int(m.group(1))
    return 8080


def port_open(port, host="127.0.0.1", timeout=0.3):
    try:
        with socket.create_connection((host, port), timeout):
            return True
    except OSError:
        return False


def norm_path(p):
    p = (p or "").strip().strip('"').strip("'")
    p = os.path.expanduser(p)
    if IS_WIN:
        p = p.replace("/", "\\")
        if re.match(r"^[A-Za-z]:$", p):
            p += "\\"
    if not os.path.isabs(p):
        p = str(ROOT / p)
    return os.path.normpath(p)


def same_path(a, b):
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except Exception:
        return os.path.normcase(a) == os.path.normcase(b)


def display_name(path):
    if re.match(r"^[A-Za-z]:[\\/]?$", path):
        return "Disk " + path[0].upper()
    return os.path.basename(path.rstrip("\\/")) or path


# ---------------------------------------------------------------- provisioning

PASSWORD_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"


def default_sources():
    lines = ["Shared Drop | Shares"]
    if IS_WIN:
        try:
            mask = ctypes.windll.kernel32.GetLogicalDrives()
            for i in range(26):
                if not mask & (1 << i):
                    continue
                letter = chr(65 + i)
                if letter == "C":
                    continue
                if ctypes.windll.kernel32.GetDriveTypeW(letter + ":\\") == 3:
                    lines.append("Disk %s | %s:\\" % (letter, letter))
        except Exception:
            pass
    else:
        extra = []
        for base in ["/media/*/*", "/mnt/*"]:
            for path in sorted(glob.glob(base)):
                try:
                    if os.path.isdir(path) and not str(Path(path).resolve()).startswith(str(ROOT)):
                        extra.append(path)
                except Exception:
                    pass
        for path in extra[:8]:
            lines.append("%s | %s" % (display_name(path), path))
    return lines


def local_mac():
    mac_re = r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$"
    if IS_WIN:
        try:
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command",
                 "(Get-NetAdapter -Physical | Where-Object Status -eq 'Up' | "
                 "Sort-Object ifIndex | Select-Object -First 1).MacAddress"],
                stderr=subprocess.DEVNULL, timeout=8,
                creationflags=0x08000000).decode("ascii", "ignore").strip()
            if re.match(mac_re, out):
                return out.replace(":", "-").upper()
        except Exception:
            pass
    else:
        for iface in sorted(glob.glob("/sys/class/net/*/address")):
            if "/lo/" in iface:
                continue
            try:
                mac = Path(iface).read_text().strip()
            except Exception:
                continue
            if re.match(mac_re, mac) and mac != "00:00:00:00:00:00":
                return mac.upper().replace(":", "-")
    try:
        import uuid
        n = uuid.getnode()
        if (n >> 40) % 2:
            return None
        return "-".join("%02X" % ((n >> s) & 0xFF) for s in range(40, -1, -8))
    except Exception:
        return None


def ensure_files():
    for d in ("config", "data", "Shares", "bin", "apps"):
        (ROOT / d).mkdir(parents=True, exist_ok=True)

    port_file = CONFIG / "port.txt"
    if not port_file.exists():
        write_text(port_file, "8080")

    pw_file = CONFIG / "admin-password.txt"
    if not pw_file.exists():
        import random
        pw = "".join(random.SystemRandom().choice(PASSWORD_CHARS) for _ in range(16))
        write_text(pw_file, pw)

    src_file = CONFIG / "sources.txt"
    if not src_file.exists():
        body = ["# One line per source:  Display Name | Path",
                "# Whole drives or folders. Changes apply from the dashboard.",
                ""] + default_sources() + [""]
        write_text(src_file, "\n".join(body))

    dev_file = ROOT / "devices.ini"
    if not dev_file.exists():
        write_text(dev_file, "# Wake-on-LAN targets:  name=MAC\n")
    text = read_text(dev_file)
    host = host_name()
    if host and (host + "=") not in text:
        mac = local_mac()
        if mac:
            with open(dev_file, "a", encoding="utf-8") as f:
                f.write(host + "=" + mac + "\n")


def build_config():
    ensure_files()
    port = read_text(CONFIG / "port.txt").strip() or "8080"
    if not port.isdigit():
        port = "8080"
    password = read_text(CONFIG / "admin-password.txt").strip()

    def yaml(v):
        return "'" + str(v).replace("'", "''") + "'"

    sources = []
    for raw in read_text(CONFIG / "sources.txt").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "|" in line:
            name, path = [x.strip() for x in line.split("|", 1)]
        else:
            name, path = "", line
        if not path:
            continue
        path = norm_path(path)
        sources.append((name or display_name(path), path))

    if not sources:
        sources.append(("Shared Drop", str(ROOT / "Shares")))

    db = str(DATA / "filebrowser.sqlite").replace("\\", "/")
    cache = str(DATA / "cache").replace("\\", "/")

    out = ["# Generated by HomeNAS. Change sources in config/sources.txt.",
           "http:", "  port: " + port, "server:",
           "  cacheDir: " + yaml(cache),
           "  cacheDirCleanup: true",
           "  database:",
           "    path: " + yaml(db),
           "  sources:"]
    for name, path in sources:
        out += ["    - name: " + yaml(name),
                "      path: " + yaml(path.replace("\\", "/")),
                "      config:",
                "        defaultEnabled: true",
                "        defaultPermissions:",
                "          configured: true",
                "          view: true",
                "          download: true",
                "          modify: true",
                "          create: true",
                "          delete: true"]
    out += ["auth:", "  tokenExpirationHours: 24", "  methods:", "    password:",
            "      enabled: true",
            "      adminUsername: " + yaml("admin"),
            "      adminPassword: " + yaml(password), ""]
    write_text(CONFIG / "config.yaml", "\n".join(out))
    write_access_info(port, password)
    return len(sources), int(port)


def write_access_info(port, password):
    host = host_name()
    urls = ["http://localhost:%s" % port]
    for ip in local_ips():
        urls.append("http://%s:%s" % (ip, port))
    lines = ["HomeNAS access info", "==================",
             "Computer : " + host, "Dashboard: http://localhost:%d" % HUB_PORT,
             "Login    : admin", "Password : " + password, "",
             "File manager from this PC:"]
    lines += ["  " + urls[0], "", "From phones / tablets / laptops on the same network:"]
    lines += ["  " + u for u in urls[1:]]
    lines += ["", "The dashboard opens storage, wake and phone tools.",
              "The password lives in config/admin-password.txt (applied at every start)."]
    write_text(ROOT / "access-info.txt", "\r\n".join(lines))


# ---------------------------------------------------------------- engine

def engine_binary():
    if IS_WIN:
        return ROOT / "bin" / "filebrowser.exe"
    machine = platform.machine().lower()
    arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64",
            "arm64": "arm64", "armv7l": "armv7", "armv6l": "armv6"}.get(machine, "amd64")
    candidates = [ROOT / "bin" / ("filebrowser-linux-" + arch),
                  ROOT / "bin" / ("linux-%s-filebrowser" % arch),
                  ROOT / "bin" / "filebrowser"]
    for c in candidates:
        if c.exists():
            return c
    return candidates[0]


def _popen_kwargs():
    if IS_WIN:
        return {"creationflags": 0x00000008 | 0x08000000}  # DETACHED | NO_WINDOW
    return {"start_new_session": True}


def start_engine(wait=True):
    if port_open(engine_port()):
        return True, "already running"
    binary = engine_binary()
    if not binary.exists():
        return False, "file engine binary missing: %s" % binary.name
    if not IS_WIN:
        try:
            os.chmod(binary, 0o755)
        except Exception:
            pass
    build_config()
    log_path = open(DATA / "server.out.log", "ab")
    err_path = open(DATA / "server.err.log", "ab")
    try:
        p = subprocess.Popen([str(binary), "-c", str(CONFIG / "config.yaml")],
                             cwd=str(ROOT), stdout=log_path, stderr=err_path,
                             stdin=subprocess.DEVNULL, **_popen_kwargs())
        write_text(DATA / "engine.pid", str(p.pid))
    except Exception as e:
        return False, "could not start engine: %s" % e
    finally:
        log_path.close()
        err_path.close()
    if wait:
        for _ in range(40):
            if port_open(engine_port()):
                return True, "started"
            time.sleep(0.5)
        return False, "engine did not open port %d (see data/server.err.log)" % engine_port()
    return True, "starting"


def stop_engine():
    if IS_WIN:
        subprocess.call(["taskkill", "/IM", "filebrowser.exe", "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        creationflags=0x08000000)
    else:
        pid = read_text(DATA / "engine.pid").strip()
        if pid.isdigit():
            try:
                os.kill(int(pid), 15)
            except OSError:
                pass
        try:
            subprocess.call(["pkill", "-f", str(engine_binary())],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
        time.sleep(0.8)
    try:
        (DATA / "engine.pid").unlink()
    except OSError:
        pass


def restart_engine():
    stop_engine()
    if IS_WIN:
        time.sleep(0.6)
    return start_engine()


# ---------------------------------------------------------------- system info

_cpu_lock = threading.Lock()
_cpu_cache = (0.0, 0)
_cpu_prev = None


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_ulong), ("dwHighDateTime", ctypes.c_ulong)]


def _ft_value(ft):
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def cpu_percent():
    global _cpu_prev, _cpu_cache
    with _cpu_lock:
        now = time.time()
        if now - _cpu_cache[0] < 1.0:
            return _cpu_cache[1]
        value = 0
        try:
            if IS_WIN:
                idle, kernel, user = _FILETIME(), _FILETIME(), _FILETIME()
                ctypes.windll.kernel32.GetSystemTimes(
                    ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
                idle_t = _ft_value(idle)
                total_t = _ft_value(kernel) + _ft_value(user)
                if _cpu_prev:
                    dt = total_t - _cpu_prev[0]
                    di = idle_t - _cpu_prev[1]
                    value = round(100.0 * (dt - di) / dt) if dt > 0 else 0
                _cpu_prev = (total_t, idle_t)
            else:
                with open("/proc/stat") as f:
                    parts = [int(x) for x in f.readline().split()[1:8]]
                idle = parts[3] + parts[4]
                total = sum(parts)
                if _cpu_prev:
                    dt = total - _cpu_prev[0]
                    di = idle - _cpu_prev[1]
                    value = round(100.0 * (dt - di) / dt) if dt > 0 else 0
                _cpu_prev = (total, idle)
        except Exception:
            value = 0
        value = max(0, min(100, int(value)))
        _cpu_cache = (now, value)
        return value


def memory_info():
    if IS_WIN:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        try:
            m = MEMORYSTATUSEX()
            m.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            total = m.ullTotalPhys // (1024 * 1024)
            free = m.ullAvailPhys // (1024 * 1024)
            return total, free, int(m.dwMemoryLoad)
        except Exception:
            return 0, 0, 0
    try:
        info = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                info[k] = int(v.strip().split()[0])
        total = info["MemTotal"] // 1024
        avail = info.get("MemAvailable", info.get("MemFree", 0)) // 1024
        return total, avail, round(100.0 * (total - avail) / total) if total else 0
    except Exception:
        return 0, 0, 0


def uptime_seconds():
    try:
        if IS_WIN:
            return int(ctypes.windll.kernel32.GetTickCount64() // 1000)
        with open("/proc/uptime") as f:
            return int(float(f.read().split()[0]))
    except Exception:
        return 0


def local_ips():
    ips = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith(("127.", "169.254.")) and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if not ip.startswith(("127.", "169.254.")) and ip not in ips:
            ips.insert(0, ip)
    except Exception:
        pass

    def rank(ip):
        if ip.startswith("192.168."):
            return 0
        if ip.startswith("10."):
            return 1
        if re.match(r"^172\.(1[6-9]|2\d|3[01])\.", ip):
            return 2
        if ip.startswith("100."):
            return 3
        return 4
    return sorted(ips, key=rank)


def list_disks():
    disks = []
    if IS_WIN:
        try:
            mask = ctypes.windll.kernel32.GetLogicalDrives()
            for i in range(26):
                if not mask & (1 << i):
                    continue
                letter = chr(65 + i)
                root = letter + ":\\"
                dtype = ctypes.windll.kernel32.GetDriveTypeW(root)
                if dtype not in (2, 3, 4, 5):
                    continue
                try:
                    usage = shutil.disk_usage(root)
                except Exception:
                    if dtype == 5:
                        disks.append({"name": letter + ":", "label": "",
                                      "type": "dvd", "total": 0, "free": 0, "pct": 0})
                    continue
                label = ""
                try:
                    buf = ctypes.create_unicode_buffer(261)
                    if ctypes.windll.kernel32.GetVolumeInformationW(
                            root, buf, 261, None, None, None, None, 0):
                        label = buf.value
                except Exception:
                    pass
                disks.append({"name": letter + ":", "label": label,
                              "type": {2: "usb", 3: "fixed", 4: "network", 5: "dvd"}.get(dtype, "disk"),
                              "total": usage.total, "free": usage.free,
                              "pct": round(100.0 * usage.used / usage.total) if usage.total else 0})
        except Exception:
            pass
    else:
        seen = set()
        try:
            with open("/proc/mounts") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) < 3:
                        continue
                    dev, mount, fstype = parts[0], parts[1].replace("\\040", " "), parts[2]
                    if fstype not in ("ext4", "ext3", "ext2", "xfs", "btrfs", "vfat", "exfat",
                                      "ntfs", "ntfs3", "f2fs", "iso9660", "udf"):
                        continue
                    if dev in seen:
                        continue
                    seen.add(dev)
                    try:
                        usage = shutil.disk_usage(mount)
                    except Exception:
                        continue
                    mount = mount.rstrip("/") or "/"
                    if fstype in ("iso9660", "udf") or dev.startswith("/dev/sr"):
                        dtype = "dvd"
                    elif dev.startswith("/dev/sd") and ("/media/" in mount + "/" or "/run/media/" in mount + "/"):
                        dtype = "usb"
                    else:
                        dtype = "fixed"
                    disks.append({"name": mount, "label": os.path.basename(mount) or "Root",
                                  "type": dtype, "total": usage.total, "free": usage.free,
                                  "pct": round(100.0 * usage.used / usage.total) if usage.total else 0})
        except Exception:
            pass
    return disks


CLOUD_APPS = [
    ("google", "Google Drive", "https://www.google.com/drive/download/"),
    ("onedrive", "OneDrive", "https://www.microsoft.com/microsoft-365/onedrive/download"),
    ("dropbox", "Dropbox", "https://www.dropbox.com/install"),
    ("mega", "MEGA", "https://mega.io/desktop"),
    ("yandex", "Yandex Disk", "https://disk.yandex.com/download"),
    ("icloud", "iCloud Drive", "https://support.apple.com/downloads/icloud"),
    ("pcloud", "pCloud", "https://www.pcloud.com/download-free-online-cloud-file-storage.html"),
    ("nextcloud", "Nextcloud", "https://nextcloud.com/install/#install-clients"),
    ("box", "Box", "https://www.box.com/resources/downloads"),
]


def _first_dir(paths):
    for p in paths:
        try:
            if p and os.path.isdir(p):
                return os.path.normpath(p)
        except OSError:
            pass
    return ""


def cloud_folders():
    home = os.path.expanduser("~")
    cands = {
        "google": [os.path.join(home, "Google Drive"), os.path.join(home, "GoogleDrive")],
        "onedrive": [os.environ.get("OneDrive", ""), os.environ.get("OneDriveConsumer", ""),
                     os.environ.get("OneDriveCommercial", "")]
                    + sorted(glob.glob(os.path.join(home, "OneDrive*"))),
        "dropbox": [os.path.join(home, "Dropbox")],
        "mega": [os.path.join(home, "MEGA"), os.path.join(home, "Mega")],
        "yandex": [os.path.join(home, "YandexDisk"), os.path.join(home, "Yandex.Disk")],
        "icloud": [os.path.join(home, "iCloudDrive")],
        "pcloud": [os.path.join(home, "pCloud Drive")],
        "nextcloud": [os.path.join(home, "Nextcloud")],
        "box": [os.path.join(home, "Box")],
    }
    if IS_WIN:
        try:
            mask = ctypes.windll.kernel32.GetLogicalDrives()
            for i in range(2, 26):
                if not mask & (1 << i):
                    continue
                for sub in ("My Drive", "My Drive (1)"):
                    p = "%s:\\%s" % (chr(65 + i), sub)
                    if os.path.isdir(p):
                        cands["google"].append(p)
        except Exception:
            pass
    try:
        with open(os.path.join(os.environ.get("APPDATA", ""), "Dropbox", "info.json"),
                  encoding="utf-8") as f:
            info = json.load(f)
        for key in ("personal", "business"):
            p = (info.get(key) or {}).get("path")
            if p:
                cands["dropbox"].insert(0, p)
    except Exception:
        pass
    out = []
    for pid, name, url in CLOUD_APPS:
        found = _first_dir(cands.get(pid, []))
        out.append({"id": pid, "name": name, "url": url,
                    "path": found, "exists": bool(found)})
    return out


def read_sources():
    out = []
    for raw in read_text(CONFIG / "sources.txt").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, path = (line.split("|", 1) + [""])[:2] if "|" in line else ("", line)
        name, path = name.strip(), path.strip()
        if not path:
            continue
        full = norm_path(path)
        item = {"name": name or display_name(full), "path": full,
                "exists": os.path.isdir(full), "total": 0, "free": 0, "pct": 0}
        try:
            usage = shutil.disk_usage(full)
            item["total"], item["free"] = usage.total, usage.free
            item["pct"] = round(100.0 * usage.used / usage.total) if usage.total else 0
        except Exception:
            pass
        out.append(item)
    return out


# ---------------------------------------------------------------- file access

JUNK_DIRS = {"$RECYCLE.BIN", "System Volume Information", "__pycache__",
             ".git", "node_modules", ".thumbnails", ".cache"}


def source_roots():
    return [s["path"] for s in read_sources() if s["exists"]]


def inside_roots(path):
    """Return the real path when it lives inside a shared source, else None."""
    try:
        real = os.path.realpath(path)
    except Exception:
        return None
    key = os.path.normcase(real).rstrip("\\/") + os.sep
    for root in source_roots():
        rr = os.path.normcase(os.path.realpath(root)).rstrip("\\/") + os.sep
        if key == rr or key.startswith(rr):
            return real
    return None


def fs_entry(path):
    st = os.stat(path)
    name = os.path.basename(path.rstrip("\\/")) or path
    ext = os.path.splitext(name)[1].lower().lstrip(".")
    return {"name": name, "path": os.path.abspath(path),
            "dir": os.path.isdir(path), "size": 0 if os.path.isdir(path) else st.st_size,
            "mtime": int(st.st_mtime), "ext": ext}


def fs_list(path):
    real = inside_roots(path)
    if not real:
        raise PermissionError("folder is outside the shared drives")
    if not os.path.isdir(real):
        raise FileNotFoundError("folder not found")
    entries = []
    with os.scandir(real) as it:
        for de in it:
            try:
                if de.is_dir() and de.name in JUNK_DIRS:
                    continue
                entries.append(fs_entry(de.path))
            except OSError:
                continue
    entries.sort(key=lambda e: (not e["dir"], e["name"].lower()))
    parent = os.path.dirname(real.rstrip("\\/")) or real
    if not inside_roots(parent):
        parent = None
    root, root_name = real, display_name(real)
    for s in read_sources():
        rr = os.path.normcase(os.path.realpath(s["path"])).rstrip("\\/") + os.sep
        if (os.path.normcase(real).rstrip("\\/") + os.sep).startswith(rr):
            root, root_name = s["path"], s["name"]
            break
    return {"ok": True, "path": real, "parent": parent,
            "root": root, "rootName": root_name, "entries": entries}


def safe_name(name):
    name = (name or "").strip()
    if not name:
        raise ValueError("name required")
    if any(c in name for c in "\x00/\\"):
        raise ValueError("name cannot contain slashes")
    if IS_WIN and any(c in name for c in '<>:"|?*'):
        raise ValueError("name contains characters Windows does not allow")
    if name in (".", ".."):
        raise ValueError("invalid name")
    return name


def unique_target(folder, name):
    base, ext = os.path.splitext(name)
    candidate = os.path.join(folder, name)
    n = 1
    while os.path.exists(candidate):
        candidate = os.path.join(folder, "%s (%d)%s" % (base, n, ext))
        n += 1
    return candidate


def transfer_entries(paths, dest, move=False):
    dest_real = inside_roots(dest)
    if not dest_real or not os.path.isdir(dest_real):
        raise ValueError("destination folder not found")
    if not isinstance(paths, list) or not paths:
        raise ValueError("no items selected")
    sources = read_sources()
    done, skipped = [], []
    for raw in paths[:200]:
        real = inside_roots(str(raw or ""))
        if not real or not os.path.exists(real):
            skipped.append("%s: not found" % raw)
            continue
        name = os.path.basename(real.rstrip("\\/")) or real
        if any(same_path(real, s["path"]) for s in sources):
            skipped.append("%s: this is a shared root" % name)
            continue
        parent = os.path.dirname(real.rstrip("\\/"))
        if move and same_path(parent, dest_real):
            skipped.append("%s: already in this folder" % name)
            continue
        if os.path.isdir(real):
            src_key = os.path.normcase(real).rstrip("\\/") + os.sep
            dst_key = os.path.normcase(dest_real).rstrip("\\/") + os.sep
            if dst_key.startswith(src_key):
                skipped.append("%s: cannot go inside itself" % name)
                continue
        target = unique_target(dest_real, name)
        try:
            if move:
                shutil.move(real, target)
            elif os.path.isdir(real):
                shutil.copytree(real, target, symlinks=True)
            else:
                shutil.copy2(real, target)
            done.append(name)
        except Exception as e:
            skipped.append("%s: %s" % (name, e))
    return {"ok": not skipped, "done": done, "errors": skipped, "dest": dest_real}


MEDIA_EXT = {
    "photo": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic", ".avif"},
    "video": {".mp4", ".webm", ".mkv", ".mov", ".avi", ".m4v"},
    "audio": {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus"},
}

SCAN_SKIP = {"windows", "appdata", "program files", "program files (x86)",
             "programdata", "$recycle.bin", "system volume information",
             "node_modules", "venv", ".venv", "site-packages", "dist", "build",
             "__pycache__", ".git", ".cache", ".thumbnails", "cache", "icons", "skins"}


MEDIA_HOME = {"pictures", "photos", "dcim", "videos", "movies", "music",
              "screenshots", "camera", "camera roll"}
MIN_PHOTO_BYTES = 4096
SKIP_PHOTO_NAME = re.compile(
    r"(?i)^(ic[_-]|icons?[_-]|icon$|favicon|apple-touch|pwa-icon|splash|logo[-_])")


def _skip_dir(name, full):
    low = name.lower()
    return (low in SCAN_SKIP or low.startswith(".") or low in ("res",)
            or low.startswith(("drawable", "mipmap")) or os.path.islink(full))


def _walk_media(scan_dir, exts, found, seen_names, seen_paths, limit, deadline):
    base_depth = scan_dir.rstrip("\\/").count(os.sep)
    for dirpath, dirnames, filenames in os.walk(scan_dir):
        if len(found) >= limit or time.time() > deadline:
            return
        rel_depth = dirpath.count(os.sep) - base_depth
        if rel_depth >= 6:
            dirnames[:] = []
        else:
            dirnames[:] = [d for d in dirnames
                           if not _skip_dir(d, os.path.join(dirpath, d))]
        for fn in filenames:
            ext = os.path.splitext(fn)[1].lower()
            if ext not in exts:
                continue
            full = os.path.join(dirpath, fn)
            key = os.path.normcase(full)
            if key in seen_paths:
                continue
            try:
                st = os.stat(full)
            except OSError:
                continue
            if ext in MEDIA_EXT["photo"]:
                if st.st_size < MIN_PHOTO_BYTES or SKIP_PHOTO_NAME.match(fn):
                    continue
            sig = (fn.lower(), st.st_size)
            if sig in seen_names:
                continue
            seen_paths.add(key)
            seen_names.add(sig)
            found.append({"name": fn, "path": full, "size": st.st_size,
                          "mtime": int(st.st_mtime), "ext": ext.lstrip(".")})
            if len(found) >= limit:
                return


def _media_home_dirs(real, deadline):
    hits = []
    base_depth = real.rstrip("\\/").count(os.sep)
    for dirpath, dirnames, _ in os.walk(real):
        rel_depth = dirpath.count(os.sep) - base_depth
        if rel_depth >= 3:
            dirnames[:] = []
        else:
            dirnames[:] = [d for d in dirnames
                           if not _skip_dir(d, os.path.join(dirpath, d))]
        for d in dirnames:
            if d.lower() in MEDIA_HOME:
                hits.append(os.path.join(dirpath, d))
        if len(hits) >= 12 or time.time() > deadline:
            break
    return hits


def scan_media(root, kind="all", limit=400, budget=12.0):
    real = inside_roots(root)
    if not real or not os.path.isdir(real):
        raise PermissionError("folder is outside the shared drives")
    kinds = ["photo", "video", "audio"] if kind == "all" else [kind]
    if any(k not in MEDIA_EXT for k in kinds):
        raise ValueError("unknown media kind")
    exts = set().union(*(MEDIA_EXT[k] for k in kinds))
    started = time.time()
    deadline = started + budget
    found, seen_names, seen_paths = [], set(), set()
    for home in _media_home_dirs(real, started + budget / 3):
        _walk_media(home, exts, found, seen_names, seen_paths, limit, deadline)
        if len(found) >= limit or time.time() > deadline:
            break
    if len(found) < limit and time.time() < deadline:
        _walk_media(real, exts, found, seen_names, seen_paths, limit, deadline)
    found.sort(key=lambda e: e["mtime"], reverse=True)
    return found


PAIR_FILE = DATA / "pairings.json"
_pair_tries = {}
_pair_lock = threading.Lock()


def _pair_load():
    try:
        data = json.loads(PAIR_FILE.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("devices", [])
    if not re.match(r"^\d{6}$", str(data.get("code") or "")):
        data["code"] = "%06d" % secrets.randbelow(1000000)
        _pair_save(data)
    return data


def _pair_save(data):
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        tmp = PAIR_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, PAIR_FILE)
    except OSError as e:
        log("pairings save failed: %r" % e)


def pair_info():
    data = _pair_load()
    ip = (local_ips() or ["127.0.0.1"])[0]
    url = "http://%s:%d/pair?code=%s" % (ip, HUB_PORT, data["code"])
    devices = [{"id": d.get("id", ""), "name": d.get("name", "Phone"),
                "ip": d.get("ip", ""), "paired": d.get("paired", 0),
                "last": d.get("last", 0)}
               for d in data["devices"]]
    devices.sort(key=lambda d: d["last"], reverse=True)
    return {"ok": True, "code": data["code"], "url": url,
            "host": host_name(), "devices": devices}


def pair_claim(code, name, ip, ua):
    now = int(time.time())
    with _pair_lock:
        tries = [t for t in _pair_tries.get(ip, []) if now - t < 300]
        if len(tries) >= 8:
            raise ValueError("too many attempts; wait a few minutes")
        tries.append(now)
        _pair_tries[ip] = tries
        data = _pair_load()
        if not re.match(r"^\d{6}$", str(code or "")) or \
                not secrets.compare_digest(str(code), str(data["code"])):
            raise ValueError("pairing code is incorrect")
        name = re.sub(r"\s+", " ", str(name or "")).strip()[:40] or "Android phone"
        token = secrets.token_hex(16)
        device = {"id": secrets.token_hex(6), "name": name, "ip": ip or "",
                  "ua": str(ua or "")[:180], "token": token,
                  "paired": now, "last": now}
        data["devices"] = (data["devices"] + [device])[-20:]
        _pair_save(data)
        return {"ok": True, "token": token, "id": device["id"], "name": name}


def pair_touch(token, ip):
    with _pair_lock:
        data = _pair_load()
        for d in data["devices"]:
            if secrets.compare_digest(str(d.get("token", "")), str(token or "")):
                d["last"] = int(time.time())
                d["ip"] = ip or d.get("ip", "")
                _pair_save(data)
                return {"ok": True, "id": d["id"], "name": d.get("name", "")}
    return {"ok": False}


def pair_forget(device_id):
    with _pair_lock:
        data = _pair_load()
        before = len(data["devices"])
        data["devices"] = [d for d in data["devices"] if d.get("id") != device_id]
        if len(data["devices"]) == before:
            return False
        _pair_save(data)
        return True


PAIR_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Pair with HomeNAS</title>
<style>
:root{--a:#34d399;--a2:#22d3ee;--bg:#070b10;--line:rgba(255,255,255,.1);--muted:#93a2b4}
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;
 font-family:"Segoe UI",system-ui,sans-serif;color:#eef3f8;background:
 radial-gradient(40rem 30rem at 10% -10%,rgba(34,211,238,.16),transparent 60%),
 radial-gradient(40rem 30rem at 95% 110%,rgba(52,211,153,.12),transparent 60%),var(--bg)}
.card{width:100%;max-width:400px;background:rgba(255,255,255,.045);border:1px solid var(--line);
 border-radius:22px;padding:26px;backdrop-filter:blur(14px)}
.logo{width:44px;height:44px;border-radius:13px;display:grid;place-items:center;color:#04130c;
 background:linear-gradient(135deg,var(--a2),var(--a));margin-bottom:18px}
.logo svg{width:24px;height:24px}h1{margin:0 0 6px;font-size:22px;letter-spacing:-.02em}
p{color:var(--muted);font-size:13.5px;line-height:1.6;margin:0 0 16px}
label{display:block;font-size:11px;font-weight:700;letter-spacing:.06em;color:#64748b;margin:14px 0 6px}
input{width:100%;padding:13px 14px;border-radius:12px;border:1px solid var(--line);
 background:rgba(255,255,255,.04);color:#eef3f8;font-size:16px;outline:none}
input:focus{border-color:var(--a)}
button{width:100%;margin-top:18px;padding:14px;border:0;border-radius:12px;font-weight:700;font-size:14px;
 background:linear-gradient(135deg,var(--a2),var(--a));color:#04130c;cursor:pointer}
button:disabled{opacity:.6}
.msg{margin-top:14px;font-size:12.5px;color:#fca5a5;min-height:16px}
.done{display:none;text-align:center}.done b{display:block;font-size:18px;margin-bottom:6px}
.done a{display:inline-flex;margin-top:16px;padding:13px 20px;border-radius:12px;text-decoration:none;
 font-weight:700;font-size:14px;background:linear-gradient(135deg,var(--a2),var(--a));color:#04130c}
</style></head><body>
<div class="card">
 <div class="logo"><svg viewBox="0 0 24 24" fill="none"><path d="M12 3v8" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/><path d="M6.3 6.3a8 8 0 1 0 11.4 0" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/></svg></div>
 <div id="form">
  <h1>Pair with HomeNAS</h1>
  <p>This phone will be saved in the dashboard's paired-device list. Access stays limited to your home network.</p>
  <label for="name">Phone name</label>
  <input id="name" value="Android phone" maxlength="40" autocomplete="off">
  <label for="code">Pairing code shown on the PC</label>
  <input id="code" inputmode="numeric" pattern="[0-9]*" maxlength="6" placeholder="000000">
  <button id="pairBtn">Pair this phone</button>
  <div class="msg" id="msg"></div>
 </div>
 <div class="done" id="done">
  <b id="doneName">Paired</b>
  <p>HomeNAS is ready on this phone. Open Files, browse your drives and preview anything.</p>
  <a href="/#files">Open file manager</a>
 </div>
</div>
<script>
const q = new URLSearchParams(location.search);
const codeEl = document.getElementById("code");
if (q.get("code")) codeEl.value = q.get("code");
document.getElementById("pairBtn").onclick = async () => {
  const btn = document.getElementById("pairBtn"), msg = document.getElementById("msg");
  btn.disabled = true; msg.textContent = "";
  try {
    const r = await fetch("/api/pair/claim", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code: codeEl.value.trim(),
        name: document.getElementById("name").value.trim() }) });
    const d = await r.json();
    if (!d.ok) throw new Error(d.error || "pairing failed");
    localStorage.setItem("hn.pair", JSON.stringify({ token: d.token, name: d.name }));
    document.getElementById("form").style.display = "none";
    document.getElementById("doneName").textContent = d.name + " paired";
    document.getElementById("done").style.display = "block";
  } catch (e) {
    msg.textContent = e.message; btn.disabled = false;
  }
};
</script></body></html>"""


def add_device(name, mac):
    name = (name or "").strip()
    mac = (mac or "").strip()
    if not name or any(c in name for c in "=\r\n"):
        raise ValueError("device name required")
    if len(re.sub(r"[^0-9A-Fa-f]", "", mac)) != 12:
        raise ValueError("MAC address needs 12 hex digits")
    line = "%s = %s" % (name, mac)
    with open(ROOT / "devices.ini", "a", encoding="utf-8") as f:
        f.write("\n" + line + "\n")
    return line


def mount_share(unc, letter="", user="", password=""):
    unc = (unc or "").strip()
    if not re.match(r"^\\\\[^\\]+\\[^\\]+", unc):
        raise ValueError(r"share path must look like \\server\folder")
    if not IS_WIN:
        return False, ("Automatic mounting is Windows-only. On Linux run: "
                       "sudo mount -t cifs '%s' /mnt/share -o user=...,vers=3.0" % unc)
    args = ["net", "use"]
    if letter:
        if not re.match(r"^[A-Za-z]$", letter):
            raise ValueError("drive letter must be a single letter")
        args.append(letter.upper() + ":")
    args += [unc, "/persistent:no"]
    if user:
        args.append("/user:" + user)
    if password:
        args.append(password)
    p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       timeout=25, creationflags=0x08000000)
    out = p.stdout.decode("mbcs" if IS_WIN else "utf-8", "replace").strip()
    return p.returncode == 0, out or ("exit code %d" % p.returncode)


def ping(host):
    if not host:
        return False
    if host.lower() == host_name().lower():
        return port_open(engine_port())
    try:
        if IS_WIN:
            cmd = ["ping", "-n", "1", "-w", "400", host]
            flags = 0x08000000
        else:
            cmd = ["ping", "-c", "1", "-W", "1", host]
            flags = 0
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=2.5, creationflags=flags)
        out = p.stdout.decode("ascii", "ignore").lower()
        return p.returncode == 0 and ("ttl=" in out or "ttl =" in out)
    except Exception:
        return False


def read_devices():
    devices = []
    for line in read_text(ROOT / "devices.ini").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, mac = line.split("=", 1)
        devices.append({"name": name.strip(), "mac": mac.strip(),
                        "online": ping(name.strip())})
    return devices


def status_payload():
    port = engine_port()
    total, free, used_pct = memory_info()
    return {
        "ok": True,
        "version": VERSION,
        "host": host_name(),
        "platform": "windows" if IS_WIN else "linux",
        "os": platform.system() + " " + platform.release(),
        "uptime": uptime_seconds(),
        "cpu": cpu_percent(),
        "memTotalMB": total,
        "memFreeMB": free,
        "memPct": used_pct,
        "ips": local_ips(),
        "fbPort": port,
        "fbUp": port_open(port),
        "hubPort": HUB_PORT,
        "disks": list_disks(),
        "sources": read_sources(),
        "devices": read_devices(),
    }


# ---------------------------------------------------------------- wake

def wake(mac, bcast=None):
    clean = re.sub(r"[^0-9A-Fa-f]", "", mac)
    if len(clean) != 12:
        raise ValueError("invalid MAC address")
    mac_bytes = bytes.fromhex(clean)
    packet = b"\xff" * 6 + mac_bytes * 16
    targets = {"255.255.255.255"}
    if bcast:
        targets.add(bcast)
    for ip in local_ips():
        parts = ip.split(".")
        if len(parts) == 4:
            targets.add(".".join(parts[:3] + ["255"]))
    sent = []
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for t in targets:
            for p in (9, 7):
                try:
                    s.sendto(packet, (t, p))
                    if t not in sent:
                        sent.append(t)
                except OSError:
                    pass
    finally:
        s.close()
    return sent


# ---------------------------------------------------------------- http

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "HomeNAS-Hub/" + VERSION

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj), "application/json; charset=utf-8")

    def _body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > 65536:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    def _file(self, path, ctype):
        try:
            data = Path(path).read_bytes()
        except Exception:
            self._send(404, "not found", "text/plain; charset=utf-8")
            return
        self._send(200, data, ctype)

    def _query(self):
        try:
            return urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        except Exception:
            return {}

    def _serve_file(self):
        q = self._query()
        path = (q.get("path") or [""])[0]
        real = inside_roots(path)
        if not real or not os.path.isfile(real):
            self._send(404, "file not found", "text/plain; charset=utf-8")
            return
        size = os.path.getsize(real)
        ctype = mimetypes.guess_type(real)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/json", "application/xml"):
            ctype += "; charset=utf-8"
        inline = (q.get("inline") or ["0"])[0] == "1"
        start, end, code = 0, max(size - 1, 0), 200
        rng = (self.headers.get("Range") or "").strip()
        m = re.match(r"bytes=(\d*)-(\d*)$", rng)
        if m and size:
            if m.group(1):
                start = int(m.group(1))
            if m.group(2):
                end = int(m.group(2))
            elif not m.group(1):
                start = 0
            if not m.group(1) and m.group(2):
                start = max(0, size - int(m.group(2)))
            end = min(end, size - 1)
            if start >= size or start > end:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            code = 206
        length = 0 if size == 0 else end - start + 1
        name = os.path.basename(real)
        disp = "inline" if inline else "attachment"
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "private, max-age=30")
        self.send_header("Content-Disposition", "%s; filename*=UTF-8''%s" % (disp, urllib.parse.quote(name)))
        if code == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            with open(real, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    chunk = f.read(min(262144, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        path = self.path.split("?")[0]
        try:
            if path in ("/", "/index.html"):
                self._file(WEB / "index.html", "text/html; charset=utf-8")
            elif path == "/style.css":
                self._file(WEB / "style.css", "text/css; charset=utf-8")
            elif path == "/app.js":
                self._file(WEB / "app.js", "application/javascript; charset=utf-8")
            elif path == "/favicon.svg":
                self._file(WEB / "favicon.svg", "image/svg+xml")
            elif path in ("/guide", "/guide.html"):
                self._file(ROOT / "START-HERE.html", "text/html; charset=utf-8")
            elif path == "/app.apk":
                self._send(200, Path(APK).read_bytes(), "application/vnd.android.package-archive",
                           {"Content-Disposition": 'attachment; filename="HomeWOL.apk"'})
            elif path == "/pair":
                self._send(200, PAIR_PAGE, "text/html; charset=utf-8")
            elif path == "/vendor/qrcode.js":
                self._file(WEB / "vendor" / "qrcode.js", "application/javascript; charset=utf-8")
            elif path == "/api/pair":
                self._json(pair_info())
            elif path == "/api/status":
                self._json(status_payload())
            elif path == "/api/cloud":
                self._json({"providers": cloud_folders()})
            elif path == "/api/fs/list":
                q = self._query()
                self._json(fs_list((q.get("path") or [""])[0]))
            elif path == "/api/fs/file":
                self._serve_file()
            elif path == "/api/fs/text":
                q = self._query()
                real = inside_roots((q.get("path") or [""])[0])
                if not real or not os.path.isfile(real):
                    self._json({"ok": False, "error": "file not found"}, 404)
                else:
                    with open(real, "rb") as f:
                        raw = f.read(262144)
                    if b"\x00" in raw[:4096]:
                        self._json({"ok": False, "error": "binary file"}, 415)
                    else:
                        self._json({"ok": True, "text": raw.decode("utf-8", "replace"),
                                    "truncated": os.path.getsize(real) > len(raw)})
            elif path == "/api/media":
                q = self._query()
                self._json({"ok": True, "items": scan_media(
                    (q.get("root") or [""])[0],
                    (q.get("kind") or ["all"])[0])})
            else:
                self._send(404, "not found", "text/plain; charset=utf-8")
        except PermissionError as e:
            self._json({"ok": False, "error": str(e)}, 403)
        except Exception as e:
            log("GET %s failed: %r" % (path, e))
            self._json({"ok": False, "error": str(e)}, 500)

    def do_POST(self):
        path = self.path.split("?")[0]

        if path == "/api/fs/upload":
            if self.headers.get("X-HomeNAS") != "1":
                self._json({"ok": False, "error": "upload header missing"}, 403)
                return
            try:
                q = self._query()
                folder = inside_roots((q.get("dir") or [""])[0])
                if not folder or not os.path.isdir(folder):
                    self._json({"ok": False, "error": "target folder not found"}, 400)
                    return
                name = safe_name((q.get("name") or [""])[0])
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0:
                    self._json({"ok": False, "error": "empty upload"}, 400)
                    return
                target = unique_target(folder, name)
                left = length
                with open(target, "wb") as out:
                    while left > 0:
                        chunk = self.rfile.read(min(1048576, left))
                        if not chunk:
                            break
                        out.write(chunk)
                        left -= len(chunk)
                if left:
                    try:
                        os.remove(target)
                    except OSError:
                        pass
                    self._json({"ok": False, "error": "upload interrupted"}, 400)
                    return
                self._json({"ok": True, "entry": fs_entry(target)})
            except Exception as e:
                log("upload failed: %r" % e)
                self._json({"ok": False, "error": str(e)}, 400)
            return

        ctype = (self.headers.get("Content-Type") or "").lower()
        if "application/json" not in ctype:
            self._json({"ok": False, "error": "JSON body expected"}, 415)
            return
        data = self._body()
        try:
            if path == "/api/fs/mkdir":
                folder = inside_roots(str(data.get("path") or ""))
                if not folder or not os.path.isdir(folder):
                    self._json({"ok": False, "error": "folder not found"}, 404)
                    return
                target = os.path.join(folder, safe_name(str(data.get("name") or "")))
                if os.path.exists(target):
                    self._json({"ok": False, "error": "already exists"}, 409)
                    return
                os.makedirs(target)
                self._json({"ok": True, "entry": fs_entry(target)})
            elif path == "/api/fs/rename":
                real = inside_roots(str(data.get("path") or ""))
                if not real or not os.path.exists(real):
                    self._json({"ok": False, "error": "file not found"}, 404)
                    return
                parent = os.path.dirname(real.rstrip("\\/"))
                if not inside_roots(parent):
                    self._json({"ok": False, "error": "not allowed"}, 403)
                    return
                target = os.path.join(parent, safe_name(str(data.get("name") or "")))
                if os.path.exists(target) and not same_path(target, real):
                    self._json({"ok": False, "error": "a file with that name already exists"}, 409)
                    return
                os.rename(real, target)
                self._json({"ok": True, "entry": fs_entry(target)})
            elif path in ("/api/fs/copy", "/api/fs/move"):
                try:
                    self._json(transfer_entries(data.get("paths"),
                                                str(data.get("dest") or ""),
                                                path == "/api/fs/move"))
                except ValueError as e:
                    self._json({"ok": False, "error": str(e)}, 400)
            elif path == "/api/fs/delete":
                real = inside_roots(str(data.get("path") or ""))
                if not real or not os.path.exists(real):
                    self._json({"ok": False, "error": "file not found"}, 404)
                    return
                if any(same_path(real, s["path"]) for s in read_sources()):
                    self._json({"ok": False, "error": "this folder is a shared drive; remove it from Drives instead"}, 400)
                    return
                if os.path.isdir(real):
                    shutil.rmtree(real)
                else:
                    os.remove(real)
                self._json({"ok": True})
            elif path == "/api/pair/claim":
                try:
                    result = pair_claim(str(data.get("code") or ""),
                                        str(data.get("name") or ""),
                                        self.client_address[0],
                                        self.headers.get("User-Agent") or "")
                except ValueError as e:
                    code2 = 429 if "too many" in str(e) else 400
                    self._json({"ok": False, "error": str(e)}, code2)
                    return
                self._json(result)
            elif path == "/api/pair/touch":
                self._json(pair_touch(str(data.get("token") or ""),
                                      self.client_address[0]))
            elif path == "/api/pair/forget":
                if pair_forget(str(data.get("id") or "")):
                    self._json({"ok": True, "devices": pair_info()["devices"]})
                else:
                    self._json({"ok": False, "error": "phone not found"}, 404)
            elif path == "/api/devices/add":
                add_device(str(data.get("name") or ""), str(data.get("mac") or ""))
                self._json({"ok": True, "devices": read_devices()})
            elif path == "/api/mount":
                ok, msg = mount_share(str(data.get("unc") or ""),
                                      str(data.get("letter") or ""),
                                      str(data.get("user") or ""),
                                      str(data.get("password") or ""))
                self._json({"ok": ok, "message": msg})
            elif path == "/api/wake":
                rows = read_devices()
                if data.get("all"):
                    if not rows:
                        self._json({"ok": False, "error": "no devices in devices.ini"}, 400)
                        return
                    targets = rows
                else:
                    target = str(data.get("name") or "").strip().lower()
                    targets = [d for d in rows if d["name"].lower() == target]
                    if not targets:
                        self._json({"ok": False, "error": "device not found"}, 404)
                        return
                sent_macs = []
                failed = []
                for d in targets:
                    try:
                        wake(d["mac"], data.get("broadcast"))
                        sent_macs.append(d["name"])
                    except Exception as e:
                        failed.append("%s: %s" % (d["name"], e))
                ok = bool(sent_macs)
                self._json({"ok": ok, "woken": sent_macs,
                            "error": "; ".join(failed) if failed else None})
            elif path == "/api/sources/add":
                name = str(data.get("name") or "").strip()
                raw = str(data.get("path") or "").strip()
                if not raw:
                    self._json({"ok": False, "error": "path required"}, 400)
                    return
                full = norm_path(raw)
                if not os.path.isdir(full):
                    self._json({"ok": False, "error": "folder not found: " + full}, 400)
                    return
                for s in read_sources():
                    if same_path(s["path"], full):
                        self._json({"ok": False, "error": "already a source: " + s["name"]}, 409)
                        return
                line = "%s | %s" % (name or display_name(full), full)
                with open(CONFIG / "sources.txt", "a", encoding="utf-8") as f:
                    f.write(line + "\n")
                ok, msg = restart_engine()
                self._json({"ok": True, "restarted": ok, "message": msg})
            elif path == "/api/sources/remove":
                full = norm_path(str(data.get("path") or ""))
                kept, removed = [], False
                for raw in read_text(CONFIG / "sources.txt").splitlines():
                    line = raw.strip()
                    if line and not line.startswith("#"):
                        p = line.split("|", 1)[1].strip() if "|" in line else line
                        if same_path(norm_path(p), full):
                            removed = True
                            continue
                    kept.append(raw)
                if not removed:
                    self._json({"ok": False, "error": "source not found"}, 404)
                    return
                write_text(CONFIG / "sources.txt", "\n".join(kept) + "\n")
                ok, msg = restart_engine()
                self._json({"ok": True, "restarted": ok, "message": msg})
            elif path == "/api/server/restart":
                ok, msg = restart_engine()
                self._json({"ok": ok, "message": msg})
            else:
                self._send(404, "not found", "text/plain; charset=utf-8")
        except Exception as e:
            log("POST %s failed: %r" % (path, e))
            self._json({"ok": False, "error": str(e)}, 500)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    global HUB_PORT
    ap = argparse.ArgumentParser(description="HomeNAS Hub")
    ap.add_argument("--init", action="store_true")
    ap.add_argument("--build-config", action="store_true")
    ap.add_argument("--ensure-engine", action="store_true")
    ap.add_argument("--restart-engine", action="store_true")
    ap.add_argument("--port", type=int, default=HUB_PORT)
    ap.add_argument("--no-open", action="store_true", help="do not open a browser")
    args = ap.parse_args()

    HUB_PORT = args.port

    if args.init:
        ensure_files()
        build_config()
        print("initialized")
        return 0
    if args.build_config:
        count, port = build_config()
        print("config written: %d source(s), port %d" % (count, port))
        return 0
    if args.ensure_engine:
        ok, msg = start_engine()
        print(msg)
        return 0 if ok else 1
    if args.restart_engine:
        ok, msg = restart_engine()
        print(msg)
        return 0 if ok else 1

    try:
        httpd = Server(("0.0.0.0", args.port), Handler)
    except OSError as e:
        log("hub already running? %r" % e)
        return 0
    log("hub listening on %d" % args.port)
    if not args.no_open:
        try:
            import webbrowser
            threading.Timer(0.8, lambda: webbrowser.open("http://localhost:%d/" % args.port)).start()
        except Exception:
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
