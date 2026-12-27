#!/usr/bin/env python3
"""HomeNAS Hub - cross-platform dashboard and control plane.

Stdlib only. Runs on Windows and Linux.
  hub.py                 serve the dashboard on :8090
  hub.py --init          create folders, config, password, sources, devices
  hub.py --build-config  regenerate config/config.yaml from sources.txt
  hub.py --ensure-engine start the file engine if it is not running
  hub.py --restart-engine

Boot scripts: any *.py under scripts/autostart_py/ (or paths listed in
scripts/autostart_scripts.txt) start together with the hub, logs in data/logs/.
"""

import argparse
import base64
import ctypes
import datetime
import glob
import hashlib
import http.client
import ipaddress
import json
import mimetypes
import os
import platform
import re
import secrets
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import autoupdate  # hub/autoupdate.py - GitHub auto-update helpers

VERSION = "3.6.0"
ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
DATA = ROOT / "data"
SCRIPTS = ROOT / "scripts"
AUTOSTART = SCRIPTS / "autostart_py"
AUTOSTART_LIST = SCRIPTS / "autostart_scripts.txt"
WEB = Path(__file__).resolve().parent / "web"
APK = ROOT / "apps" / "HomeNAS-Phone.apk"
if not APK.is_file():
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


def _win_adapters():
    """[(mac, [ipv4, ...]), ...] straight from GetAdaptersInfo (a few ms, no spawn).
    Returns None when the fast path is unavailable (caller falls back to PowerShell)."""
    try:
        class _AddrString(ctypes.Structure):
            pass
        _AddrString._fields_ = [
            ("Next", ctypes.POINTER(_AddrString)),
            ("IpAddress", ctypes.c_char * 16),
            ("IpMask", ctypes.c_char * 16),
            ("Context", ctypes.c_uint32),
        ]

        class _AdapterInfo(ctypes.Structure):
            pass
        _AdapterInfo._fields_ = [
            ("Next", ctypes.POINTER(_AdapterInfo)),
            ("ComboIndex", ctypes.c_uint32),
            ("AdapterName", ctypes.c_char * 260),
            ("Description", ctypes.c_char * 132),
            ("AddressLength", ctypes.c_uint32),
            ("Address", ctypes.c_ubyte * 8),
            ("Index", ctypes.c_uint32),
            ("Type", ctypes.c_uint32),
            ("DhcpEnabled", ctypes.c_uint32),
            ("CurrentIpAddress", ctypes.c_void_p),
            ("IpAddressList", _AddrString),
            ("GatewayList", _AddrString),
            ("DhcpServer", _AddrString),
            ("HaveWins", ctypes.c_int),
            ("PrimaryWinsServer", _AddrString),
            ("SecondaryWinsServer", _AddrString),
            ("LeaseObtained", ctypes.c_uint32),
            ("LeaseExpires", ctypes.c_uint32),
        ]
        lib = ctypes.WinDLL("iphlpapi")
        lib.GetAdaptersInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        lib.GetAdaptersInfo.restype = ctypes.c_uint32
        size = ctypes.c_uint32(0)
        if lib.GetAdaptersInfo(None, ctypes.byref(size)) != 111 or size.value == 0:
            return None
        buf = ctypes.create_string_buffer(size.value)
        if lib.GetAdaptersInfo(buf, ctypes.byref(size)) != 0:
            return None
        out = []
        p = ctypes.cast(buf, ctypes.POINTER(_AdapterInfo))
        while p:
            a = p.contents
            mac = ("-".join("%02X" % a.Address[i] for i in range(6))
                   if a.AddressLength == 6 else "")
            ips = []
            s = a.IpAddressList
            while True:
                ip = s.IpAddress.decode("ascii", "ignore").strip("\x00")
                if ip:
                    ips.append(ip)
                if not s.Next:
                    break
                s = s.Next.contents
            out.append((mac, ips))
            p = a.Next
        return out
    except Exception:
        return None


def local_mac(ip=None):
    mac_re = r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$"
    if IS_WIN:
        for mac, ips in _win_adapters() or []:
            if not mac:
                continue
            if ip:
                if ip in ips:
                    return mac
            elif any(x not in ("0.0.0.0", "") and not x.startswith(("127.", "169.254.")) for x in ips):
                return mac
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
    for d in ("config", "data", "Shares", "bin", "apps", "scripts", "scripts/autostart_py"):
        (ROOT / d).mkdir(parents=True, exist_ok=True)

    readme = AUTOSTART / "README.txt"
    if not readme.exists():
        write_text(readme, (
            "HomeNAS - boot scripts\n\n"
            "Drop *.py files in this folder. The hub starts each one when it\n"
            "starts (including at boot when the hub task runs), and logs their\n"
            "output to data\\logs\\<script-name>.log.\n\n"
            "Files whose name starts with _ are ignored. Scripts run with the\n"
            "same Python that runs the hub and, at boot, as SYSTEM - so they\n"
            "must be headless (no windows or desktop interaction).\n"))
    if not AUTOSTART_LIST.exists():
        write_text(AUTOSTART_LIST, (
            "# HomeNAS - extra boot scripts\n"
            "#\n"
            "# One script per line:  <path.py> [arguments]\n"
            "# Absolute paths are best; relative paths are resolved from the\n"
            "# HomeNAS folder. Lines starting with # are ignored.\n"
            "#\n"
            "# Example:\n"
            "# D:\\Backups\\nightly_copy.py --target E:\\Backups\n"))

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
    have_host = bool(host) and re.search(
        r"(?im)^\s*" + re.escape(host) + r"\s*=", text) is not None
    if host and not have_host:
        mac = local_mac()
        if mac:
            with open(dev_file, "a", encoding="utf-8") as f:
                f.write(host + "=" + mac + "\n")


# Scripts that were started with the hub are kept referenced so their log
# handles stay open for the lifetime of the process.
_AUTOSTART_CHILDREN = []


def autostart_jobs():
    """List (name, argv, cwd) for scripts in scripts/autostart_py + the list file."""
    jobs = []
    seen = set()
    for path in sorted(AUTOSTART.glob("*.py")):
        if path.name.startswith("_"):
            continue
        key = str(path).lower()
        if key in seen:
            continue
        seen.add(key)
        jobs.append((path.stem, [str(path)], path.parent))
    try:
        list_text = read_text(AUTOSTART_LIST)
    except Exception:
        list_text = ""
    for raw in list_text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            parts = shlex.split(line, posix=(os.name != "nt"))
        except ValueError:
            parts = line.split()
        if not parts:
            continue
        p = Path(parts[0].strip('"').strip("'"))
        if not p.is_absolute():
            p = (ROOT / p).resolve()
        if not p.is_file():
            log("autostart skipped (missing): %s" % p)
            continue
        key = "%s::%s" % (str(p).lower(), " ".join(parts[1:]))
        if key in seen:
            continue
        seen.add(key)
        jobs.append((p.stem, [str(p), *parts[1:]], p.parent))
    return jobs


def launch_autostart():
    """Start the boot scripts once, logging each one under data/logs/."""
    jobs = autostart_jobs()
    if not jobs:
        return
    logs = DATA / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WIN else 0
    for name, args, cwd in jobs:
        safe = "".join(c if (c.isalnum() or c in "-_") else "_" for c in name) or "script"
        try:
            handle = open(logs / (safe + ".log"), "ab", buffering=0)
            handle.write(("\n=== %s start: %s %s ===\n" % (
                time.strftime("%Y-%m-%d %H:%M:%S"), sys.executable,
                " ".join(args))).encode("utf-8", "replace"))
            proc = subprocess.Popen(
                [sys.executable] + args, cwd=str(cwd), stdin=subprocess.DEVNULL,
                stdout=handle, stderr=subprocess.STDOUT, creationflags=flags)
            _AUTOSTART_CHILDREN.append((proc, handle))
            log("autostart started %s pid=%d" % (name, proc.pid))
        except Exception as e:
            log("autostart failed %s: %r" % (name, e))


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


def primary_ip():
    ips = local_ips()
    return ips[0] if ips else "127.0.0.1"


# ---------------------------------------------------------------- tailscale

_ts_cache = {"ts": 0.0, "data": None}
_ts_lock = threading.Lock()
TS_DOWNLOAD = "https://tailscale.com/download"


def _tailscale_exe():
    if IS_WIN:
        cands = []
        for env in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if base:
                cands.append(Path(base) / "Tailscale" / "tailscale.exe")
        for c in cands:
            try:
                if c.is_file():
                    return str(c)
            except Exception:
                pass
        return ""
    return shutil.which("tailscale") or ""


def _tailscale_ip_from_nics():
    try:
        cgnat = ipaddress.ip_network("100.64.0.0/10")
        for ip in local_ips():
            try:
                if ipaddress.ip_address(ip) in cgnat:
                    return ip
            except Exception:
                pass
    except Exception:
        pass
    return ""


def tailscale_status(force=False):
    with _ts_lock:
        if not force and _ts_cache["data"] is not None and time.time() - _ts_cache["ts"] < 20:
            return _ts_cache["data"]
    exe = _tailscale_exe()
    out = {
        "ok": True, "installed": bool(exe), "running": False, "backend": "",
        "ip": "", "dns": "", "host": "", "online": False, "version": "",
        "installUrl": TS_DOWNLOAD, "url": "", "checked": int(time.time()),
    }
    if exe:
        try:
            p = subprocess.run(
                [exe, "status", "--json"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=6,
                creationflags=0x08000000 if IS_WIN else 0,
            )
            raw = p.stdout.decode("utf-8", "replace").strip()
            data = json.loads(raw) if raw.startswith("{") else {}
            out["backend"] = str(data.get("BackendState") or "")
            out["running"] = out["backend"] == "Running"
            me = data.get("Self") or {}
            ips = me.get("TailscaleIPs") or []
            out["ip"] = next((str(x) for x in ips if str(x).startswith("100.")), "")
            out["dns"] = str(me.get("DNSName") or "").rstrip(".")
            out["host"] = str(me.get("HostName") or "")
            out["online"] = bool(me.get("Online"))
            out["version"] = str(data.get("Version") or "")
        except Exception as e:
            out["error"] = str(e) or "tailscale status failed"
    if not out["ip"]:
        out["ip"] = _tailscale_ip_from_nics()
    if out["ip"]:
        out["running"] = True
        out["url"] = "http://%s:%d/" % (out["ip"], HUB_PORT)
    with _ts_lock:
        _ts_cache["ts"] = time.time()
        _ts_cache["data"] = out
    return out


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
    # MEGA lets you choose any sync folder; its log records the chosen path.
    try:
        mega_log = Path(os.environ.get("LOCALAPPDATA", "")) / "Mega Limited" / "MEGAsync" / "logs" / "MEGAsync.log"
        with open(mega_log, "rb") as f:
            f.seek(max(0, mega_log.stat().st_size - 524288))
            tail = f.read().decode("utf-8", "replace")
        found = re.findall(r'Adding sync[^\r\n]*?for path "([^"]+)"', tail)
        if found:
            cands["mega"].insert(0, found[-1])
    except Exception:
        pass
    for od in list(cands["onedrive"]):
        if od and os.path.isdir(od):
            cands["mega"].extend([os.path.join(od, "MEGA"),
                                  os.path.join(od, "Documents", "MEGA")])
    cands["mega"].extend([os.path.join(home, "Documents", "MEGA"),
                          os.path.join(home, "Documents", "Mega")])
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
    if expose_all_enabled():
        have = {os.path.normcase(os.path.realpath(s["path"])) for s in out if s["exists"]}
        for root in _exposed_drive_roots():
            if os.path.normcase(os.path.realpath(root["path"])) in have:
                continue
            out.append(root)
    return out


def expose_all_enabled():
    return read_text(CONFIG / "expose.txt").strip().lower() in ("1", "on", "true", "yes")


def _exposed_drive_roots():
    out = []
    try:
        disks = list_disks()
    except Exception:
        return out
    for d in disks:
        if d.get("type") not in ("fixed", "usb", "network"):
            continue
        letter = re.sub(r":$", "", str(d.get("name") or "")).upper()
        if not re.match(r"^[A-Z]$", letter) or not os.path.isdir(letter + ":\\"):
            continue
        label = str(d.get("label") or "").strip() or "Disk " + letter
        out.append({"name": "%s (%s:)" % (label, letter), "path": letter + ":\\",
                    "exists": True, "total": d.get("total") or 0,
                    "free": d.get("free") or 0, "pct": d.get("pct") or 0,
                    "whole": True})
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
    if expose_all_enabled():
        drive = os.path.splitdrive(real)[0]
        if drive and os.path.isdir(drive + os.sep):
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
        drive = os.path.splitdrive(os.path.abspath(path))[0]
        if drive and not os.path.isdir(drive + os.sep):
            raise PermissionError("Disk %s is not connected - plug the drive in, then reopen." % drive.upper())
        raise PermissionError("folder is outside the shared drives")
    if not os.path.isdir(real):
        raise FileNotFoundError("folder not found")
    entries = []
    with os.scandir(real) as it:
        for de in it:
            try:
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


def fs_zip(paths, name=""):
    """Zip the selected files/folders into a new archive beside them."""
    if not isinstance(paths, list) or not paths:
        raise ValueError("no items selected")
    sources = read_sources()
    chosen, skipped = [], []
    for raw in paths[:300]:
        real = inside_roots(str(raw or ""))
        if not real or not os.path.exists(real):
            skipped.append("%s: not found" % (os.path.basename(str(raw or "")) or raw))
            continue
        real = real.rstrip("\\/")
        if any(same_path(real, s["path"]) for s in sources):
            skipped.append("%s: this is a shared drive" % (os.path.basename(real) or real))
            continue
        chosen.append(real)
    if not chosen:
        raise ValueError(skipped[0] if skipped else "no items selected")
    parent = os.path.dirname(chosen[0])
    if not inside_roots(parent) or not os.path.isdir(parent):
        raise ValueError("cannot write a zip here")
    label = os.path.basename(parent.rstrip("\\/")) or "selected"
    if len(chosen) == 1:
        one = os.path.basename(chosen[0])
        label = one if os.path.isdir(chosen[0]) else (os.path.splitext(one)[0] or one)
    if name:
        name = safe_name(name)
        if not name.lower().endswith(".zip"):
            name += ".zip"
    else:
        name = (safe_name(label) if label else "selected") + ".zip"
    fd, tmp = tempfile.mkstemp(prefix=".homenas-zip-", suffix=".tmp", dir=parent)
    os.close(fd)
    added = 0
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            for real in chosen:
                if os.path.isdir(real):
                    base_dir = os.path.dirname(real)
                    for dirpath, dirnames, filenames in os.walk(real):
                        dirnames.sort()
                        filenames.sort()
                        rel_dir = os.path.relpath(dirpath, base_dir).replace(os.sep, "/")
                        if not dirnames and not filenames:
                            z.writestr(rel_dir.rstrip("/") + "/", b"")
                        for fn in filenames:
                            full = os.path.join(dirpath, fn)
                            arc = os.path.relpath(full, base_dir).replace(os.sep, "/")
                            try:
                                z.write(full, arc)
                                added += 1
                            except OSError:
                                skipped.append("%s: could not be read" % fn)
                else:
                    try:
                        z.write(real, os.path.basename(real))
                        added += 1
                    except OSError:
                        skipped.append("%s: could not be read" % os.path.basename(real))
        if added == 0 and not skipped:
            raise ValueError("nothing to zip")
        target = unique_target(parent, name)
        os.replace(tmp, target)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    entry = fs_entry(target)
    return {"ok": True, "entry": entry, "path": entry["path"], "name": entry["name"],
            "count": added, "skipped": skipped}


def peer_zip(host, paths, name=""):
    if _peer_is_self(host):
        return fs_zip(paths, name)
    body = json.dumps({"paths": paths if isinstance(paths, list) else [],
                       "name": name or ""}).encode("utf-8")
    req = urllib.request.Request(_peer_base(host) + "/api/fs/zip", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8", "replace"))
        except Exception:
            raise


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
    "photo": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic", ".avif",
              ".tif", ".tiff", ".jfif"},
    "video": {".mp4", ".webm", ".mkv", ".mov", ".avi", ".m4v", ".mpg", ".mpeg",
              ".wmv", ".flv", ".3gp", ".m2ts", ".mts", ".ts", ".vob"},
    "audio": {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus",
              ".wma", ".aiff", ".ape", ".m4b", ".amr", ".mid", ".midi", ".aif"},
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


def _walk_media(scan_dir, buckets, caps, seen_names, seen_paths, deadline):
    def full():
        return all(len(buckets[k]) >= caps[k] for k in caps)
    base_depth = scan_dir.rstrip("\\/").count(os.sep)
    for dirpath, dirnames, filenames in os.walk(scan_dir):
        if full() or time.time() > deadline:
            return
        rel_depth = dirpath.count(os.sep) - base_depth
        if rel_depth >= 6:
            dirnames[:] = []
        else:
            dirnames[:] = [d for d in dirnames
                           if not _skip_dir(d, os.path.join(dirpath, d))]
        for fn in filenames:
            if full():
                return
            ext = os.path.splitext(fn)[1].lower()
            kind = next((k for k, exts in MEDIA_EXT.items() if ext in exts), None)
            if kind is None or kind not in caps or len(buckets[kind]) >= caps[kind]:
                continue
            full_path = os.path.join(dirpath, fn)
            key = os.path.normcase(full_path)
            if key in seen_paths:
                continue
            try:
                st = os.stat(full_path)
            except OSError:
                continue
            if kind == "photo":
                if st.st_size < MIN_PHOTO_BYTES or SKIP_PHOTO_NAME.match(fn):
                    continue
            sig = (fn.lower(), st.st_size)
            if sig in seen_names:
                continue
            seen_paths.add(key)
            seen_names.add(sig)
            buckets[kind].append({"name": fn, "path": full_path, "size": st.st_size,
                                  "mtime": int(st.st_mtime), "ext": ext.lstrip(".")})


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
    if kind == "all":
        caps = {"photo": max(1, int(limit * 0.6)),
                "video": max(1, int(limit * 0.2))}
        caps["audio"] = max(1, limit - caps["photo"] - caps["video"])
    else:
        caps = {kind: max(1, limit)}
    started = time.time()
    deadline = started + budget
    buckets = {k: [] for k in caps}
    seen_names, seen_paths = set(), set()
    for home in _media_home_dirs(real, started + budget / 3):
        _walk_media(home, buckets, caps, seen_names, seen_paths, deadline)
        if time.time() > deadline:
            break
    if time.time() < deadline:
        _walk_media(real, buckets, caps, seen_names, seen_paths, deadline)
    found = [e for k in buckets for e in buckets[k]]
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
                "ip": d.get("ip", ""), "mac": d.get("mac", ""),
                "paired": d.get("paired", 0), "last": d.get("last", 0)}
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
                  "mac": _arp_ip_mac(ip or ""), "ua": str(ua or "")[:180], "token": token,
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
                mac = _arp_ip_mac(d["ip"]) if d["ip"] else ""
                if mac:
                    d["mac"] = mac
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


def pair_rename(device_id, name):
    name = re.sub(r"\s+", " ", str(name or "")).strip()[:40]
    if not name:
        return False
    with _pair_lock:
        data = _pair_load()
        for d in data["devices"]:
            if d.get("id") == device_id:
                d["name"] = name
                _pair_save(data)
                return True
    return False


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


def _arp_table():
    """MAC (12 hex, uppercase) -> LAN IPs listed in the OS ARP / neighbour table."""
    table = {}
    try:
        cmd = ["arp", "-a"] if IS_WIN else ["ip", "neigh"]
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=5, creationflags=0x08000000 if IS_WIN else 0)
        out = p.stdout.decode("mbcs" if IS_WIN else "utf-8", "replace")
        for ip, raw in re.findall(
                r"(\d+\.\d+\.\d+\.\d+)\s+((?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2})", out):
            key = re.sub(r"[^0-9A-Fa-f]", "", raw).upper()
            bucket = table.setdefault(key, [])
            if ip not in bucket:
                bucket.append(ip)
    except Exception:
        pass
    return table


def arp_ips(mac):
    want = re.sub(r"[^0-9a-f]", "", (mac or "").lower())
    if len(want) != 12:
        return []
    return list(_arp_table().get(want.upper(), []))


_TAILNET = ipaddress.ip_network("100.64.0.0/10")


def _is_lan_ip(ip):
    """True for the home LAN ranges, loopback, link-local and the Tailscale CGNAT range."""
    try:
        addr = ipaddress.ip_address(str(ip or "").strip())
    except ValueError:
        return False
    if addr.is_private or addr.is_loopback or addr.is_link_local:
        return True
    return addr.version == 4 and addr in _TAILNET


def _device_answers(ip):
    return bool(ip) and (ping(ip) or port_open(445, ip, 0.4) or port_open(139, ip, 0.4))


def _live_lan_ip(mac, table=None):
    """Current LAN address of a device's MAC: an ARP-table address that answers,
    else a host from the last LAN scan. devices.ini IPs go stale after a DHCP
    lease change, so always prefer what the machine answers on right now."""
    key = re.sub(r"[^0-9A-Fa-f]", "", mac or "").upper()
    if len(key) != 12:
        return ""
    for cand in (table if table is not None else _arp_table()).get(key, []):
        if _device_answers(cand):
            return cand
    for h in ((_lan_cache.get("data") or {}).get("hosts") or []):
        if re.sub(r"[^0-9A-Fa-f]", "", str(h.get("mac") or "")).upper() != key:
            continue
        cand = str(h.get("ip") or "")
        if cand and _device_answers(cand):
            return cand
    return ""


def _device_hosts():
    """devices.ini rows without any network probe: name, MAC and the configured
    host (IP literal or resolved name, '' when it does not resolve)."""
    rows = []
    for line in read_text(ROOT / "devices.ini").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, rest = line.split("=", 1)
        parts = [p.strip() for p in rest.split(",")]
        host = parts[1] if len(parts) > 1 and parts[1] else name.strip()
        ip = ""
        try:
            ip = socket.gethostbyname(host)
        except OSError:
            pass
        rows.append({"name": name.strip(), "mac": parts[0], "host": host, "ip": ip})
    return rows


def read_devices():
    devices = []
    seen = set()
    table = _arp_table()
    for d in _device_hosts():
        name, mac, host, ip = d["name"], d["mac"], d["host"], d["ip"]
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        if name.upper() == host_name().upper():
            devices.append({"name": name, "mac": mac, "online": True,
                            "ip": primary_ip() or ip})
            continue
        # The IP in devices.ini goes stale when the router hands out a new lease
        # (and a PC name can resolve to a 100.x Tailscale address). The ARP table
        # knows the live LAN address for this MAC, so trust that first.
        lan = _live_lan_ip(mac, table)
        online = bool(lan)
        if lan:
            ip = lan
        elif ping(host):
            online = True
            if not _is_lan_ip(ip):
                lan = _live_lan_ip(mac)  # the ping above refreshed the ARP table
                if lan:
                    ip = lan
        devices.append({"name": name, "mac": mac, "online": online, "ip": ip})
    return devices


def status_payload():
    port = engine_port()
    total, free, used_pct = memory_info()
    return {
        "ok": True,
        "version": VERSION,
        "host": host_name(),
        "hubPid": os.getpid(),
        "platform": "windows" if IS_WIN else "linux",
        "os": platform.system() + " " + platform.release(),
        "uptime": uptime_seconds(),
        "cpu": cpu_percent(),
        "memTotalMB": total,
        "memFreeMB": free,
        "memPct": used_pct,
        "ips": local_ips(),
        "ip": primary_ip(),
        "fbPort": port,
        "fbUp": port_open(port),
        "hubPort": HUB_PORT,
        "dlna": dlna_status(),
        "disks": list_disks(),
        "sources": read_sources(),
        "exposeAll": expose_all_enabled(),
        "devices": read_devices(),
        "phones": phones_public(),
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


# ---------------------------------------------------------------- dlna

DLNA_CFG = CONFIG / "dlna.ini"
DLNA_DEVICE_TYPE = "urn:schemas-upnp-org:device:MediaServer:1"
DLNA_CDS_TYPE = "urn:schemas-upnp-org:service:ContentDirectory:1"
DLNA_CLASS = {"video": "object.item.videoItem",
              "audio": "object.item.audioItem.musicTrack",
              "photo": "object.item.imageItem.photo"}
_ssdp_state = {"ok": False, "error": ""}
_ssdp_lock = threading.Lock()


def _ini(path):
    out = {}
    for line in read_text(path).splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip().lower()] = v.strip()
    return out


def dlna_config():
    c = _ini(DLNA_CFG)
    enabled = c.get("enabled", "yes").lower() not in ("no", "0", "false", "off")
    return {"enabled": enabled, "name": c.get("name") or host_name()}


def dlna_set(enabled=None, name=None):
    cur = dlna_config()
    if enabled is not None:
        cur["enabled"] = bool(enabled)
    if name:
        cur["name"] = str(name).strip()[:64]
    ensure_files()
    write_text(DLNA_CFG, "# HomeNAS media server (DLNA)\nenabled = %s\nname = %s\n" %
               ("yes" if cur["enabled"] else "no", cur["name"]))
    return cur


def dlna_uuid():
    p = CONFIG / "dlna.uuid"
    val = read_text(p).strip()
    if len(val) >= 8:
        return val
    val = str(uuid.uuid4())
    try:
        write_text(p, val)
    except Exception:
        pass
    return val


def dlna_status():
    cfg = dlna_config()
    with _ssdp_lock:
        ok, err = _ssdp_state["ok"], _ssdp_state["error"]
    return {"enabled": cfg["enabled"], "name": cfg["name"],
            "host": primary_ip(), "port": HUB_PORT,
            "description": "http://%s:%d/dlna/description.xml" % (primary_ip(), HUB_PORT),
            "ssdp": ok, "error": err}


def _xml(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;").replace("'", "&apos;"))


def _dlna_sources():
    return [s for s in read_sources() if s["exists"]]


def _dlna_entries(path, kind, limit=600):
    """Direct children of a folder: dirs plus media files of one kind."""
    out = []
    try:
        with os.scandir(path) as it:
            entries = sorted(it, key=lambda e: (not e.is_dir(), e.name.lower()))
    except OSError:
        return out
    for e in entries:
        if len(out) >= limit:
            break
        try:
            if e.is_dir():
                if _skip_dir(e.name, e.path):
                    continue
                oid = "d:%s:%s" % (kind or "", urllib.parse.quote(e.path, safe=""))
                out.append({"oid": oid, "title": e.name, "path": e.path,
                            "dir": True, "kind": kind, "size": 0})
            else:
                ext = os.path.splitext(e.name)[1].lower()
                kk = next((k for k, exts in MEDIA_EXT.items() if ext in exts), None)
                if not kk or (kind and kk != kind):
                    continue
                st = e.stat()
                out.append({"oid": "f:" + urllib.parse.quote(e.path, safe=""),
                            "title": e.name, "path": e.path, "dir": False,
                            "kind": kk, "size": st.st_size})
        except OSError:
            continue
    return out


def _dlna_children(oid):
    sources = _dlna_sources()
    if oid == "0":
        return [{"oid": "k:video", "title": "Videos", "dir": True, "kind": "video"},
                {"oid": "k:audio", "title": "Music", "dir": True, "kind": "audio"},
                {"oid": "k:photo", "title": "Photos", "dir": True, "kind": "photo"}], "0"
    if oid.startswith("k:"):
        kind = oid[2:]
        kids = [{"oid": "s:%s:%d" % (kind, i), "title": s["name"], "dir": True,
                 "kind": kind, "path": s["path"]} for i, s in enumerate(sources)]
        return kids, "0"
    if oid.startswith("s:"):
        _, kind, idx = oid.split(":")
        try:
            src = sources[int(idx)]
        except (IndexError, ValueError):
            return [], "0"
        return _dlna_entries(src["path"], kind), "k:" + kind
    if oid.startswith("d:"):
        _, kind, enc_path = oid.split(":", 2)
        real = inside_roots(urllib.parse.unquote(enc_path))
        if not real:
            return [], "0"
        return _dlna_entries(real, kind or None), oid
    return [], "0"


def _dlna_object(oid, parent, entry, host):
    if entry.get("dir"):
        return ('<container id="%s" parentID="%s" restricted="1" searchable="1">'
                '<dc:title>%s</dc:title><upnp:class>object.container.storageFolder</upnp:class>'
                "</container>" % (_xml(oid), _xml(parent), _xml(entry["title"])))
    path = entry["path"]
    kind = entry.get("kind") or "video"
    mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
    url = "http://%s:%d/dlna/media?path=%s" % (host, HUB_PORT,
                                               urllib.parse.quote(path, safe=""))
    return ('<item id="%s" parentID="%s" restricted="1"><dc:title>%s</dc:title>'
            '<upnp:class>%s</upnp:class><res protocolInfo="http-get:*:%s:*" size="%d">%s</res>'
            "</item>" % (_xml(oid), _xml(parent), _xml(entry["title"]),
                         DLNA_CLASS.get(kind, "object.item"), _xml(mime),
                         int(entry.get("size") or 0), _xml(url)))


def didl_browse(oid):
    host = primary_ip()
    entries, parent = _dlna_children(oid)
    didl = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">')
    didl += "".join(_dlna_object(e["oid"], oid, e, host) for e in entries)
    didl += "</DIDL-Lite>"
    return didl, len(entries), parent


def didl_metadata(oid):
    host = primary_ip()
    if oid == "0":
        return ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
                'xmlns:dc="http://purl.org/dc/elements/1.1/" '
                'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
                '<container id="0" parentID="-1" restricted="1"><dc:title>HomeNAS</dc:title>'
                "<upnp:class>object.container.storageFolder</upnp:class></container></DIDL-Lite>"), 1
    if oid.startswith("k:"):
        title = {"video": "Videos", "audio": "Music", "photo": "Photos"}.get(oid[2:], oid[2:])
        entry = {"dir": True, "title": title}
        parent = "0"
    elif oid.startswith("s:"):
        _, kind, idx = oid.split(":")
        try:
            src = _dlna_sources()[int(idx)]
            entry = {"dir": True, "title": src["name"]}
        except (IndexError, ValueError):
            return "<DIDL-Lite/>", 0
        parent = "k:" + kind
    elif oid.startswith(("d:", "f:")):
        real = inside_roots(urllib.parse.unquote(oid.split(":", 2)[-1]))
        if not real:
            return "<DIDL-Lite/>", 0
        is_dir = os.path.isdir(real)
        entry = {"dir": is_dir, "title": os.path.basename(real.rstrip("\\/")),
                 "path": real, "kind": None, "size": 0 if is_dir else os.path.getsize(real)}
        parent = "0"
    else:
        return "<DIDL-Lite/>", 0
    didl = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">')
    didl += _dlna_object(oid, parent, entry, host) + "</DIDL-Lite>"
    return didl, 1


DLNA_DESC = """<?xml version="1.0" encoding="utf-8"?>
<root xmlns="urn:schemas-upnp-org:device-1-0">
 <specVersion><major>1</major><minor>0</minor></specVersion>
 <device>
  <deviceType>{dtype}</deviceType>
  <friendlyName>{name}</friendlyName>
  <manufacturer>HomeNAS</manufacturer>
  <manufacturerURL>https://github.com/vikrang</manufacturerURL>
  <modelName>HomeNAS Media Server</modelName>
  <modelNumber>{version}</modelNumber>
  <UDN>uuid:{udn}</UDN>
  <serviceList>
   <service>
    <serviceType>{cds}</serviceType>
    <serviceId>urn:upnp-org:serviceId:ContentDirectory</serviceId>
    <SCPDURL>/dlna/cds.xml</SCPDURL>
    <controlURL>/dlna/cds/control</controlURL>
    <eventSubURL>/dlna/cds/event</eventSubURL>
   </service>
  </serviceList>
 </device>
</root>
"""

DLNA_SCPD = """<?xml version="1.0" encoding="utf-8"?>
<scpd xmlns="urn:schemas-upnp-org:service-1-0">
 <specVersion><major>1</major><minor>0</minor></specVersion>
 <actionList>
  <action>
   <name>Browse</name>
   <argumentList>
    <argument><name>ObjectID</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_ObjectID</relatedStateVariable></argument>
    <argument><name>BrowseFlag</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_BrowseFlag</relatedStateVariable></argument>
    <argument><name>Filter</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_Filter</relatedStateVariable></argument>
    <argument><name>StartingIndex</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_Index</relatedStateVariable></argument>
    <argument><name>RequestedCount</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_Count</relatedStateVariable></argument>
    <argument><name>SortCriteria</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_SortCriteria</relatedStateVariable></argument>
    <argument><name>Result</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_Result</relatedStateVariable></argument>
    <argument><name>NumberReturned</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_Count</relatedStateVariable></argument>
    <argument><name>TotalMatches</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_Count</relatedStateVariable></argument>
    <argument><name>UpdateID</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_UpdateID</relatedStateVariable></argument>
   </argumentList>
  </action>
  <action>
   <name>GetSearchCapabilities</name>
   <argumentList><argument><name>SearchCaps</name><direction>out</direction><relatedStateVariable>SearchCapabilities</relatedStateVariable></argument></argumentList>
  </action>
  <action>
   <name>GetSortCapabilities</name>
   <argumentList><argument><name>SortCaps</name><direction>out</direction><relatedStateVariable>SortCapabilities</relatedStateVariable></argument></argumentList>
  </action>
  <action>
   <name>GetSystemUpdateID</name>
   <argumentList><argument><name>Id</name><direction>out</direction><relatedStateVariable>SystemUpdateID</relatedStateVariable></argument></argumentList>
  </action>
 </actionList>
 <serviceStateTable>
  <stateVariable sendEvents="no"><name>A_ARG_TYPE_ObjectID</name><dataType>string</dataType></stateVariable>
  <stateVariable sendEvents="no"><name>A_ARG_TYPE_BrowseFlag</name><dataType>string</dataType><allowedValueList><allowedValue>BrowseMetadata</allowedValue><allowedValue>BrowseDirectChildren</allowedValue></allowedValueList></stateVariable>
  <stateVariable sendEvents="no"><name>A_ARG_TYPE_Filter</name><dataType>string</dataType></stateVariable>
  <stateVariable sendEvents="no"><name>A_ARG_TYPE_SortCriteria</name><dataType>string</dataType></stateVariable>
  <stateVariable sendEvents="no"><name>A_ARG_TYPE_Index</name><dataType>ui4</dataType></stateVariable>
  <stateVariable sendEvents="no"><name>A_ARG_TYPE_Count</name><dataType>ui4</dataType></stateVariable>
  <stateVariable sendEvents="no"><name>A_ARG_TYPE_UpdateID</name><dataType>ui4</dataType></stateVariable>
  <stateVariable sendEvents="no"><name>A_ARG_TYPE_Result</name><dataType>string</dataType></stateVariable>
  <stateVariable sendEvents="no"><name>SearchCapabilities</name><dataType>string</dataType></stateVariable>
  <stateVariable sendEvents="no"><name>SortCapabilities</name><dataType>string</dataType></stateVariable>
  <stateVariable sendEvents="no"><name>SystemUpdateID</name><dataType>ui4</dataType></stateVariable>
 </serviceStateTable>
</scpd>
"""


def dlna_soap(body, host):
    m = re.search(r"<(?:\w+:)?(\w+)>", body)
    action = m.group(1) if m else ""
    fetch = "BrowseMetadata" in body
    oid = "0"
    mo = re.search(r"<(?:\w+:)?ObjectID>([^<]*)</", body)
    if mo and mo.group(1).strip():
        oid = mo.group(1).strip()
    if fetch:
        result, count = didl_metadata(oid)
    else:
        result, count, _ = didl_browse(oid)
    if action == "GetSearchCapabilities":
        return ('<u:GetSearchCapabilitiesResponse xmlns:u="%s"><SearchCaps></SearchCaps>'
                "</u:GetSearchCapabilitiesResponse>" % DLNA_CDS_TYPE)
    if action == "GetSortCapabilities":
        return ('<u:GetSortCapabilitiesResponse xmlns:u="%s"><SortCaps>dc:title</SortCaps>'
                "</u:GetSortCapabilitiesResponse>" % DLNA_CDS_TYPE)
    if action == "GetSystemUpdateID":
        return ('<u:GetSystemUpdateIDResponse xmlns:u="%s"><Id>1</Id>'
                "</u:GetSystemUpdateIDResponse>" % DLNA_CDS_TYPE)
    return ('<u:BrowseResponse xmlns:u="%s"><Result>%s</Result>'
            "<NumberReturned>%d</NumberReturned><TotalMatches>%d</TotalMatches>"
            "<UpdateID>1</UpdateID></u:BrowseResponse>" % (DLNA_CDS_TYPE, _xml(result), count, count))


SSDP_GROUP = "239.255.255.250"
SSDP_PORT = 1900


def _ssdp_ip_for(remote):
    ips = local_ips()
    prefix = remote.rsplit(".", 1)[0]
    for ip in ips:
        if ip.rsplit(".", 1)[0] == prefix:
            return ip
    return ips[0] if ips else "127.0.0.1"


def _ssdp_headers(u, ip, st):
    loc = "http://%s:%d/dlna/description.xml" % (ip, HUB_PORT)
    return ("LOCATION: %s\r\nSERVER: Windows/10 UPnP/1.0 HomeNAS/%s\r\n"
            "ST: %s\r\nUSN: uuid:%s::%s\r\n" % (loc, VERSION, st, u, st))


class DlnaAdvertiser(threading.Thread):
    daemon = True

    def run(self):
        u = dlna_uuid()
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("", SSDP_PORT))
        except OSError as e:
            with _ssdp_lock:
                _ssdp_state["error"] = "UDP 1900 busy: %s" % e
            log("SSDP bind failed: %r" % e)
            return
        joined = []
        for ip in local_ips():
            try:
                mreq = socket.inet_aton(SSDP_GROUP) + socket.inet_aton(ip)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
                joined.append(ip)
            except OSError:
                pass
        with _ssdp_lock:
            _ssdp_state["ok"] = True
            _ssdp_state["error"] = "" if joined else "joined no interfaces"
        log("SSDP listening on %s" % (", ".join(joined) or "no interface"))
        last = 0.0
        while True:
            if not dlna_config()["enabled"]:
                time.sleep(2)
                continue
            now = time.time()
            if now - last > 240:
                self._notify(u, joined)
                last = now
            try:
                sock.settimeout(1.0)
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                continue
            text = data.decode("latin-1", "replace")
            if not text.startswith("M-SEARCH"):
                continue
            st = ""
            m = re.search(r"(?im)^ST:\s*(\S+)", text)
            if m:
                st = m.group(1).strip()
            known = ("ssdp:all", "upnp:rootdevice", "uuid:" + u, DLNA_DEVICE_TYPE)
            if st not in known:
                continue
            ip = _ssdp_ip_for(addr[0])
            targets = ["upnp:rootdevice", "uuid:" + u, DLNA_DEVICE_TYPE] if st == "ssdp:all" else [st]
            for t in targets:
                msg = ("HTTP/1.1 200 OK\r\nCACHE-CONTROL: max-age=1800\r\n"
                       "DATE: %s\r\nEXT:\r\n%s\r\n" %
                       (time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime()),
                        _ssdp_headers(u, ip, t)))
                try:
                    sock.sendto(msg.encode(), addr)
                except OSError:
                    pass

    def _notify(self, u, joined):
        sts = ["upnp:rootdevice", "uuid:" + u, DLNA_DEVICE_TYPE]
        try:
            out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            out.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        except OSError:
            return
        for ip in joined:
            try:
                out.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                               socket.inet_aton(ip))
            except OSError:
                pass
            for st in sts:
                msg = ("NOTIFY * HTTP/1.1\r\nHOST: %s:%d\r\nCACHE-CONTROL: max-age=1800\r\n"
                       "NT: %s\r\nNTS: ssdp:alive\r\n%s\r\n" %
                       (SSDP_GROUP, SSDP_PORT, st, _ssdp_headers(u, ip, st)))
                try:
                    out.sendto(msg.encode(), (SSDP_GROUP, SSDP_PORT))
                except OSError:
                    pass
        out.close()


_advertiser = None


def start_dlna():
    global _advertiser
    if _advertiser is None:
        _advertiser = DlnaAdvertiser()
        _advertiser.start()


# ---------------------------------------------------------------- lan scan

_lan_cache = {"ts": 0.0, "data": None}
_lan_lock = threading.Lock()
ARP_RE = re.compile(r"(\d+\.\d+\.\d+\.\d+)\s+([0-9a-fA-F]{2}(?:[:-][0-9a-fA-F]{2}){5})\s+(\w+)", re.I)


def _arp_ip_mac(ip):
    for hi, mac in _arp_rows():
        if hi == ip:
            return mac
    return ""


_iphlpapi_lib = None


def _iphlpapi():
    """Shared iphlpapi.dll handle for the spawn-free ICMP/ARP helpers (Windows only)."""
    global _iphlpapi_lib
    if _iphlpapi_lib is None:
        lib = ctypes.WinDLL("iphlpapi")
        lib.IcmpCreateFile.restype = ctypes.c_void_p
        lib.IcmpSendEcho.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint16,
                                     ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
        lib.IcmpSendEcho.restype = ctypes.c_uint32
        lib.IcmpCloseHandle.argtypes = [ctypes.c_void_p]
        lib.GetIpNetTable.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_int]
        lib.GetIpNetTable.restype = ctypes.c_uint32
        _iphlpapi_lib = lib
    return _iphlpapi_lib


def _icmp_echo(ip, wait=400):
    """One ICMP echo via IcmpSendEcho: no process spawn, a few ms for live hosts.
    Returns True/False, or None when the fast path is unavailable (caller falls back)."""
    try:
        lib = _iphlpapi()
        addr = struct.unpack("<I", socket.inet_aton(ip))[0]
        h = lib.IcmpCreateFile()
        if not h:
            return None
        try:
            buf = ctypes.create_string_buffer(128)
            n = lib.IcmpSendEcho(h, addr, None, 0, None, buf, len(buf), int(wait))
            if not n:
                return False
            return struct.unpack_from("<I", buf.raw, 4)[0] == 0  # reply Status == IP_SUCCESS
        finally:
            lib.IcmpCloseHandle(h)
    except Exception:
        return None


def _arp_rows_win():
    """IPv4 neighbour table straight from GetIpNetTable (dynamic entries only).
    Returns a list of (ip, mac) or None when unavailable (caller falls back to arp -a)."""
    try:
        lib = _iphlpapi()
        size = ctypes.c_uint32(0)
        if lib.GetIpNetTable(None, ctypes.byref(size), 0) != 122 or size.value < 4:
            return None
        buf = ctypes.create_string_buffer(size.value + 256)
        size = ctypes.c_uint32(len(buf))
        if lib.GetIpNetTable(buf, ctypes.byref(size), 0) != 0:
            return None
        raw = buf.raw
        count = struct.unpack_from("<I", raw, 0)[0]
        rows = []
        for i in range(count):
            off = 4 + i * 24  # MIB_IPNETROW: dwIndex, dwPhysAddrLen, bPhysAddr[8], dwAddr, dwType
            if off + 24 > len(raw):
                break
            plen = struct.unpack_from("<I", raw, off + 4)[0]
            addr, typ = struct.unpack_from("<II", raw, off + 16)
            if plen != 6 or typ != 3:  # dynamic, real MAC
                continue
            mac = raw[off + 8:off + 14]
            rows.append((socket.inet_ntoa(struct.pack("<I", addr)),
                         "-".join("%02X" % b for b in mac)))
        return rows
    except Exception:
        return None


def _arp_rows():
    rows = []
    if IS_WIN:
        fast = _arp_rows_win()
        if fast is not None:
            return fast
    try:
        if IS_WIN:
            cmd = ["arp", "-a"]
            flags = 0x08000000
        else:
            cmd = ["ip", "neigh"]
            flags = 0
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=6, creationflags=flags)
        out = p.stdout.decode("mbcs" if IS_WIN else "utf-8", "replace")
        for line in out.splitlines():
            m = ARP_RE.search(line)
            if m and m.group(3).lower() in ("dynamic", "reachable", "stale", "delay", "probe"):
                rows.append((m.group(1), m.group(2).upper().replace(":", "-")))
    except Exception:
        pass
    return rows


def _nbt_name(ip):
    if not IS_WIN:
        return ""
    try:
        p = subprocess.run(["nbtstat", "-A", ip], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=1.5,
                           creationflags=0x08000000)
        out = p.stdout.decode("mbcs", "replace")
        m = re.search(r"^\s*(\S+?)<00>\s+UNIQUE", out, re.M)
        if m and m.group(1).upper() != host_name().upper():
            return m.group(1).strip()
    except Exception:
        pass
    return ""


PROBE_PORTS = (445, 3389, 631, 9100, 515, 8090, 80, 443,
               554, 8000, 37777, 34567)


def _probe_ports(ip, timeout=0.3):
    """Return (open ports, answered). A host that is up answers a closed port
    with RST in a few ms, so a refused connect still proves it is alive; only
    silent timeouts mean dead or firewalled."""
    open_ports = []
    answered = False
    def one(port):
        s = socket.socket()
        s.settimeout(timeout)
        try:
            s.connect((ip, port))
            return port, True, True
        except ConnectionRefusedError:
            return port, False, True
        except OSError:
            return port, False, False
        finally:
            s.close()
    with ThreadPoolExecutor(len(PROBE_PORTS)) as ex:
        for port, is_open, ok in ex.map(one, PROBE_PORTS):
            if is_open:
                open_ports.append(port)
            if ok:
                answered = True
    return open_ports, answered


def _arp_blip(subnet, arp, duration=0.9):
    """Kick the ARP cache: a UDP datagram to every address in the /24 makes the
    kernel ARP for each one and every live device answers. Reading the ARP table
    afterwards is far faster than spawning 254 pings."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    except OSError:
        return
    try:
        for i in range(1, 255):
            try:
                s.sendto(b"\x00", ("%s.%d" % (subnet, i), 9))
            except OSError:
                pass
    finally:
        s.close()
    deadline = time.time() + duration
    stable = 0
    prev = len(arp)
    while time.time() < deadline:
        time.sleep(0.12)
        arp.update(dict(_arp_rows()))
        if len(arp) == prev:
            stable += 1
            if stable >= 2:
                break
        else:
            stable = 0
        prev = len(arp)


def _ping_quiet(ip, wait=400):
    if IS_WIN:
        ok = _icmp_echo(ip, wait)
        if ok is not None:
            return ok
    try:
        if IS_WIN:
            cmd = ["ping", "-n", "1", "-w", str(wait), ip]
            flags = 0x08000000
        else:
            cmd = ["ping", "-c", "1", "-W", "1", ip]
            flags = 0
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=2, creationflags=flags)
        out = p.stdout.decode("ascii", "ignore").lower()
        return p.returncode == 0 and "ttl=" in out
    except Exception:
        return False


_OUI = None
_OUI_LOCK = threading.Lock()
_VENDOR_NOISE = re.compile(
    r"(?i)[,\.\s]*\b(co\.,?\s*ltd|coltd|inc|corp|corporation|company|llc|ltd|limited|"
    r"gmbh(\s*&\s*co\.?\s*kg)?|b\.?v|s\.?a|s\.?p\.?a|pty\.?\s*ltd|pte\.?\s*ltd)\.?$")


def _oui_table():
    global _OUI
    if _OUI is None:
        with _OUI_LOCK:
            if _OUI is None:
                table = {}
                try:
                    with open(Path(__file__).resolve().parent / "oui.csv", encoding="utf-8",
                              errors="replace") as f:
                        for line in f:
                            if line.startswith("#"):
                                continue
                            prefix, sep, vendor = line.rstrip("\n").partition(",")
                            if sep and len(prefix) == 6:
                                table[prefix.upper()] = vendor.strip()
                except Exception:
                    pass
                _OUI = table
    return _OUI


def oui_vendor(mac):
    clean = re.sub(r"[^0-9A-Fa-f]", "", mac or "").upper()
    if len(clean) < 6:
        return ""
    name = _oui_table().get(clean[:6], "")
    if not name:
        return ""
    name = _VENDOR_NOISE.sub("", name).strip(" ,.")
    if len(name) > 30:
        cut = name.rfind(" ", 0, 30)
        name = name[:cut if cut > 12 else 30].rstrip(" ,-") + "…"
    return name


LAN_HOSTS_FILE = ROOT / "data" / "lan_hosts.json"


def _lan_memory_load():
    try:
        data = json.loads(LAN_HOSTS_FILE.read_text(encoding="utf-8"))
        rows = data.get("hosts") if isinstance(data, dict) else data
        out = {}
        for r in rows or []:
            if isinstance(r, dict) and r.get("key"):
                out[str(r["key"])] = r
        return out
    except Exception:
        return {}


def _lan_memory_save(rows):
    try:
        LAN_HOSTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = LAN_HOSTS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"hosts": list(rows.values())}, indent=1), encoding="utf-8")
        tmp.replace(LAN_HOSTS_FILE)
    except Exception:
        pass


def _norm_mac(m):
    return re.sub(r"[^0-9A-Fa-f]", "", str(m or "")).upper()


def _lan_host_key(h):
    name = str(h.get("hostname") or "").strip().lower()
    if name and name != h.get("ip"):
        return "name:" + name
    mac = _norm_mac(h.get("mac"))
    return "mac:" + mac if mac else "ip:" + str(h.get("ip") or "")


# ------------------------------------------------ CCTV cameras on the LAN
# The LAN scan recognises cameras, DVRs and NVRs without logging in to them:
# a camera-ish network vendor, the service ports CCTV gear listens on, or the
# web page it serves (Dahua, Hikvision, Huawei-style IPC UIs, ...).
CAMERA_PORTS = (554, 8000, 37777, 34567)
CAMERA_VENDOR_NAMES = (
    ("dahua", "Dahua"), ("hikvision", "Hikvision"), ("ezviz", "EZVIZ"),
    ("imou", "Imou"), ("uniview", "Uniview"), ("reolink", "Reolink"),
    ("amcrest", "Amcrest"), ("annke", "Annke"), ("swann", "Swann"),
    ("lorex", "Lorex"), ("xiongmai", "Xiongmai"), ("tiandy", "Tiandy"),
    ("jovision", "Jovision"), ("cp plus", "CP Plus"), ("cpplus", "CP Plus"),
    ("vstarcam", "VStarcam"), ("wansview", "Wansview"), ("foscam", "Foscam"),
    ("hanwha", "Hanwha"), ("wisenet", "Wisenet"), ("geovision", "GeoVision"),
)
CAMERA_HTTP_SIGS = (
    # lower-cased page / header needles -> camera brand
    (b"baseproj", "Dahua"),               # Dahua web UI ("WEB SERVICE")
    (b"realmonitor", "Dahua"),            # Dahua RTSP/playback pages
    (b"doc/page/login.asp", "Hikvision"),
    (b"/isapi/", "Hikvision"),
    (b"webpages/login.html", "IP camera"),  # Huawei / HiSilicon style IPC UI
    (b"cloud_ui_newvi", "IP camera"),
    (b"reolink", "Reolink"),
    (b"uniview", "Uniview"),
    (b"xiongmai", "Xiongmai"),
)


def _camera_vendor_brand(vendor):
    low = str(vendor or "").lower()
    for needle, name in CAMERA_VENDOR_NAMES:
        if needle in low:
            return name
    return ""


def _camera_http_peek(ip, path="/", timeout=1.0, limit=6000):
    """Tiny GET against a LAN device; returns (status, headers_lower, body) or None."""
    req = urllib.request.Request("http://%s%s" % (ip, path),
                                 headers={"User-Agent": "HomeNAS-LAN-scan"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return int(getattr(r, "status", 200) or 200), str(r.headers or "").lower(), r.read(limit)
    except urllib.error.HTTPError as e:
        try:
            body = e.read(limit)
        except Exception:
            body = b""
        return int(e.code), str(e.headers or "").lower(), body or b""
    except Exception:
        return None


def camera_probe(ip, ports, vendor=""):
    """Work out whether a LAN host is a CCTV camera / DVR / NVR. Never logs in.
    Returns {"brand", "via"} or None."""
    ports = set(ports or ())
    cam_ports = [p for p in CAMERA_PORTS if p in ports]
    web = 80 in ports
    brand = _camera_vendor_brand(vendor)
    body = b""
    page = _camera_http_peek(ip, "/") if web else None
    if page:
        _code, headers, body = page
        if "uc-httpd" in headers:
            return {"brand": brand or "Xiongmai", "via": "web page"}
        lowb = body[:4000].lower()
        for needle, name in CAMERA_HTTP_SIGS:
            if needle in lowb:
                return {"brand": brand or name, "via": "web page"}
    # Unknown or empty web page: try the most common snapshot endpoints.
    if web and (not page or len(body) < 500):
        snap = _camera_http_peek(ip, "/cgi-bin/snapshot.cgi", timeout=0.9, limit=64)
        if snap:
            code, headers, _b = snap
            if (code == 200 and "image/" in headers) or (code == 401 and "www-authenticate" in headers):
                return {"brand": brand or "Dahua-compatible", "via": "snapshot.cgi"}
        isapi = _camera_http_peek(ip, "/ISAPI/System/deviceInfo", timeout=0.9, limit=600)
        if isapi:
            code, headers, b2 = isapi
            if (code == 401 and "www-authenticate" in headers) or \
                    (code == 200 and b"deviceinfo" in b2[:600].lower()):
                return {"brand": brand or "Hikvision", "via": "ISAPI"}
    if brand:
        return {"brand": brand, "via": "vendor"}
    if 37777 in ports:
        return {"brand": "Dahua-compatible", "via": "port 37777"}
    if 34567 in ports:
        return {"brand": "Xiongmai-compatible", "via": "port 34567"}
    if not cam_ports:
        return None
    if web and page and len(body) >= 500:
        return None  # a real web app on 80; RTSP/8000 alone is not enough
    if 554 in ports or 8000 in ports:
        return {"brand": "IP camera", "via": "port %d" % (554 if 554 in ports else 8000)}
    return None


def lan_scan(force=False):
    t0 = time.time()
    with _lan_lock:
        if not force and _lan_cache["data"] and time.time() - _lan_cache["ts"] < 20:
            return _lan_cache["data"]
    ips = local_ips()
    primary = ips[0] if ips else ""
    subnet = ".".join(primary.split(".")[:3]) if primary else ""
    prefix = subnet + "." if subnet else ""
    arp = {ip: mac for ip, mac in _arp_rows()}
    if subnet:
        _arp_blip(subnet, arp)
    t_arp = time.time()
    alive = {ip for ip in arp if not prefix or ip.startswith(prefix)}
    if primary:
        alive.add(primary)
    def build(ip):
        ports, answered = _probe_ports(ip)
        self_ip = ip == primary
        # ARP can hold a powered-off host for a couple of minutes; confirm it
        # still answers a ping before listing it.
        if not answered and not self_ip and not _ping_quiet(ip, 350):
            return None
        name = ""
        if 8090 in ports and not self_ip:
            try:
                st = _peer_json("http://%s:%d/api/whoami" % (ip, HUB_PORT), timeout=0.8)
                nm = str(st.get("host") or "").strip()
                if nm and nm.lower() != host_name().lower():
                    name = nm
            except Exception:
                pass
        vendor = oui_vendor(arp.get(ip, ""))
        kind = "device"
        cam = None
        if 631 in ports or 9100 in ports or 515 in ports:
            kind = "printer"
        elif self_ip:
            kind = "nas"
        elif 8090 in ports:
            kind = "nas"
        elif 3389 in ports:
            kind = "pc"
        elif 445 in ports or 139 in ports:
            kind = "file"
        else:
            try:
                cam = camera_probe(ip, ports, vendor)
            except Exception:
                cam = None
            if cam:
                kind = "camera"
            elif 80 in ports or 443 in ports:
                kind = "gateway"
        host = {"ip": ip, "mac": arp.get(ip, ""), "name": name or ip,
                "hostname": name, "kind": kind, "ports": sorted(ports),
                "vendor": vendor, "this": self_ip}
        if cam:
            host["camera"] = cam
        return host
    with ThreadPoolExecutor(24) as ex:
        hosts = [h for h in ex.map(build, sorted(alive, key=lambda x: int(x.rsplit(".", 1)[-1]))) if h]
    t_hosts = time.time()
    for h in hosts:
        if h["this"]:
            h["name"] = host_name()
            h["hostname"] = host_name()
            if not h["mac"]:
                h["mac"] = local_mac(primary) or ""
            if h["mac"] and not h["vendor"]:
                h["vendor"] = oui_vendor(h["mac"])
    by_mac = {_norm_mac(h["mac"]): h for h in hosts if h["mac"]}
    by_ip = {h["ip"]: h for h in hosts}
    for d in _pair_load().get("devices", []):
        name = re.sub(r"\s+", " ", str(d.get("name") or "")).strip() or "Android phone"
        h = by_mac.get(_norm_mac(d.get("mac"))) or by_ip.get(str(d.get("ip") or ""))
        if h is None:
            ip = str(d.get("ip") or "")
            if not ip:
                continue
            h = {"ip": ip, "mac": d.get("mac") or "", "name": name, "hostname": name,
                 "kind": "phone", "ports": [], "vendor": oui_vendor(d.get("mac") or ""),
                 "this": False, "paired": name, "away": True}
            hosts.append(h)
            by_ip[ip] = h
        else:
            h["kind"] = "phone"
            h["paired"] = name
            if not h.get("hostname"):
                h["name"] = h["hostname"] = name
            if not h.get("mac") and d.get("mac"):
                h["mac"] = d.get("mac")
    hosts.sort(key=lambda h: (int(h["ip"].rsplit(".", 1)[-1])
                              if h["ip"].count(".") == 3 and h["ip"].rsplit(".", 1)[-1].isdigit() else 999))
    # Remember machines that answer the hub port; ones missing from this scan
    # are returned as "offline" so the sidebar can show them with a red dot.
    now = int(time.time())
    mem = _lan_memory_load()
    seen_keys = set()
    online_ips = set()
    for h in hosts:
        if h.get("paired"):
            continue
        online_ips.add(h["ip"])
        if h["this"] or h["kind"] not in ("pc", "nas", "file") or 8090 not in h["ports"]:
            continue
        key = _lan_host_key(h)
        seen_keys.add(key)
        mem[key] = {"key": key, "name": h["hostname"] or h["name"], "ip": h["ip"],
                    "mac": h["mac"], "kind": h["kind"], "vendor": h["vendor"],
                    "lastSeen": now}
    local_macs = {_norm_mac(h["mac"]) for h in hosts if h["this"] and h["mac"]}
    if not local_macs:
        local_macs = {_norm_mac(local_mac(primary))}
    local_ips_now = set(ips) | {primary}
    offline = []
    for key, e in list(mem.items()):
        if key in seen_keys:
            continue
        mac = _norm_mac(e.get("mac"))
        ip = str(e.get("ip") or "")
        if ip in local_ips_now or ip in online_ips or (mac and mac in local_macs):
            mem.pop(key, None)
            continue
        if now - int(e.get("lastSeen") or 0) > 30 * 86400:
            mem.pop(key, None)
            continue
        offline.append({"key": key, "name": e.get("name") or ip, "hostname": e.get("name") or "",
                        "ip": ip, "mac": e.get("mac") or "", "kind": e.get("kind") or "pc",
                        "vendor": e.get("vendor") or "", "lastSeen": int(e.get("lastSeen") or 0),
                        "online": False})
    offline.sort(key=lambda e: -e["lastSeen"])
    if mem or LAN_HOSTS_FILE.exists():
        _lan_memory_save(mem)
    t_end = time.time()
    data = {"subnet": subnet + ".0/24" if subnet else "",
            "scanned": now, "hosts": hosts, "offline": offline,
            "took": round(t_end - t0, 2),
            "phases": {"arp": round(t_arp - t0, 2), "hosts": round(t_hosts - t_arp, 2),
                       "rest": round(t_end - t_hosts, 2)}}
    with _lan_lock:
        _lan_cache["ts"] = time.time()
        _lan_cache["data"] = data
    return data


# ---------------------------------------------------------------- updates

UPDATE_FEED = "https://raw.githubusercontent.com/vikrang/HomeNAS-Final/main/HomeNAS/version.json"
_update_cache = {"ts": 0.0, "data": None, "best": None}
_update_lock = threading.Lock()


def _ver_tuple(v):
    parts = [int(x) for x in re.findall(r"\d+", str(v))[:4]]
    return tuple(parts + [0] * (4 - len(parts)))


def _fetch_json(url, timeout=3):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "HomeNAS/" + VERSION})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


def update_info():
    return {"ok": True, "version": VERSION, "host": host_name(),
            "hubPort": HUB_PORT, "zip": "http://%s:%d/download/HomeNAS.zip"
            % (primary_ip(), HUB_PORT)}


def _git_view(g):
    head = g.get("head") or {}
    return {"ok": bool(g.get("ok")), "available": bool(g.get("available")),
            "sha": head.get("sha") or "", "short": (head.get("sha") or "")[:7],
            "version": head.get("version") or "", "date": head.get("date") or "",
            "message": head.get("message") or "", "checked": g.get("checked") or 0,
            "error": g.get("error") or ""}


def _update_payload(best, git, now):
    source, url, zip_url = best["label"], best["url"], best["zip"]
    latest = best["version"]
    if git["available"]:
        hv = git["version"]
        if hv and _ver_tuple(hv) > _ver_tuple(latest):
            latest = hv
        source = "GitHub main"
        url = "https://github.com/vikrang/HomeNAS-Final/commits/main"
        zip_url = ""
    update = _ver_tuple(latest) > _ver_tuple(VERSION) or git["available"]
    key = ("git-" + git["sha"]) if (git["available"] and git["sha"]) else latest
    return {"ok": True, "current": VERSION, "latest": latest,
            "update": update, "source": source, "url": url, "zip": zip_url,
            "key": key, "git": git, "auto": autoupdate.state_view(),
            "checked": int(now)}


def update_check(force=False):
    with _update_lock:
        now = time.time()
        if not force and _update_cache["data"] and now - _update_cache["ts"] < 600:
            best = _update_cache["best"]
            if best is None:
                return _update_cache["data"]
            # The cached answer may predate an auto-update finishing (or an
            # opt-out), so re-read the local state on every cached call; this
            # is cheap and the git check itself stays cached.
            try:
                git = _git_view(autoupdate.check(False))
            except Exception as e:
                git = _git_view({"ok": False, "error": str(e) or e.__class__.__name__})
            data = _update_payload(best, git, now)
            _update_cache["data"] = data
            return data
        best = {"version": VERSION, "label": host_name(), "url": "", "zip": ""}
        feed = _fetch_json(UPDATE_FEED)
        if feed and feed.get("version"):
            cand = {"version": str(feed["version"]), "label": "GitHub",
                    "url": "https://github.com/vikrang/HomeNAS-Final",
                    "zip": feed.get("zip") or ""}
            if _ver_tuple(cand["version"]) > _ver_tuple(best["version"]):
                best = cand
        try:
            hosts = [h for h in lan_scan(False).get("hosts", [])
                     if h.get("ip") and not h.get("this") and 8090 in (h.get("ports") or [])]
        except Exception:
            hosts = []

        def probe(h):
            d = _fetch_json("http://%s:8090/update.json" % h["ip"], timeout=2)
            if d and d.get("version"):
                ip = h["ip"]
                return {"version": str(d["version"]),
                        "label": d.get("host") or h.get("name") or ip,
                        "url": "http://%s:8090/" % ip,
                        "zip": "http://%s:8090/download/HomeNAS.zip" % ip}
            return None

        if hosts:
            with ThreadPoolExecutor(12) as ex:
                for cand in ex.map(probe, hosts):
                    if cand and _ver_tuple(cand["version"]) > _ver_tuple(best["version"]):
                        best = cand
        # Git check: the newest commit on GitHub main is the live build.
        try:
            git = _git_view(autoupdate.check(force))
        except Exception as e:
            git = _git_view({"ok": False, "error": str(e) or e.__class__.__name__})
        data = _update_payload(best, git, now)
        _update_cache["ts"] = now
        _update_cache["best"] = best
        _update_cache["data"] = data
        return data


# ---------------------------------------------------------------- auto update
# Every hub checks GitHub main (vikrang/HomeNAS-Final) every few hours and
# updates itself: download tarball -> stage -> hub exits -> hub/autoupdate.py
# swaps the files (never data/, config/, Shares/, devices.ini), starts the
# hub again and rolls back if it does not come up.
AUTO_CHECK_EVERY = 6 * 3600
_auto_job = {"busy": False}
_auto_job_lock = threading.Lock()


def auto_update_status():
    try:
        return autoupdate.state_view()
    except Exception as e:
        return {"enabled": False, "error": str(e)}


def auto_update_set(enabled):
    autoupdate.set_enabled(bool(enabled))
    log("auto-update %s" % ("enabled" if enabled else "disabled"))
    _update_cache["ts"] = 0
    return autoupdate.state_view()


def auto_update_apply(head=None):
    """Start downloading + restarting into GitHub main; answers at once."""
    with _auto_job_lock:
        if _auto_job["busy"]:
            return {"ok": True, "busy": True, "message": "An update is already running"}
        _auto_job["busy"] = True
    try:
        if head is None:
            head = autoupdate.fetch_head()
        if not head.get("ok"):
            raise RuntimeError(head.get("error") or "GitHub did not answer")
        st = autoupdate.state_load()
        if head.get("sha") and st.get("sha") == head["sha"]:
            with _auto_job_lock:
                _auto_job["busy"] = False
            return {"ok": True, "upToDate": True,
                    "message": "Already on the live version (v%s, %s)"
                               % (VERSION, head["sha"][:7])}
        threading.Thread(target=_auto_apply_worker, args=(head,), daemon=True,
                         name="auto-update-apply").start()
        return {"ok": True, "started": True, "sha": head.get("sha") or "",
                "message": "Downloading the live build from GitHub…"}
    except Exception as e:
        with _auto_job_lock:
            _auto_job["busy"] = False
        return {"ok": False, "error": str(e) or e.__class__.__name__}


def _auto_apply_worker(head):
    ok = False
    try:
        sha = head.get("sha") or ""
        ref = sha or "main"
        autoupdate.set_phase("downloading", "Downloading the live build from GitHub…")
        log("auto-update: downloading %s" % (sha[:12] or "main"))
        stage = autoupdate.download_and_stage(ref)
        plan = {"sha": sha, "ref": ref, "version": stage.get("version") or "",
                "stage": str(stage["dir"]), "port": HUB_PORT, "pid": os.getpid(),
                "root": str(ROOT), "oldSha": autoupdate.state_load().get("sha") or "",
                "oldVersion": VERSION, "created": int(time.time())}
        autoupdate.write_plan(plan)
        autoupdate.set_phase("restarting", "Restarting into the new version…")
        autoupdate.spawn_runner(autoupdate.PLAN)
        log("auto-update: runner started, hub %d exits for %s"
            % (os.getpid(), sha[:12] or "main"))
        ok = True
        time.sleep(1.5)
        _hub_exit_for_update()
    except Exception as e:
        log("auto-update failed: %r" % e)
        try:
            autoupdate.fail("update failed: %s" % e)
        except Exception:
            pass
    finally:
        if not ok:
            with _auto_job_lock:
                _auto_job["busy"] = False


def _stop_autostart_children():
    """Stop the boot scripts this hub started (the next hub starts fresh ones)."""
    for proc, _handle in list(_AUTOSTART_CHILDREN):
        try:
            if proc.poll() is None:
                proc.terminate()
        except Exception:
            pass
    t0 = time.time()
    for proc, handle in list(_AUTOSTART_CHILDREN):
        try:
            proc.wait(timeout=max(0.1, 3.0 - (time.time() - t0)))
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            handle.close()
        except Exception:
            pass
    del _AUTOSTART_CHILDREN[:]


def _hub_exit_for_update():
    try:
        with _CAM_PLAY_LOCK:
            ids = list(_CAM_PLAY)
        for cid in ids:
            try:
                cam_play_stop(cid)
            except Exception:
                pass
    except Exception:
        pass
    try:
        _stop_autostart_children()
    except Exception:
        pass
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    os._exit(0)


def auto_update_loop():
    """Background thread: check GitHub main every AUTO_CHECK_EVERY seconds."""
    time.sleep(25)  # let the hub settle after starting
    first = True
    while True:
        try:
            st = autoupdate.state_load()
            if st.get("enabled", True):
                g = autoupdate.check(force=True)
                head = g.get("head") or {}
                if g.get("ok") and g.get("available"):
                    log("auto-update: GitHub main has a newer build (%s)"
                        % ((head.get("sha") or "")[:7] or head.get("version") or "?"))
                    auto_update_apply(head)
                elif first:
                    # GitHub can still answer with the previous commit for a
                    # minute after a push; look once more before the long sleep.
                    first = False
                    time.sleep(75)
                    continue
        except Exception as e:
            log("auto-update check failed: %r" % e)
        first = False
        time.sleep(AUTO_CHECK_EVERY)



# ---------------------------------------------------------------- printers

_printer_cache = {"ts": 0.0, "data": None}
_printer_lock = threading.Lock()
PRINTERS_FILE = ROOT / "data" / "printers.json"
IPP_STATE = {3: "idle", 4: "printing", 5: "stopped"}


def _printer_key(entry):
    mac = re.sub(r"[^0-9A-Fa-f]", "", str(entry.get("mac") or "")).upper()
    return mac or ("ip:" + str(entry.get("ip") or ""))


def printer_memory_load():
    try:
        data = json.loads(PRINTERS_FILE.read_text(encoding="utf-8"))
        rows = data.get("printers") if isinstance(data, dict) else data
        return [r for r in (rows or []) if isinstance(r, dict) and r.get("ip")]
    except Exception:
        return []


def printer_memory_save(rows):
    try:
        PRINTERS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = PRINTERS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"printers": rows}, indent=1), encoding="utf-8")
        tmp.replace(PRINTERS_FILE)
    except Exception:
        pass
IPP_TAGS = set([0x21, 0x23])


def ipp_attrs(ip, timeout=2.5, path="/ipp/print"):
    def attr(tag, name, value):
        n = name.encode()
        v = value.encode()
        return bytes([tag]) + struct.pack(">H", len(n)) + n + struct.pack(">H", len(v)) + v
    body = b"\x02\x00" + struct.pack(">HI", 0x000B, 1) + b"\x01"
    body += attr(0x47, "attributes-charset", "utf-8")
    body += attr(0x48, "attributes-natural-language", "en")
    body += attr(0x45, "printer-uri", "ipp://%s%s" % (ip, path))
    body += b"\x03"
    req = urllib.request.Request("http://%s:631%s" % (ip, path), data=body,
                                 headers={"Content-Type": "application/ipp"})
    raw = urllib.request.urlopen(req, timeout=timeout).read()
    attrs = {}
    pos = 8
    while pos < len(raw):
        tag = raw[pos]
        pos += 1
        if tag == 0x03 or pos >= len(raw):
            break
        if tag < 0x10:
            continue
        if pos + 2 > len(raw):
            break
        nlen = struct.unpack(">H", raw[pos:pos + 2])[0]
        pos += 2
        name = raw[pos:pos + nlen].decode("utf-8", "replace")
        pos += nlen
        if pos + 2 > len(raw):
            break
        vlen = struct.unpack(">H", raw[pos:pos + 2])[0]
        pos += 2
        val = raw[pos:pos + vlen]
        pos += vlen
        if tag in IPP_TAGS and vlen == 4:
            attrs[name] = struct.unpack(">i", val)[0]
        elif tag == 0x21:
            attrs[name] = int(val[0]) if val else 0
        else:
            attrs[name] = val.decode("utf-8", "replace").strip()
    return attrs


def discover_printers(force=False):
    with _printer_lock:
        if not force and _printer_cache["data"] is not None and time.time() - _printer_cache["ts"] < 60:
            return _printer_cache["data"]
    lan = lan_scan()
    out = []
    for h in lan["hosts"]:
        ports = set(h["ports"])
        if not (ports & {631, 9100, 515}):
            continue
        info = {}
        if 631 in ports:
            try:
                info = ipp_attrs(h["ip"])
            except Exception:
                info = {}
        state = info.get("printer-state")
        reasons = info.get("printer-state-reasons", "")
        out.append({
            "ip": h["ip"], "mac": h["mac"],
            "name": (info.get("printer-info") or info.get("printer-name")
                     or h["hostname"] or "Network printer"),
            "model": info.get("printer-make-and-model", ""),
            "state": IPP_STATE.get(state, "ready" if state is None else "state %s" % state),
            "reasons": "" if reasons in ("none", "") else reasons,
            "ipp": bool(info), "raw": 9100 in ports,
            "web": "http://%s/" % h["ip"],
        })
    memory = {_printer_key(r): r for r in printer_memory_load()}
    now = int(time.time())
    live_count = len(out)
    for p in out:
        p["lastSeen"] = now
        p["asleep"] = False
        memory[_printer_key(p)] = p
    seen = {_printer_key(p) for p in out}
    for key, remembered in list(memory.items()):
        if key in seen:
            continue
        stale = dict(remembered)
        stale["asleep"] = True
        stale["state"] = "asleep"
        out.append(stale)
    if live_count:
        printer_memory_save(list(memory.values()))
    data = {"printers": out, "scanned": int(time.time())}
    with _printer_lock:
        _printer_cache["ts"] = time.time()
        _printer_cache["data"] = data
    return data


def print_test_page(name=""):
    if not IS_WIN:
        return False, "Printing from the hub needs Windows with the printer installed.", ""
    safe = re.sub(r"[^A-Za-z0-9 _\-.]", "", (name or ""))[:60]
    ps = ("$ErrorActionPreference='SilentlyContinue';"
          "$p=$null;"
          "if('%s'){$p=Get-Printer|Where-Object{$_.Name -like '*%s*' -or $_.DriverName -like '*%s*'}|Select-Object -First 1};"
          "if(-not $p){$p=Get-Printer|Where-Object{$_.Default -eq $true}|Select-Object -First 1};"
          "if(-not $p){'no printer';exit 2};"
          "$p.Name;"
          "'HomeNAS test page - %s - ' + (Get-Date).ToString('dd MMM yyyy HH:mm') | Out-Printer -Name $p.Name"
          % (safe, safe, safe, host_name()))
    try:
        p = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=40, creationflags=0x08000000)
        out = p.stdout.decode("mbcs", "replace").strip()
        if p.returncode == 2:
            return False, "No Windows printer is installed on this PC. Add the Brother queue first.", out
        if p.returncode != 0:
            return False, "Print failed: " + (out or "exit %d" % p.returncode), out
        printer = out.splitlines()[0].strip() if out else ""
        return True, "Sent a test page to %s" % (printer or "the default printer"), out
    except Exception as e:
        return False, "Print failed: %r" % e, ""


# ---------------------------------------------------------------- scanner

def scan_page():
    if not IS_WIN:
        raise ValueError("Scanning from the hub needs Windows with the Brother driver installed")
    src = next((s for s in read_sources() if s["exists"]), None)
    if not src:
        raise ValueError("Add a shared folder first, then scan")
    out_dir = Path(src["path"]) / "HomeNAS Scans"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / ("scan-%s.jpg" % time.strftime("%Y%m%d-%H%M%S"))
    ps1 = ROOT / "tools" / "scan.ps1"
    if not ps1.is_file():
        raise ValueError("tools/scan.ps1 is missing from this install")
    try:
        p = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-File", str(ps1), "-Out", str(out)],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=90, creationflags=0x08000000)
        msg = p.stdout.decode("mbcs", "replace").strip()
    except subprocess.TimeoutExpired:
        raise RuntimeError("Scanner did not answer within 90 seconds")
    if not out.is_file() or out.stat().st_size < 1024:
        raise RuntimeError(msg or "No scanner found. Install the Brother scanner driver (WIA) first.")
    return {"ok": True, "path": str(out), "name": out.name,
            "dir": str(out_dir), "size": out.stat().st_size}


# ---------------------------------------------------------------- remote power

_RHOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.\-_]{0,62})$")
SHUTDOWN_RC = {
    5: "Access denied — the hub PC needs an administrator account on that PC (same Windows account or a domain admin).",
    53: "That PC was not found on the network.",
    1115: "Windows is shutting down already.",
    1722: "The remote procedure call failed — the other PC may be asleep, or Remote Shutdown is blocked by its firewall.",
}


def remote_power(host, action="shutdown", force=False):
    host = (host or "").strip()
    if not _RHOST_RE.match(host):
        raise ValueError("invalid PC name or IP")
    if action not in ("shutdown", "restart", "abort"):
        raise ValueError("unknown power action")
    if not IS_WIN:
        return {"ok": False, "error": "Remote power control from the hub needs Windows."}
    me = {host_name().lower(), "localhost", "127.0.0.1"} | {ip.lower() for ip in local_ips()}
    is_self = host.lower() in me
    if action == "abort":
        args = ["shutdown.exe", "/a"] + ([] if is_self else ["/m", "\\\\" + host])
    else:
        args = ["shutdown.exe"] + ([] if is_self else ["/m", "\\\\" + host]) + \
               ["/s" if action == "shutdown" else "/r",
                "/t", "10", "/c", "HomeNAS: %s requested" % action]
        if force:
            args.append("/f")
    try:
        p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=20, creationflags=0x08000000)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "No answer from %s within 20 s — it may be off or blocking RPC." % host}
    out = p.stdout.decode("mbcs", "replace").strip()
    if p.returncode == 0:
        return {"ok": True, "host": host, "action": action,
                "message": "%s: %s scheduled in 10 seconds." % (host, "shutdown" if action == "shutdown" else action)}
    hint = SHUTDOWN_RC.get(p.returncode)
    return {"ok": False, "error": out or hint or ("shutdown.exe failed (code %s)" % p.returncode),
            "hint": hint or ""}


# ---------------------------------------------------------------- phone storage

def _phone_script(mode, name="", dest=""):
    ps1 = ROOT / "tools" / "phone-pull.ps1"
    if not ps1.is_file():
        raise RuntimeError("tools/phone-pull.ps1 is missing from this install")
    args = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1),
            "-Mode", mode]
    if name:
        args += ["-Name", name]
    if dest:
        args += ["-Dest", dest]
    p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=25 if mode == "list" else 1260, creationflags=0x08000000)
    raw = p.stdout.decode("mbcs", "replace").strip()
    line = raw.splitlines()[-1] if raw else ""
    try:
        data = json.loads(line)
    except ValueError:
        err = p.stderr.decode("mbcs", "replace").strip() or raw
        raise RuntimeError(err or "phone script returned no answer")
    if not data.get("ok"):
        raise RuntimeError(data.get("error") or "phone operation failed")
    return data


def phone_devices():
    if not IS_WIN:
        return {"ok": False, "error": "USB phone access needs the Windows hub."}
    try:
        return _phone_script("list")
    except Exception as e:
        return {"ok": False, "error": str(e), "devices": []}


def phone_import(name=""):
    if not IS_WIN:
        raise ValueError("USB phone access needs the Windows hub.")
    src = next((s for s in read_sources() if s["exists"]), None)
    dest = (Path(src["path"]) if src else ROOT / "Shares") / "Phone import"
    dest.mkdir(parents=True, exist_ok=True)
    data = _phone_script("import", name=name, dest=str(dest))
    data["dest"] = str(dest)
    return data


# ---------------------------------------------------------------- phone storage

PHONES_FILE = DATA / "phones.json"
_phone_lock = threading.Lock()


def _phones_load():
    try:
        data = json.loads(read_text(PHONES_FILE) or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _phones_save(data):
    try:
        write_text(PHONES_FILE, json.dumps(data, indent=1))
    except Exception:
        pass


def phone_announce(ip, data):
    name = re.sub(r"\s+", " ", str(data.get("name") or "")).strip()[:40] or "Android phone"
    token = str(data.get("token") or "")
    try:
        port = int(data.get("port") or 0)
    except Exception:
        port = 0
    if not ip or not token or not (1 <= port <= 65535):
        raise ValueError("bad phone announcement")
    roots = [str(r)[:60] for r in (data.get("roots") or []) if str(r).strip()][:8]
    with _phone_lock:
        reg = _phones_load()
        reg[ip] = {"ip": ip, "port": port, "token": token, "name": name,
                   "roots": roots, "last": int(time.time())}
        _phones_save(reg)
    return phones_public()


_phone_probe = {}


def _phone_reachable(ip, port):
    now = time.time()
    ts, ok = _phone_probe.get(ip, (0.0, False))
    if now - ts > 30:
        ok = False
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(0.4)
            ok = s.connect_ex((ip, int(port or 8091))) == 0
            s.close()
        except OSError:
            ok = False
        _phone_probe[ip] = (now, ok)
    return ok


def phones_public():
    now = time.time()
    with _phone_lock:
        reg = _phones_load()
    out = []
    for ip, p in reg.items():
        last = int(p.get("last") or 0)
        online = (now - last) < 90
        if not online and now - last < 3600 and _phone_reachable(ip, p.get("port")):
            online = True
        out.append({"ip": ip, "port": int(p.get("port") or 0), "name": p.get("name") or ip,
                    "roots": p.get("roots") or [], "last": last,
                    "online": online})
    out.sort(key=lambda p: p["name"].lower())
    return out


def phone_target(ip):
    with _phone_lock:
        p = _phones_load().get(ip)
    if not p:
        raise ValueError("phone is not sharing its storage")
    if time.time() - int(p.get("last") or 0) > 3600:
        raise ValueError("phone has not checked in for a while - open the app")
    return p


def _phone_url(p, path):
    return "http://%s:%d%s" % (p["ip"], p["port"], path)


def phone_list(ip, root, path):
    p = phone_target(ip)
    url = _phone_url(p, "/list?root=%s&path=%s&t=%s" % (
        urllib.parse.quote(str(root)), urllib.parse.quote(path or ""),
        urllib.parse.quote(p["token"])))
    req = urllib.request.Request(url, headers={"User-Agent": "HomeNAS/" + VERSION})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raise ValueError("the phone could not open that folder (%d)" % e.code)
    except (urllib.error.URLError, OSError):
        raise ValueError("phone is not reachable - open the HomeNAS app on it")


def phone_open(ip, root, path):
    p = phone_target(ip)
    url = _phone_url(p, "/file?root=%s&path=%s&t=%s" % (
        urllib.parse.quote(str(root)), urllib.parse.quote(path or ""),
        urllib.parse.quote(p["token"])))
    req = urllib.request.Request(url, headers={"User-Agent": "HomeNAS/" + VERSION})
    try:
        return urllib.request.urlopen(req, timeout=30)
    except urllib.error.HTTPError as e:
        raise ValueError("the phone could not open that file (%d)" % e.code)
    except (urllib.error.URLError, OSError):
        raise ValueError("phone is not reachable - open the HomeNAS app on it")


class _BodyReader:
    def __init__(self, read, length):
        self._read = read
        self.left = length

    def read(self, n=-1):
        if self.left <= 0:
            return b""
        if n is None or n < 0:
            n = self.left
        data = self._read(min(n, self.left))
        self.left -= len(data)
        return data


def phone_upload(ip, root, path, name, read, length):
    p = phone_target(ip)
    name = safe_name(str(name or ""))
    if not name:
        raise ValueError("file name missing")
    qs = urllib.parse.urlencode({"root": str(root), "path": path or "",
                                 "name": name, "t": p["token"]})
    conn = http.client.HTTPConnection(p["ip"], int(p["port"]), timeout=120)
    try:
        conn.request("POST", "/upload?" + qs, body=_BodyReader(read, length),
                     headers={"Content-Length": str(length),
                              "Content-Type": "application/octet-stream"})
        resp = conn.getresponse()
        raw = resp.read()
    finally:
        conn.close()
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        data = {}
    if resp.status != 200 or not data.get("ok"):
        raise RuntimeError(data.get("error") or "phone refused the upload")
    return data


def phone_mkdir(ip, root, path, name):
    p = phone_target(ip)
    name = safe_name(str(name or ""))
    if not name:
        raise ValueError("folder name missing")
    qs = urllib.parse.urlencode({"root": str(root), "path": path or "",
                                 "name": name, "t": p["token"]})
    req = urllib.request.Request(_phone_url(p, "/mkdir?" + qs),
                                 data=b"", method="POST",
                                 headers={"User-Agent": "HomeNAS/" + VERSION})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


# ---------------------------------------------------------------- peer copy

_PEER_HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.\-_]{0,62})$")


def _peer_base(host):
    host = (host or "").strip()
    if not _PEER_HOST_RE.match(host):
        raise ValueError("invalid PC name or IP")
    try:
        ip = socket.gethostbyname(host)
    except OSError:
        raise ValueError("PC not found on the network")
    # devices.ini keeps the last-known IP of each configured PC, but a new DHCP
    # lease moves it. If that address no longer answers, use the live LAN address
    # the machine's MAC answers on now (ARP table / last LAN scan).
    if not port_open(HUB_PORT, ip, 0.3):
        for d in _device_hosts():
            if host.lower() in (d["name"].lower(), (d["ip"] or "").lower()):
                live = _live_lan_ip(d["mac"])
                if live:
                    ip = live
                break
    if not _is_lan_ip(ip):
        raise ValueError("only machines on the home LAN or Tailscale can be reached")
    return "http://%s:%d" % (ip, HUB_PORT)


def _peer_is_self(host):
    h = (host or "").strip().lower()
    if not h:
        return False
    try:
        ip = socket.gethostbyname(h)
    except OSError:
        ip = ""
    return h in ("127.0.0.1", "localhost", host_name().lower()) or (bool(ip) and ip in local_ips())


def _peer_json(url, timeout=20):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _fresh_drive_names(sources, disks):
    labels = {}
    for d in disks or []:
        letter = re.sub(r":$", "", str(d.get("name") or "")).upper()
        if letter:
            labels[letter] = str(d.get("label") or "").strip()
    out = []
    for s in sources or []:
        s = dict(s)
        nm = re.match(r"^(.+?)\s*\(([A-Za-z]):\)\s*$", str(s.get("name") or ""))
        pm = re.match(r"^([A-Za-z]):[\\/]?$", str(s.get("path") or ""))
        if nm and pm and nm.group(2).upper() == pm.group(1).upper():
            label = labels.get(pm.group(1).upper(), "")
            if label and label.lower() != nm.group(1).strip().lower():
                s["name"] = "%s (%s:)" % (label, pm.group(1).upper())
        out.append(s)
    return out


def peer_roots(host):
    if _peer_is_self(host):
        return {"ok": True, "host": host_name(), "self": True, "sources": read_sources()}
    st = _peer_json(_peer_base(host) + "/api/status")
    sources = st.get("sources") or []
    optical = {re.sub(r":$", "", str(d.get("name") or "")).upper()
               for d in (st.get("disks") or []) if d.get("type") == "dvd"}
    if optical:
        def not_optical(s):
            m = re.match(r"^([A-Za-z]):[\\/]?$", str(s.get("path") or ""))
            return not (m and m.group(1).upper() in optical)
        sources = [s for s in sources if not_optical(s)]
    sources = _fresh_drive_names(sources, st.get("disks"))
    return {"ok": True, "host": st.get("host") or host, "self": False,
            "sources": sources}


def peer_browse(host, path):
    if _peer_is_self(host):
        return fs_list(path)
    return _peer_json(_peer_base(host) + "/api/fs/list?path="
                      + urllib.parse.quote(path or "", safe=""))


def peer_media(host, root="", kind="all", limit=400):
    if _peer_is_self(host):
        items = scan_media(root, kind, limit=limit)
        return {"ok": True, "host": host_name(), "rootName": root,
                "base": "", "items": items}
    base = _peer_base(host)
    st = _peer_json(base + "/api/status", timeout=6)
    sources = [s for s in (st.get("sources") or []) if s.get("exists")]
    if root:
        key = norm_path(root).lower()
        sources = [s for s in sources if norm_path(s.get("path") or "").lower() == key] or sources
    if not sources:
        raise ValueError("that PC shares no folders yet")
    per = max(1, int(limit) // len(sources))
    items = []
    seen = set()
    for s in sources:
        q = "/api/media?root=%s&kind=%s&limit=%d" % (
            urllib.parse.quote(s.get("path") or "", safe=""), kind, per)
        try:
            r = _peer_json(base + q, timeout=15)
        except Exception:
            continue
        for it in r.get("items") or []:
            p = str(it.get("path") or "")
            if not p or p in seen:
                continue
            seen.add(p)
            it = dict(it)
            it["base"] = base
            it["peer"] = st.get("host") or host
            items.append(it)
    items.sort(key=lambda e: e.get("mtime") or 0, reverse=True)
    root_name = sources[0].get("name") if len(sources) == 1 else "all drives"
    return {"ok": True, "host": st.get("host") or host, "rootName": root_name,
            "base": base, "items": items[:int(limit)]}


def peer_art(host, path):
    if _peer_is_self(host):
        art = album_art(path)
        if not art:
            raise FileNotFoundError("no album art")
        return art
    url = _peer_base(host) + "/api/art?path=" + urllib.parse.quote(path or "", safe="")
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.read(), r.headers.get("Content-Type") or "image/jpeg"
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
    except urllib.error.URLError:
        pass
    # Older peers have no /api/art — read the ID3 tag or ask iTunes, then cache here.
    return peer_art_cached(host, path)


def _join_remote(parent, name):
    parent = parent or ""
    if not parent:
        return name
    if "\\" in parent or re.match(r"^[A-Za-z]:", parent):
        return parent.rstrip("\\/") + "\\" + name
    return parent.rstrip("/") + "/" + name


def _peer_mkdir(host, parent, name):
    body = json.dumps({"path": parent, "name": name}).encode()
    req = urllib.request.Request(_peer_base(host) + "/api/fs/mkdir", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            data = json.loads(e.read().decode("utf-8", "replace"))
        except Exception:
            data = {}
        if e.code == 409:
            return {"ok": True, "exists": True}
        raise RuntimeError(data.get("error") or "could not create folder on %s" % host)


def _peer_upload(host, dest_dir, name, size, reader):
    conn = http.client.HTTPConnection(host, HUB_PORT, timeout=300)
    try:
        q = "/api/fs/upload?dir=%s&name=%s" % (urllib.parse.quote(dest_dir, safe=""),
                                               urllib.parse.quote(name, safe=""))
        conn.putrequest("POST", q)
        conn.putheader("X-HomeNAS", "1")
        conn.putheader("Content-Type", "application/octet-stream")
        conn.putheader("Content-Length", str(size))
        conn.endheaders()
        left = size
        while left > 0:
            chunk = reader(min(1048576, left))
            if not chunk:
                raise RuntimeError("source file ended early")
            conn.send(chunk)
            left -= len(chunk)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", "replace")
        try:
            data = json.loads(raw or "{}")
        except ValueError:
            data = {}
        if resp.status != 200 or not data.get("ok"):
            raise RuntimeError(data.get("error") or "upload failed (%d)" % resp.status)
    finally:
        conn.close()


def _peer_copy_item(src_host, src_self, path, name, is_dir,
                    dst_host, dst_self, dest_dir, depth, state):
    if depth > 12:
        raise RuntimeError("folder tree is too deep")
    name = safe_name(name)
    if is_dir:
        if dst_self:
            child = os.path.join(dest_dir, name)
            os.makedirs(child, exist_ok=True)
        else:
            _peer_mkdir(dst_host, dest_dir, name)
            child = _join_remote(dest_dir, name)
        if src_self:
            listing = fs_list(path)
        else:
            listing = _peer_json(_peer_base(src_host) + "/api/fs/list?path="
                                 + urllib.parse.quote(path, safe=""), timeout=30)
        for e in listing.get("entries") or []:
            if e.get("dir") and e.get("name") in JUNK_DIRS:
                continue
            _peer_copy_item(src_host, src_self, e.get("path") or "", e.get("name") or "",
                            bool(e.get("dir")), dst_host, dst_self, child, depth + 1, state)
        return
    if src_self:
        real = inside_roots(path)
        if not real or not os.path.isfile(real):
            raise RuntimeError("source file not found")
        if dst_self:
            shutil.copy2(real, unique_target(dest_dir, name))
        else:
            with open(real, "rb") as f:
                size = os.fstat(f.fileno()).st_size
                if size <= 0:
                    raise RuntimeError("empty file skipped")
                _peer_upload(dst_host, dest_dir, name, size, f.read)
    else:
        conn = http.client.HTTPConnection(src_host, HUB_PORT, timeout=120)
        try:
            conn.request("GET", "/api/fs/file?path=" + urllib.parse.quote(path, safe=""))
            resp = conn.getresponse()
            if resp.status not in (200, 206):
                raise RuntimeError("source download failed (%d)" % resp.status)
            size = int(resp.getheader("Content-Length") or 0)
            if dst_self:
                target = unique_target(dest_dir, name)
                with open(target, "wb") as out:
                    while True:
                        chunk = resp.read(1048576)
                        if not chunk:
                            break
                        out.write(chunk)
            elif size <= 0:
                raise RuntimeError("empty file skipped")
            else:
                _peer_upload(dst_host, dest_dir, name, size, resp.read)
        finally:
            conn.close()
    state["files"] += 1


def peer_fs(host, op, path, name=""):
    if op not in ("mkdir", "rename", "delete"):
        raise ValueError("unknown file operation")
    if _peer_is_self(host):
        real = inside_roots(path)
        if not real or not os.path.exists(real):
            raise ValueError("item not found")
        if op == "delete":
            if any(same_path(real, s["path"]) for s in read_sources()):
                raise ValueError("this folder is a shared drive; remove it from Drives instead")
            if os.path.isdir(real):
                shutil.rmtree(real)
            else:
                os.remove(real)
            return {"ok": True}
        if op == "mkdir":
            if not os.path.isdir(real):
                raise ValueError("folder not found")
            target = os.path.join(real, safe_name(name))
            if os.path.exists(target):
                raise ValueError("already exists")
            os.makedirs(target)
            return {"ok": True, "entry": fs_entry(target)}
        parent = os.path.dirname(real.rstrip("\\/"))
        if not inside_roots(parent):
            raise ValueError("not allowed")
        target = os.path.join(parent, safe_name(name))
        if os.path.exists(target) and not same_path(target, real):
            raise ValueError("a file with that name already exists")
        os.rename(real, target)
        return {"ok": True, "entry": fs_entry(target)}
    body = json.dumps({"path": path, "name": name}).encode()
    req = urllib.request.Request(_peer_base(host) + "/api/fs/" + op, data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            data = json.loads(e.read().decode("utf-8", "replace"))
        except Exception:
            data = {}
        raise ValueError(data.get("error") or ("operation failed (HTTP %d)" % e.code))
    except urllib.error.URLError as e:
        raise ValueError("could not reach %s: %s" % (host, e.reason))


def peer_copy(from_host, to_host, items, dest_dir, move=False):
    if not isinstance(items, list) or not items:
        raise ValueError("select at least one file or folder")
    if len(items) > 200:
        raise ValueError("copy at most 200 items at once")
    src_self = _peer_is_self(from_host)
    dst_self = _peer_is_self(to_host)
    if not src_self:
        _peer_base(from_host)
    if not dst_self:
        _peer_base(to_host)
    if dst_self:
        real = inside_roots(dest_dir)
        if not real or not os.path.isdir(real):
            raise ValueError("destination folder not found")
        dest_dir = real
    else:
        info = _peer_json(_peer_base(to_host) + "/api/fs/list?path="
                          + urllib.parse.quote(dest_dir or "", safe=""))
        if not info.get("ok"):
            raise ValueError("destination folder not found")
        dest_dir = info.get("path") or dest_dir
    roots = {os.path.normcase(str(s.get("path") or "").rstrip("\\/")).lower()
             for s in (peer_roots(from_host).get("sources") or [])}
    done, errors, state = [], [], {"files": 0}
    for item in items[:200]:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "")
        name = str(item.get("name") or "")
        is_dir = bool(item.get("dir"))
        if os.path.normcase(path.rstrip("\\/")).lower() in roots:
            errors.append("%s: that is a shared root — open it and pick folders inside" % (name or path))
            continue
        try:
            _peer_copy_item(from_host, src_self, path, name, is_dir,
                            to_host, dst_self, dest_dir, 0, state)
            done.append(name)
            if move:
                try:
                    peer_fs(from_host, "delete", path)
                except Exception as e:
                    errors.append("%s: copied, but could not remove the source — %s" % (name, e))
        except Exception as e:
            errors.append("%s: %s" % (name or path, e))
    return {"ok": not errors, "done": done, "errors": errors,
            "files": state["files"], "dest": dest_dir, "moved": bool(move)}


def peer_upload(host, dest_dir, name, reader, length):
    """Stream an upload into host:dest_dir. reader(n) returns up to n bytes."""
    name = safe_name(name)
    if _peer_is_self(host):
        folder = inside_roots(dest_dir)
        if not folder or not os.path.isdir(folder):
            raise ValueError("target folder not found")
        target = unique_target(folder, name)
        left = length
        with open(target, "wb") as out:
            while left > 0:
                chunk = reader(min(1048576, left))
                if not chunk:
                    break
                out.write(chunk)
                left -= len(chunk)
        if left:
            try:
                os.remove(target)
            except OSError:
                pass
            raise ValueError("upload interrupted")
        return fs_entry(target)
    u = urllib.parse.urlsplit(_peer_base(host))
    conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=300)
    try:
        qs = urllib.parse.urlencode({"dir": dest_dir, "name": name})
        conn.putrequest("POST", "/api/fs/upload?" + qs)
        conn.putheader("Content-Type", "application/octet-stream")
        conn.putheader("X-HomeNAS", "1")
        conn.putheader("Content-Length", str(length))
        conn.endheaders()
        left = length
        while left > 0:
            chunk = reader(min(1048576, left))
            if not chunk:
                break
            conn.send(chunk)
            left -= len(chunk)
        resp = conn.getresponse()
        body = resp.read()
    except (OSError, http.client.HTTPException) as e:
        raise ValueError("could not reach %s: %s" % (host, e))
    finally:
        conn.close()
    if left:
        raise ValueError("upload interrupted")
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except Exception:
        data = {}
    if resp.status >= 400 or data.get("ok") is False:
        raise ValueError(data.get("error") or ("upload failed (HTTP %d)" % resp.status))
    return data.get("entry") or {}


# ---------------------------------------------------------------- album art

ART_DIR = DATA / "artcache"
_ART_MIME_EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}


def _syncsafe(b):
    n = 0
    for x in b:
        n = (n << 7) | (x & 0x7F)
    return n


def _id3_text(payload):
    if not payload:
        return ""
    enc = payload[0]
    data = payload[1:]
    try:
        if enc == 1:
            s = data.decode("utf-16", "replace")
        elif enc == 2:
            s = data.decode("utf-16-be", "replace")
        elif enc == 3:
            s = data.decode("utf-8", "replace")
        else:
            s = data.decode("latin-1", "replace")
    except Exception:
        return ""
    return s.split("\x00", 1)[0].strip()


def id3_tags(path):
    tags = {"artist": "", "album": "", "title": ""}
    art = None
    try:
        with open(path, "rb") as f:
            head = f.read(10)
            if len(head) < 10 or head[:3] != b"ID3":
                return tags, art
            ver = head[3]
            size = _syncsafe(head[6:10])
            data = f.read(size)
        pos = 0
        while pos + 10 <= len(data):
            fid = data[pos:pos + 4]
            if fid == b"\x00\x00\x00\x00":
                break
            if ver == 4:
                fsize = _syncsafe(data[pos + 4:pos + 8])
            else:
                fsize = struct.unpack(">I", data[pos + 4:pos + 8])[0]
            flags = data[pos + 8:pos + 10]
            body = data[pos + 10:pos + 10 + fsize]
            pos += 10 + fsize
            if not body:
                continue
            key = {b"TIT2": "title", b"TPE1": "artist", b"TALB": "album"}.get(fid)
            if key:
                tags[key] = _id3_text(body)
            elif fid == b"APIC" and art is None:
                enc = body[0]
                rest = body[1:]
                zero = b"\x00\x00" if enc in (1, 2) else b"\x00"
                sep = rest.find(zero)
                if sep < 0:
                    continue
                mime = rest[:sep].decode("latin-1", "replace")
                p = sep + len(zero) + 1
                dsep = rest.find(zero, p)
                if dsep < 0:
                    dsep = p
                art = (mime or "image/jpeg", rest[dsep + len(zero):])
    except Exception:
        pass
    return tags, art


def _guess_query(name):
    base = os.path.splitext(name)[0]
    base = re.sub(r"^\s*\d{1,3}[\s._-]+", "", base)
    base = re.sub(r"[_]+", " ", base).replace("  ", " ").strip()
    return base


def album_art(path):
    """Return (bytes, mime) for a track's cover, fetching from iTunes if needed."""
    real = inside_roots(path)
    if not real or not os.path.isfile(real):
        return None
    try:
        st = os.stat(real)
    except OSError:
        return None
    key = hashlib.sha1(("%s|%d|%d" % (os.path.normcase(real), st.st_size,
                                      int(st.st_mtime))).encode()).hexdigest()
    ART_DIR.mkdir(parents=True, exist_ok=True)
    meta_file = ART_DIR / (key + ".json")
    meta = None
    if meta_file.is_file():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            meta = None
    if meta is None:
        tags, embedded = id3_tags(real)
        meta = {"artist": tags["artist"], "album": tags["album"],
                "title": tags["title"], "file": "", "mime": "", "searched": False}
        if embedded:
            mime, blob = embedded
            ext = _ART_MIME_EXT.get(mime, ".jpg")
            name = key + ext
            (ART_DIR / name).write_bytes(blob)
            meta.update({"file": name, "mime": mime, "searched": True})
        else:
            title = tags["title"] or _guess_query(os.path.basename(real))
            artist = tags["artist"]
            term = ("%s %s" % (artist, tags["album"])).strip() if tags["album"] else \
                   ("%s %s" % (artist, title)).strip()
            if term:
                try:
                    art_url = itunes_cover_url(term)
                    if art_url:
                        with urllib.request.urlopen(art_url, timeout=8) as r:
                            blob = r.read(4000000)
                        name = key + ".jpg"
                        (ART_DIR / name).write_bytes(blob)
                        meta.update({"file": name, "mime": "image/jpeg"})
                except Exception:
                    pass
            meta["searched"] = True
        try:
            meta_file.write_text(json.dumps(meta), encoding="utf-8")
        except Exception:
            pass
    if meta.get("file"):
        f = ART_DIR / meta["file"]
        if f.is_file():
            return f.read_bytes(), (meta.get("mime") or "image/jpeg")
    return None


def art_meta(path):
    real = inside_roots(path)
    if not real or not os.path.isfile(real):
        return {}
    tags, _ = id3_tags(real)
    return {"artist": tags["artist"], "album": tags["album"], "title": tags["title"],
            "query": " ".join(x for x in (tags["artist"], tags["album"], tags["title"]) if x).strip()
                     or _guess_query(os.path.basename(real))}


def _art_cache_key(real):
    st = os.stat(real)
    return hashlib.sha1(("%s|%d|%d" % (os.path.normcase(real), st.st_size,
                                       int(st.st_mtime))).encode()).hexdigest()


def _fetch_image(url, limit=6000000):
    if not re.match(r"^https?://", url or "", re.I):
        raise ValueError("image URL must start with http:// or https://")
    req = urllib.request.Request(url, headers={"User-Agent": "HomeNAS/3.1"})
    with urllib.request.urlopen(req, timeout=15) as r:
        ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        blob = r.read(limit + 1)
    if not blob or len(blob) > limit:
        raise ValueError("that image is empty or larger than 6 MB")
    if ctype not in _ART_MIME_EXT:
        if blob[:3] == b"\xff\xd8\xff":
            ctype = "image/jpeg"
        elif blob[:8] == b"\x89PNG\r\n\x1a\n":
            ctype = "image/png"
        elif blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
            ctype = "image/webp"
        else:
            raise ValueError("that link is not a JPEG, PNG or WebP image")
    return blob, ctype


def _write_art(key, blob, ctype, meta_extra):
    ART_DIR.mkdir(parents=True, exist_ok=True)
    for old in ART_DIR.glob(key + ".*"):
        if old.suffix != ".json":
            try:
                old.unlink()
            except OSError:
                pass
    name = key + _ART_MIME_EXT[ctype]
    (ART_DIR / name).write_bytes(blob)
    meta = {"file": name, "mime": ctype, "searched": True}
    meta.update(meta_extra or {})
    (ART_DIR / (key + ".json")).write_text(json.dumps(meta), encoding="utf-8")
    return name


def set_album_art(path, url):
    real = inside_roots(path)
    if not real or not os.path.isfile(real):
        raise ValueError("track not found in shared folders")
    blob, ctype = _fetch_image(url)
    tags, _ = id3_tags(real)
    name = _write_art(_art_cache_key(real), blob, ctype, {
        "artist": tags["artist"], "album": tags["album"], "title": tags["title"],
        "source": "chosen"})
    return {"ok": True, "file": name, "mime": ctype, "bytes": len(blob)}


def _peer_art_key(host, path):
    return hashlib.sha1(("peer|%s|%s" % (host, os.path.normcase(path or ""))).encode()).hexdigest()


def set_peer_art(host, path, url):
    _peer_base(host)
    if not (path or "").strip():
        raise ValueError("no track path")
    blob, ctype = _fetch_image(url)
    name = _write_art(_peer_art_key(host, path), blob, ctype, {
        "source": "chosen-peer", "peer": host, "path": path})
    return {"ok": True, "file": name, "mime": ctype, "bytes": len(blob)}


_ART_NOISE = re.compile(r"\b(full|complete|audio|video|song|lyrics|mp3|flac|1080p|720p|hd)\b", re.I)


def _itunes_clean(term):
    term = re.sub(r"[_.]+", " ", term or "")
    return re.sub(r"\s+", " ", term).strip()


def _itunes_terms(term):
    out = []
    for t in (term,
              re.sub(r"\s+", " ", _ART_NOISE.sub(" ", term)).strip(),
              " ".join(term.split()[:2])):
        if t and t not in out:
            out.append(t)
    return out


def _itunes_search(term, entity, limit=8):
    url = ("https://itunes.apple.com/search?term=%s&entity=%s&limit=%d"
           % (urllib.parse.quote(term), entity, limit))
    with urllib.request.urlopen(url, timeout=8) as r:
        return json.load(r).get("results") or []


def itunes_cover_url(term):
    for t in _itunes_terms(_itunes_clean(term)):
        for entity in ("album", "song"):
            try:
                results = _itunes_search(t, entity, 3)
            except Exception:
                continue
            for it in results:
                art = it.get("artworkUrl100") or ""
                if art:
                    return art.replace("100x100bb", "600x600bb")
    return ""


def search_album_art(query):
    query = _itunes_clean(query)
    if not query:
        raise ValueError("type a song or album name to search")
    results = []
    for t in _itunes_terms(query):
        results = _itunes_search(t, "album", 8)
        if len(results) < 4:
            results = results + _itunes_search(t, "song", 8)
        if results:
            break
    out, seen = [], set()
    for it in results:
        art = it.get("artworkUrl100") or ""
        if not art:
            continue
        url = art.replace("100x100bb", "600x600bb")
        if url in seen:
            continue
        seen.add(url)
        out.append({"title": it.get("collectionName") or it.get("trackName") or "",
                    "artist": it.get("artistName") or "",
                    "url": url})
        if len(out) >= 8:
            break
    return out


def peer_art_cached(host, path):
    """Cover for a track on another HomeNAS PC, cached locally in data/artcache."""
    base = _peer_base(host)
    key = _peer_art_key(host, path)
    ART_DIR.mkdir(parents=True, exist_ok=True)
    meta_file = ART_DIR / (key + ".json")
    meta = None
    if meta_file.is_file():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            meta = None
    if meta is not None:
        if meta.get("file") and (ART_DIR / meta["file"]).is_file():
            return (ART_DIR / meta["file"]).read_bytes(), (meta.get("mime") or "image/jpeg")
        raise FileNotFoundError("no album art")
    url = base + "/api/fs/file?path=" + urllib.parse.quote(path or "", safe="")
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(suffix=os.path.splitext(path or "")[1] or ".mp3")
        with os.fdopen(fd, "wb") as out, urllib.request.urlopen(url, timeout=25) as r:
            left = 64 * 1024 * 1024
            while left > 0:
                chunk = r.read(262144)
                if not chunk:
                    break
                out.write(chunk)
                left -= len(chunk)
        tags, embedded = id3_tags(tmp)
        blob = None
        mime = "image/jpeg"
        if embedded:
            mime, blob = embedded
        else:
            term = ("%s %s" % (tags["artist"], tags["album"])).strip() if tags["album"] else \
                   ("%s %s" % (tags["artist"], tags["title"])).strip()
            if not term:
                term = _guess_query(os.path.basename(path or ""))
            try:
                art_url = itunes_cover_url(term)
                if art_url:
                    with urllib.request.urlopen(art_url, timeout=8) as r:
                        blob = r.read(4000000)
            except Exception:
                blob = None
        if not blob:
            meta_file.write_text(json.dumps({"file": "", "searched": True}), encoding="utf-8")
            raise FileNotFoundError("no album art")
        if mime not in _ART_MIME_EXT:
            mime = "image/png" if blob[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
        name = key + _ART_MIME_EXT[mime]
        (ART_DIR / name).write_bytes(blob)
        meta_file.write_text(json.dumps({
            "file": name, "mime": mime, "searched": True, "source": "peer",
            "artist": tags["artist"], "album": tags["album"], "title": tags["title"],
        }), encoding="utf-8")
        return blob, mime
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


# ---------------------------------------------------------------- install

ZIP_SKIP_DIRS = {"data", "config", "Shares", "__pycache__", ".git", ".venv"}
ZIP_SKIP_FILES = {"devices.ini", "access-info.txt", "phone-account.txt", ".seltest.log"}


def _zip_anchor_mtime():
    newest = 0.0
    for rel in ("hub/hub.py", "hub/web/app.js", "hub/web/index.html", "hub/web/style.css"):
        p = ROOT / rel
        if p.is_file():
            newest = max(newest, p.stat().st_mtime)
    return newest


def _build_zip():
    target = ROOT.parent / "HomeNAS-Final.zip"
    try:
        if target.is_file() and target.stat().st_mtime >= _zip_anchor_mtime():
            return target
        tmp = target.with_name("HomeNAS-Final.building.zip")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for dirpath, dirnames, filenames in os.walk(ROOT):
                dirnames[:] = [d for d in dirnames if d not in ZIP_SKIP_DIRS]
                for f in filenames:
                    if f in ZIP_SKIP_FILES or f.endswith((".log", ".pyc")):
                        continue
                    full = Path(dirpath) / f
                    try:
                        z.write(full, "HomeNAS/" + full.relative_to(ROOT).as_posix())
                    except OSError:
                        continue
        os.replace(tmp, target)
        return target
    except OSError as e:
        log("could not build install zip: %r" % e)
        return None


def deliverable_zip():
    z = _build_zip()
    if z:
        return z
    for p in (ROOT.parent / "HomeNAS-Final.zip", ROOT / "HomeNAS-Final.zip"):
        if p.is_file():
            return p
    return None


# ---------------------------------------------------------------- autostart

def _win_startup_bat():
    return (Path(os.environ.get("APPDATA", str(Path.home()))) /
            "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "HomeNAS Hub.bat")


def _win_startup_lnk():
    return _win_startup_bat().with_suffix(".lnk")


def _linux_units():
    home = Path.home()
    return (home / ".config" / "systemd" / "user" / "homenas.service",
            home / ".config" / "autostart" / "homenas.desktop")


def autostart_status():
    if IS_WIN:
        p = _win_startup_bat()
        lnk = _win_startup_lnk()
        present = p if p.is_file() else (lnk if lnk.is_file() else p)
        return {"ok": True, "supported": True, "enabled": p.is_file() or lnk.is_file(),
                "method": "Windows Startup folder", "path": str(present),
                "command": "HomeNAS.bat starts hidden at sign-in"}
    svc, desk = _linux_units()
    has_systemd = bool(shutil.which("systemctl"))
    enabled = svc.is_file() if has_systemd else desk.is_file()
    return {"ok": True, "supported": True, "enabled": enabled,
            "method": "systemd user service" if has_systemd else "XDG autostart",
            "path": str(svc if has_systemd else desk),
            "command": "systemctl --user status homenas" if has_systemd else "runs at desktop login"}


def autostart_set(enabled):
    if IS_WIN:
        p = _win_startup_bat()
        lnk = _win_startup_lnk()
        if enabled:
            p.parent.mkdir(parents=True, exist_ok=True)
            write_text(p, '@echo off\r\nstart "" /min "%s"\r\n' % (ROOT / "HomeNAS.bat"))
            if lnk.is_file():
                lnk.unlink()
        else:
            for f in (p, lnk):
                if f.is_file():
                    f.unlink()
        return autostart_status()
    svc, desk = _linux_units()
    py = sys.executable or "python3"
    hub_py = ROOT / "hub" / "hub.py"
    if enabled:
        if shutil.which("systemctl"):
            svc.parent.mkdir(parents=True, exist_ok=True)
            write_text(svc, "[Unit]\nDescription=HomeNAS hub\nAfter=network-online.target\n\n"
                            "[Service]\nType=simple\nWorkingDirectory=%s\nExecStart=%s %s --no-open\n"
                            "Restart=on-failure\nRestartSec=5\n\n[Install]\nWantedBy=default.target\n"
                            % (ROOT, py, hub_py))
            subprocess.run(["systemctl", "--user", "daemon-reload"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["systemctl", "--user", "enable", "--now", "homenas.service"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            desk.parent.mkdir(parents=True, exist_ok=True)
            write_text(desk, "[Desktop Entry]\nType=Application\nName=HomeNAS\n"
                             "Exec=%s %s --no-open\nPath=%s\nX-GNOME-Autostart-enabled=true\n"
                             % (py, hub_py, ROOT))
    else:
        if svc.is_file():
            subprocess.run(["systemctl", "--user", "disable", "--now", "homenas.service"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                svc.unlink()
            except OSError:
                pass
        if desk.is_file():
            try:
                desk.unlink()
            except OSError:
                pass
    return autostart_status()


# ---------------------------------------------------------------- cameras
CAMERAS_FILE = DATA / "cameras.json"
_CAM_SNAPSHOT = {}
CAMERA_DEFAULTS = {
    "snapshot_path": "/cgi-bin/snapshot.cgi",
    "mjpeg_path": "/cgi-bin/mjpg/video.cgi",
    "rtsp_path": "/cam/realmonitor",
    "rtsp_port": 554,
}


def camera_norm(raw, idx=0):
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


def cameras_load():
    try:
        raw = json.loads(CAMERAS_FILE.read_text("utf-8"))
    except Exception:
        return []
    items = raw.get("cameras") if isinstance(raw, dict) else raw
    out = []
    for idx, item in enumerate(items if isinstance(items, list) else []):
        cam = camera_norm(item, idx)
        if cam:
            out.append(cam)
    return out


def cameras_save(cams):
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = CAMERAS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"cameras": cams}, indent=2), "utf-8")
    os.replace(tmp, CAMERAS_FILE)


def camera_public(cam):
    pub = {k: v for k, v in cam.items() if k != "password"}
    pub["has_password"] = bool(cam.get("password"))
    return pub


CAMERAS_BAK = DATA / "cameras.bak.json"


def _lan_client(ip):
    """True for LAN / Tailscale / loopback callers (never open to the internet)."""
    try:
        addr = ipaddress.ip_address(str(ip or "").split("%")[0])
    except ValueError:
        return False
    return addr.is_private or addr.is_loopback or addr.is_link_local


def cameras_updated():
    try:
        return int(CAMERAS_FILE.stat().st_mtime * 1000)
    except OSError:
        return 0


def cameras_sync_export():
    return {"ok": True, "updated": cameras_updated(), "cameras": cameras_load()}


def cameras_sync_import(cams_in, updated):
    """Replace the camera list with another hub's copy (used by camera_sync.py)."""
    if not isinstance(cams_in, list) or len(cams_in) > 64:
        raise ValueError("cameras list expected")
    cams = []
    for idx, item in enumerate(cams_in):
        cam = camera_norm(item, idx)
        if cam:
            cams.append(cam)
    old_ids = set(c["id"] for c in cameras_load())
    if CAMERAS_FILE.is_file():
        try:
            shutil.copy2(CAMERAS_FILE, CAMERAS_BAK)
        except OSError:
            pass
    cameras_save(cams)
    try:
        ts = min(float(updated or 0) / 1000.0, time.time())
        if ts > 0:
            os.utime(CAMERAS_FILE, (ts, ts))
    except (OSError, TypeError, ValueError):
        pass
    for gone in old_ids - set(c["id"] for c in cams):
        try:
            cam_hd_stop(gone)
        except Exception:
            pass
    return {"ok": True, "updated": cameras_updated(),
            "cameras": [camera_public(c) for c in cams]}


def camera_opener(cam):
    base = "http://%s:%d/" % (cam["host"], cam["port"])
    mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
    if cam.get("user") or cam.get("password"):
        mgr.add_password(None, base, cam.get("user", ""), cam.get("password", ""))
    return urllib.request.build_opener(
        urllib.request.HTTPDigestAuthHandler(mgr),
        urllib.request.HTTPBasicAuthHandler(mgr))


def camera_fetch(cam, kind, timeout=15):
    path = cam["snapshot_path"] if kind == "snapshot" else cam["mjpeg_path"]
    if kind == "snapshot":
        query = "channel=%d" % cam["channel"]
    else:
        query = "channel=%d&subtype=%d" % (cam["channel"], cam["subtype"])
    sep = "&" if "?" in path else "?"
    req = urllib.request.Request("http://%s:%d%s%s%s"
                                 % (cam["host"], cam["port"], path, sep, query))
    req.add_header("User-Agent", "HomeNAS/%s" % VERSION)
    return camera_opener(cam).open(req, timeout=timeout)


def camera_snapshot(cam, max_age=0.6):
    """Latest JPEG for a camera; cached briefly so several viewers share one fetch."""
    now = time.time()
    hit = _CAM_SNAPSHOT.get(cam["id"])
    if hit and now - hit[0] < max_age:
        return hit[1], hit[2]
    err = None
    for attempt in range(2):
        try:
            upstream = camera_fetch(cam, "snapshot")
            try:
                data = upstream.read(4194304)
                ctype = upstream.headers.get("Content-Type") or "image/jpeg"
            finally:
                upstream.close()
            _CAM_SNAPSHOT[cam["id"]] = (now, data, ctype)
            return data, ctype
        except Exception as e:
            err = e
            if attempt == 0:
                time.sleep(0.15)
    raise err


def camera_http(cam, path, timeout=10):
    req = urllib.request.Request("http://%s:%d%s" % (cam["host"], cam["port"], path))
    req.add_header("User-Agent", "HomeNAS/%s" % VERSION)
    return camera_opener(cam).open(req, timeout=timeout)


def camera_discover(host, port, user, password):
    """Probe a DVR/NVR: return the channels that answer with a JPEG snapshot."""
    probe = camera_norm({"host": host, "port": port, "user": user,
                         "password": password}, 0)
    if not probe:
        raise ValueError("host required")
    titles = {}
    try:
        upstream = camera_http(probe, "/cgi-bin/configManager.cgi"
                                       "?action=getConfig&name=ChannelTitle", timeout=8)
        try:
            text = upstream.read(262144).decode("utf-8", "replace")
        finally:
            upstream.close()
        for m in re.finditer(r"ChannelTitle\[(\d+)\]\.Name=(.*)", text):
            titles[int(m.group(1)) + 1] = m.group(2).strip()
    except Exception:
        pass
    found = []
    candidates = sorted(titles.keys()) or list(range(1, 17))
    for ch in candidates[:32]:
        test = dict(probe, channel=ch)
        try:
            upstream = camera_fetch(test, "snapshot", timeout=4)
            try:
                ctype = upstream.headers.get("Content-Type") or ""
                head = upstream.read(16)
            finally:
                upstream.close()
            if ctype.startswith("image/") and head[:2] == b"\xff\xd8":
                found.append({"channel": ch,
                              "name": titles.get(ch) or "Channel %d" % ch})
        except Exception:
            continue
    return found


# ------------------------------------------------------- camera HD (main stream)
# The snapshot.cgi endpoint of many DVRs only returns the low-res JPEG channel.
# For the full-quality picture the hub decodes the camera's main RTSP stream with
# ffmpeg (HomeNAS\bin\ffmpeg.exe, or ffmpeg on PATH) and keeps one fresh JPEG.
CAM_HD_DIR = DATA / "camhd"
_CAM_HD = {}
_CAM_HD_LOCK = threading.Lock()
_CAM_HD_REAPER = [False]


def ffmpeg_binary():
    exe = "ffmpeg.exe" if IS_WIN else "ffmpeg"
    local = ROOT / "bin" / exe
    if local.is_file():
        return str(local)
    return shutil.which("ffmpeg") or ""


def camera_rtsp_url(cam):
    user = urllib.parse.quote(str(cam.get("user") or ""), safe="")
    pwd = urllib.parse.quote(str(cam.get("password") or ""), safe="")
    auth = (user + ":" + pwd + "@") if (user or pwd) else ""
    path = str(cam.get("rtsp_path") or CAMERA_DEFAULTS["rtsp_path"])
    sep = "&" if "?" in path else "?"
    return "rtsp://%s%s:%d%s%schannel=%d&subtype=0" % (
        auth, cam["host"], cam.get("rtsp_port") or 554, path, sep, cam["channel"])


def cam_hd_stop(cam_id):
    with _CAM_HD_LOCK:
        ent = _CAM_HD.pop(cam_id, None)
    if not ent:
        return
    try:
        proc = ent.get("proc")
        if proc and proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3)
    except Exception:
        pass
    try:
        logf = ent.get("log")
        if logf:
            logf.close()
    except Exception:
        pass


def _cam_hd_reap():
    while True:
        time.sleep(15)
        now = time.time()
        with _CAM_HD_LOCK:
            stale = [cid for cid, ent in _CAM_HD.items()
                     if now - ent.get("last", 0) > 90
                     or (ent.get("proc") and ent["proc"].poll() is not None
                         and now - ent.get("last", 0) > 15)]
        for cid in stale:
            cam_hd_stop(cid)


def cam_hd_start(cam):
    """Ensure a decoder for this camera is running; returns its state entry."""
    now = time.time()
    with _CAM_HD_LOCK:
        ent = _CAM_HD.get(cam["id"])
        if ent and ent["proc"].poll() is None:
            ent["last"] = now
            return ent
        binary = ffmpeg_binary()
        if not binary:
            raise RuntimeError("HD view needs ffmpeg in the HomeNAS bin folder")
        CAM_HD_DIR.mkdir(parents=True, exist_ok=True)
        out = CAM_HD_DIR / (re.sub(r"[^A-Za-z0-9_-]", "_", cam["id"]) + ".jpg")
        try:
            out.unlink()
        except OSError:
            pass
        logf = open(CAM_HD_DIR / (out.stem + ".log"), "wb")
        args = [binary, "-hide_banner", "-loglevel", "warning",
                "-rtsp_transport", "tcp", "-timeout", "8000000",
                "-i", camera_rtsp_url(cam),
                "-an", "-vf", "fps=1", "-q:v", "3", "-t", "600",
                "-f", "image2", "-update", "1", "-y", str(out)]
        kw = {"creationflags": 0x08000000} if IS_WIN else {}
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=logf,
                                close_fds=True, **kw)
        ent = {"proc": proc, "last": now, "out": out, "log": logf,
               "started": now}
        _CAM_HD[cam["id"]] = ent
        if not _CAM_HD_REAPER[0]:
            _CAM_HD_REAPER[0] = True
            threading.Thread(target=_cam_hd_reap, daemon=True).start()
        return ent


def camera_hd(cam, wait=9.0):
    """One freshly decoded main-stream JPEG, waiting briefly for the first frame."""
    ent = cam_hd_start(cam)
    out = ent["out"]
    deadline = time.time() + wait
    while time.time() < deadline:
        proc = ent["proc"]
        if proc.poll() is not None:
            text = ""
            try:
                ent["log"].flush()
                text = (CAM_HD_DIR / (out.stem + ".log")).read_text(
                    "utf-8", "replace").strip().splitlines()[-1:]
                text = text[0] if text else ""
            except Exception:
                pass
            raise RuntimeError("camera stream closed%s" % (": " + text if text else ""))
        try:
            mtime = out.stat().st_mtime
        except OSError:
            mtime = 0
        fresh = mtime >= ent["started"] - 0.5 and time.time() - mtime < 10
        if fresh:
            try:
                data = out.read_bytes()
            except OSError:
                data = b""
            if (len(data) > 2000 and data[:2] == b"\xff\xd8"
                    and data[-2:] == b"\xff\xd9"):
                ent["last"] = time.time()
                return data
        time.sleep(0.12)
    ent["last"] = time.time()
    raise RuntimeError("camera stream did not deliver a frame in time")


# ------------------------------------------------------- camera playback (DVR)
# DVRs keep their recordings as hour-long .dav files. The list comes from
# mediaFileFind.cgi; the video itself is only reachable through the DVR's own
# RTSP-over-WebSocket tunnel (ws://host/rtspoverwebsocket), which streams the
# DAV file in chunks. The hub relays those chunks into ffmpeg and transcodes
# them into a fragmented MP4 the browser can play.
CAM_PLAY_DIR = DATA / "camplay"
CAM_REC_CACHE = {}
CAM_REC_LOCK = threading.Lock()
_CAM_PLAY = {}
_CAM_PLAY_LOCK = threading.Lock()


def _dvr_text(cam, path, limit=1048576, timeout=15):
    up = camera_http(cam, path, timeout=timeout)
    try:
        return up.read(limit).decode("utf-8", "replace")
    finally:
        up.close()


def camera_records(cam, day, ttl=30):
    """Recorded files for one day (Main stream only), cached for a moment."""
    now = time.time()
    key = (cam["id"], day)
    with CAM_REC_LOCK:
        hit = CAM_REC_CACHE.get(key)
        if hit and now - hit["ts"] < ttl:
            return hit["files"], hit["error"]
    files, error = [], ""
    obj = ""
    try:
        text = _dvr_text(cam, "/cgi-bin/mediaFileFind.cgi?action=factory.create", 4096)
        m = re.search(r"result=(\d+)", text)
        if not m:
            raise RuntimeError("DVR did not open a recording list")
        obj = m.group(1)
        try:
            nxt = (datetime.datetime.strptime(day, "%Y-%m-%d")
                   + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        except ValueError:
            nxt = day
        q = urllib.parse.urlencode({
            "action": "findFile", "object": obj,
            "condition.Channel": cam["channel"],
            "condition.StartTime": day + " 00:00:00",
            # The XVR (4.001) returns only the first hour or two of the day
            # when EndTime is 23:59:59, so ask up to the next midnight instead.
            "condition.EndTime": nxt + " 00:00:00",
        })
        try:
            text = _dvr_text(cam, "/cgi-bin/mediaFileFind.cgi?" + q, 4096)
        except urllib.error.HTTPError as e:
            if e.code != 400:
                raise
            text = ""  # the DVR answers 400 when that range has no recordings
        if text and "OK" not in text:
            raise RuntimeError("DVR refused the recording query")
        items = {}
        for _ in range(40 if text else 0):
            q = urllib.parse.urlencode({"action": "findNextFile", "object": obj,
                                        "count": 100})
            text = _dvr_text(cam, "/cgi-bin/mediaFileFind.cgi?" + q, 1048576)
            m = re.search(r"found=(\d+)", text)
            if not m or int(m.group(1)) == 0:
                break
            for line in text.splitlines():
                mm = re.match(r"items\[(\d+)\]\.(\w+)=(.*)", line)
                if mm:
                    items.setdefault(int(mm.group(1)), {})[mm.group(2)] = mm.group(3).strip()
        for idx in sorted(items):
            it = items[idx]
            if (it.get("VideoStream") or "Main") != "Main" or it.get("Type") != "dav":
                continue
            if not it.get("FilePath") or not it.get("StartTime") or not it.get("EndTime"):
                continue
            if it["StartTime"][:10] != day:
                continue  # the next-midnight query can spill into the following day
            try:
                size = int(it.get("Length") or 0)
            except ValueError:
                size = 0
            files.append({"start": it["StartTime"], "end": it["EndTime"],
                          "bytes": size, "file": it["FilePath"]})
        files.sort(key=lambda f: f["start"])
    except Exception as e:
        error = str(e) or e.__class__.__name__
    finally:
        if obj:
            try:
                _dvr_text(cam, "/cgi-bin/mediaFileFind.cgi?action=close&object=" + obj, 4096, 6)
            except Exception:
                pass
    with CAM_REC_LOCK:
        CAM_REC_CACHE[key] = {"ts": now, "files": files, "error": error}
    return files, error


def camera_playback_target(cam, start_str):
    """Map a start time to its recording file + offset inside that file."""
    try:
        start_dt = datetime.datetime.strptime(str(start_str or "").strip()[:19],
                                              "%Y-%m-%d %H:%M:%S")
    except ValueError:
        raise ValueError("start time must look like 2026-12-11 21:40:00")
    now = datetime.datetime.now()
    if start_dt > now:
        start_dt = now
    day = start_dt.strftime("%Y-%m-%d")
    files, err = camera_records(cam, day)
    if not files:
        raise RuntimeError(err or "no recordings on %s" % day)

    def parse(t):
        return datetime.datetime.strptime(t.strip()[:19], "%Y-%m-%d %H:%M:%S")

    best = None
    for f in files:
        try:
            fs, fe = parse(f["start"]), parse(f["end"])
        except ValueError:
            continue
        if fs <= start_dt < fe:
            best = (f, fs, fe)
            break
        if fe <= start_dt and (best is None or fe > best[2]):
            best = (f, fs, fe)
    if best is None:
        later = []
        for f in files:
            try:
                if parse(f["start"]) > start_dt:
                    later.append(f)
            except ValueError:
                pass
        if not later:
            raise RuntimeError("no recording covers that time")
        f = min(later, key=lambda x: x["start"])
        fs, fe = parse(f["start"]), parse(f["end"])
        best = (f, fs, fe)
        start_dt = fs
    f, fs, fe = best
    offset = max(0, int((start_dt - fs).total_seconds()))
    remain = max(5, int((fe - start_dt).total_seconds()))
    return f, offset, remain


class DahuaPlaybackStream(object):
    """Client for the DVR's RTSP-over-WebSocket playback tunnel."""

    def __init__(self, cam, filepath):
        self.host = cam["host"]
        self.port = int(cam.get("port") or 80)
        self.user = str(cam.get("user") or "")
        self.password = str(cam.get("password") or "")
        # The DVR expects the extra slash: rtsp://host:80//mnt/dvr/...
        self.rtsp_url = "rtsp://%s:%d//%s" % (self.host, self.port,
                                             str(filepath or "").lstrip("/"))
        self.sock = None
        self.ws_buf = bytearray()
        self.rbuf = bytearray()
        self.pending = []
        self.cseq = 0
        self.auth = ""
        self.method = "OPTIONS"
        self.session = ""

    # -- websocket plumbing ------------------------------------------------
    def _ws_send(self, data, opcode=2):
        mask = secrets.token_bytes(4)
        n = len(data)
        frame = bytearray([0x80 | opcode])
        if n < 126:
            frame.append(0x80 | n)
        elif n < 65536:
            frame.append(0x80 | 126)
            frame += struct.pack(">H", n)
        else:
            frame.append(0x80 | 127)
            frame += struct.pack(">Q", n)
        frame += mask
        frame += bytes(b ^ mask[i & 3] for i, b in enumerate(data))
        self.sock.sendall(frame)

    def _ws_recv(self):
        while True:
            b = self.ws_buf
            if len(b) >= 2:
                opcode = b[0] & 0x0F
                ln = b[1] & 0x7F
                off = 2
                if ln == 126:
                    if len(b) < 4:
                        off = None
                    else:
                        ln = struct.unpack(">H", bytes(b[2:4]))[0]
                        off = 4
                elif ln == 127:
                    if len(b) < 10:
                        off = None
                    else:
                        ln = struct.unpack(">Q", bytes(b[2:10]))[0]
                        off = 10
                if off is not None and len(b) >= off + ln:
                    payload = bytes(b[off:off + ln])
                    del b[:off + ln]
                    if opcode == 0x9:
                        self._ws_send(payload, 0xA)
                        continue
                    if opcode == 0x8:
                        raise RuntimeError("DVR closed the playback stream")
                    if opcode in (0x0, 0x1, 0x2):
                        return payload
                    continue
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("DVR closed the playback stream")
            self.ws_buf += chunk

    def _parse(self, data):
        """Split the tunnel payload into RTSP messages and DAV chunks."""
        self.rbuf += data
        out = []
        while self.rbuf:
            if self.rbuf[0] == 0x24:  # '$' interleaved frame: ch + 4-byte size
                if len(self.rbuf) < 6:
                    break
                ch = self.rbuf[1]
                ln = struct.unpack(">I", bytes(self.rbuf[2:6]))[0]
                if len(self.rbuf) < 6 + ln:
                    break
                out.append(("chunk", ch, bytes(self.rbuf[6:6 + ln])))
                del self.rbuf[:6 + ln]
                continue
            idx = self.rbuf.find(b"\r\n\r\n")
            if idx < 0:
                if len(self.rbuf) > 8192:
                    low = bytes(self.rbuf).decode("latin-1")
                    at = low.find("RTSP/")
                    if at < 0:
                        del self.rbuf[:]
                    else:
                        del self.rbuf[:at]
                break
            head = bytes(self.rbuf[:idx]).decode("latin-1")
            hdrs = {}
            for line in head.split("\r\n")[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    hdrs[k.strip().lower()] = v.strip()
            try:
                clen = int(hdrs.get("content-length") or 0)
            except ValueError:
                clen = 0
            need = idx + 4 + clen
            if len(self.rbuf) < need:
                break
            body = bytes(self.rbuf[idx + 4:need]).decode("utf-8", "replace")
            del self.rbuf[:need]
            out.append(("rtsp", head.split("\r\n")[0], hdrs, body))
        return out

    # -- RTSP handshake ----------------------------------------------------
    def _auth_header(self, challenge):
        text = challenge.strip()
        if text.lower().startswith("digest "):
            text = text[7:]
        params = {}
        for part in text.split(","):
            if "=" in part:
                k, v = part.split("=", 1)
                params[k.strip().lower()] = v.strip().strip('"')
        realm = params.get("realm", "")
        nonce = params.get("nonce", "")
        qop = params.get("qop", "")
        h = lambda s: hashlib.md5(s.encode()).hexdigest()
        ha1 = h("%s:%s:%s" % (self.user, realm, self.password))
        ha2 = h("%s:%s" % (self.method, self.rtsp_url))
        extra = ""
        if qop:
            cnonce = secrets.token_hex(8)
            nc = "00000001"
            resp = h("%s:%s:%s:%s:%s:%s" % (ha1, nonce, nc, cnonce, "auth", ha2))
            extra = ', qop="auth", nc=%s, cnonce="%s"' % (nc, cnonce)
        else:
            resp = h("%s:%s:%s" % (ha1, nonce, ha2))
        return ('Authorization: Digest username="%s", realm="%s", nonce="%s", '
                'uri="%s", response="%s"%s\r\n'
                % (self.user, realm, nonce, self.rtsp_url, resp, extra))

    def _request(self, method, extra="", suffix=""):
        self.cseq += 1
        return ("%s %s%s RTSP/1.0\r\nCSeq: %d\r\n%s%s\r\n"
                % (method, self.rtsp_url, suffix, self.cseq,
                   self.auth, extra)).encode()

    def _send(self, method, extra="", suffix=""):
        self.method = method
        self._last = (method, extra, suffix)
        self._ws_send(self._request(method, extra, suffix))

    def open(self, offset):
        sock = socket.create_connection((self.host, self.port), timeout=10)
        sock.settimeout(20)
        key = base64.b64encode(secrets.token_bytes(16)).decode()
        sock.sendall(("GET /rtspoverwebsocket HTTP/1.1\r\n"
                      "Host: %s:%d\r\n"
                      "Upgrade: websocket\r\n"
                      "Connection: Upgrade\r\n"
                      "Sec-WebSocket-Key: %s\r\n"
                      "Sec-WebSocket-Version: 13\r\n\r\n"
                      % (self.host, self.port, key)).encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = sock.recv(4096)
            if not chunk:
                sock.close()
                raise RuntimeError("DVR closed the playback socket")
            head += chunk
            if len(head) > 65536:
                sock.close()
                raise RuntimeError("unexpected answer from the DVR")
        head, rest = head.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            sock.close()
            raise RuntimeError("DVR refused playback: %s"
                               % head.split(b"\r\n")[0].decode("latin-1"))
        self.sock = sock
        self.ws_buf = bytearray(rest)
        self.rbuf = bytearray()
        self._send("OPTIONS")
        stage = "options"
        tries = 0
        deadline = time.time() + 15
        while time.time() < deadline:
            for item in self._parse(self._ws_recv()):
                if item[0] == "chunk":
                    if item[1] == 0 and item[2]:
                        self.pending.append(item[2])
                    continue
                status, hdrs = item[1], item[2]
                if status.startswith("RTSP/1.0 401"):
                    tries += 1
                    if tries > 4:
                        raise RuntimeError("DVR rejected the camera login")
                    self.auth = self._auth_header(hdrs.get("www-authenticate", ""))
                    self._send(*self._last)
                    continue
                if not status.startswith("RTSP/1.0 200"):
                    raise RuntimeError("DVR playback error: %s" % status[9:])
                if stage == "options":
                    stage = "describe"
                    self._send("DESCRIBE", "Accept: application/sdp\r\n")
                elif stage == "describe":
                    stage = "setup"
                    self._send("SETUP",
                               "Transport: DH/AVP/TCP;unicast;interleaved=0-1\r\n",
                               "/trackID=0")
                elif stage == "setup":
                    self.session = (hdrs.get("session") or "").split(";")[0]
                    stage = "play"
                    self._send("PLAY", "Session: %s\r\nRange: npt=%d-\r\n"
                               % (self.session, max(0, int(offset))))
                else:
                    return
        raise RuntimeError("DVR playback did not start in time")

    def chunks(self):
        for chunk in self.pending:
            yield chunk
        self.pending = []
        while True:
            for item in self._parse(self._ws_recv()):
                if item[0] == "chunk":
                    if item[1] == 0 and item[2]:
                        yield item[2]
                    continue
                head, body = item[1], item[3]
                if "OffLine" in head or "OffLine" in body:
                    return

    def close(self):
        sock, self.sock = self.sock, None
        if sock:
            try:
                sock.close()
            except Exception:
                pass


def _cam_play_pump(sess):
    proc, stream = sess["proc"], sess["stream"]
    try:
        for chunk in stream.chunks():
            if sess["stop"].is_set():
                break
            proc.stdin.write(chunk)
    except (BrokenPipeError, OSError):
        pass
    except Exception as e:
        log("camera playback %s ended: %r" % (sess["cam"], e))
    finally:
        stream.close()
        try:
            proc.stdin.close()
        except Exception:
            pass


def cam_play_stop(cam_id):
    with _CAM_PLAY_LOCK:
        sess = _CAM_PLAY.pop(cam_id, None)
    if not sess:
        return
    sess["stop"].set()
    try:
        sess["stream"].close()
    except Exception:
        pass
    proc = sess.get("proc")
    try:
        if proc and proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3)
    except Exception:
        pass
    try:
        sess["log"].close()
    except Exception:
        pass


def cam_play_start(cam, start_str, minutes):
    binary = ffmpeg_binary()
    if not binary:
        raise RuntimeError("playback needs ffmpeg in the HomeNAS bin folder")
    f, offset, remain = camera_playback_target(cam, start_str)
    try:
        minutes = int(minutes)
    except (TypeError, ValueError):
        minutes = 10
    dur = max(5, min(max(1, minutes) * 60, remain))
    cam_play_stop(cam["id"])
    stream = DahuaPlaybackStream(cam, f["file"])
    stream.open(offset)
    CAM_PLAY_DIR.mkdir(parents=True, exist_ok=True)
    logf = open(CAM_PLAY_DIR / (re.sub(r"[^A-Za-z0-9_-]", "_", cam["id"]) + ".log"), "wb")
    args = [binary, "-hide_banner", "-loglevel", "warning",
            "-fflags", "+genpts", "-f", "dhav", "-i", "pipe:0",
            "-t", str(dur), "-c:v", "libx264", "-preset", "ultrafast",
            "-tune", "zerolatency", "-crf", "24", "-g", "30",
            "-an", "-f", "mp4",
            "-movflags", "frag_keyframe+empty_moov+default_base_moof",
            "-frag_duration", "500000", "pipe:1"]
    kw = {"creationflags": 0x08000000} if IS_WIN else {}
    try:
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=logf, close_fds=True, **kw)
    except Exception:
        stream.close()
        logf.close()
        raise
    sess = {"cam": cam["id"], "proc": proc, "stream": stream, "log": logf,
            "stop": threading.Event(), "started": time.time(), "file": f,
            "offset": offset, "seconds": dur}
    with _CAM_PLAY_LOCK:
        _CAM_PLAY[cam["id"]] = sess
    threading.Thread(target=_cam_play_pump, args=(sess,), daemon=True).start()
    return sess


# ------------------------------------------------------ camera activity events
# DVRs/NVRs push motion events on their event stream (eventManager.cgi attach).
# The hub keeps one listener per DVR running while the hub runs, merges the
# events of each camera into short activity windows and stores them per day in
# data/cam_events/YYYY-MM-DD.json (going forward only - the DVR keeps no usable
# history over HTTP). The Playback dialog lists the windows for the chosen day
# and jumps to the footage with one click.
CAM_EVENT_DIR = DATA / "cam_events"
CAM_EVENT_KEEP_DAYS = 30
CAM_EVENT_GAP = 45          # events on one camera closer than this are one window
CAM_EVENT_LEAD = 30         # play from this many seconds before the first event
CAM_EVENT_CODES = "SmartMotionDetect,VideoMotion"

_cam_ev_lock = threading.Lock()
_cam_ev_live = {}           # device key -> {connected, since, error, lastEvent, events}
_cam_ev_live_lock = threading.Lock()
_cam_ev_threads = {}        # device key -> {thread, stop, sig}


def cam_events_path(day):
    return CAM_EVENT_DIR / ("%s.json" % day)


def cam_events_load(day):
    try:
        raw = json.loads(cam_events_path(day).read_text("utf-8"))
    except Exception:
        return {"date": day, "windows": {}}
    wins = raw.get("windows") if isinstance(raw, dict) else None
    return {"date": day, "windows": wins if isinstance(wins, dict) else {}}


def cam_events_save(day, doc):
    try:
        CAM_EVENT_DIR.mkdir(parents=True, exist_ok=True)
        tmp = cam_events_path(day).with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, separators=(",", ":")), "utf-8")
        os.replace(tmp, cam_events_path(day))
    except OSError as e:
        log("camera activity save failed: %r" % e)


def cam_event_record(cam_id, kind="motion", when=None):
    """Add one motion event to that camera's activity for the day."""
    when = time.time() if when is None else float(when)
    day = time.strftime("%Y-%m-%d", time.localtime(when))
    t = int(when)
    with _cam_ev_lock:
        doc = cam_events_load(day)
        wins = doc["windows"].setdefault(cam_id, [])
        if wins and 0 <= t - int(wins[-1].get("e") or 0) <= CAM_EVENT_GAP:
            w = wins[-1]
            w["e"] = max(int(w.get("e") or t), t)
            w["n"] = int(w.get("n") or 0) + 1
            if kind == "person":
                w["k"] = "person"
        else:
            wins.append({"s": t, "e": t, "n": 1, "k": kind})
        cam_events_save(day, doc)


def cam_events_day(cam_id, day):
    """Activity windows of one camera on one day, oldest first."""
    with _cam_ev_lock:
        wins = cam_events_load(day)["windows"].get(cam_id) or []
    out = []
    for w in wins:
        try:
            s = int(w.get("s") or 0)
            e = int(w.get("e") or s)
        except (AttributeError, TypeError, ValueError):
            continue
        if s <= 0:
            continue
        e = max(s, e)
        lead = s - CAM_EVENT_LEAD  # the footage captures what led up to the event
        if time.strftime("%Y-%m-%d", time.localtime(lead)) != day:
            lead = s
        out.append({"start": s, "end": e, "n": max(1, int(w.get("n") or 1)),
                    "kind": w.get("k") or "motion",
                    "from": time.strftime("%H:%M:%S", time.localtime(s)),
                    "to": time.strftime("%H:%M:%S", time.localtime(e)),
                    "at": time.strftime("%H:%M:%S", time.localtime(lead))})
    out.sort(key=lambda x: x["start"])
    return out


def cam_events_prune():
    try:
        cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - CAM_EVENT_KEEP_DAYS * 86400))
        for f in CAM_EVENT_DIR.glob("*.json"):
            if re.match(r"^\d{4}-\d{2}-\d{2}\.json$", f.name) and f.name[:10] < cutoff:
                try:
                    f.unlink()
                except OSError:
                    pass
    except OSError:
        pass


def cam_event_parse(line):
    """'Code=VideoMotion;action=Stop;index=1;data={...}' -> dict or None."""
    m = re.match(r"^Code=(\w+);action=(\w+);index=(\d+)", (line or "").strip())
    if not m:
        return None
    code = m.group(1)
    return {"code": code, "action": m.group(2), "index": int(m.group(3)),
            "kind": "person" if code.lower().startswith("smartmotion") else "motion"}


def cam_event_cam_for(cams, index):
    """DVR event streams number channels from 0: index 0 is channel 1."""
    for c in cams:
        if int(c.get("channel") or 0) == index + 1:
            return c
    for c in cams:
        if index >= 1 and int(c.get("channel") or 0) == index:
            return c
    return None


def _cam_ev_live_set(key, **kw):
    with _cam_ev_live_lock:
        ent = _cam_ev_live.setdefault(key, {"connected": False, "since": 0, "error": "",
                                            "lastEvent": 0, "events": 0})
        ent.update(kw)


def cam_event_stream_once(cams, key, stop):
    """Read one DVR's event stream until it drops or stop is set."""
    head = cams[0]
    path = "/cgi-bin/eventManager.cgi?action=attach&codes=[%s]&heartbeat=5" % CAM_EVENT_CODES
    req = urllib.request.Request("http://%s:%d%s" % (head["host"], head["port"], path))
    req.add_header("User-Agent", "HomeNAS/%s" % VERSION)
    up = camera_opener(head).open(req, timeout=15)
    _cam_ev_live_set(key, connected=True, since=int(time.time()), error="")
    buf = b""
    try:
        while not stop.is_set():
            try:
                chunk = up.read1(4096)
            except (socket.timeout, TimeoutError):
                break  # heartbeats stopped: reconnect
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                ev = cam_event_parse(raw.decode("utf-8", "replace"))
                if not ev:
                    continue
                cam = cam_event_cam_for(cams, ev["index"])
                if not cam:
                    continue
                cam_event_record(cam["id"], ev["kind"])
                with _cam_ev_live_lock:
                    ent = _cam_ev_live.setdefault(key, {"connected": True, "since": 0, "error": "",
                                                        "lastEvent": 0, "events": 0})
                    ent["lastEvent"] = int(time.time())
                    ent["events"] = int(ent.get("events") or 0) + 1
            if len(buf) > 262144:
                buf = b""
    finally:
        try:
            up.close()
        except Exception:
            pass


def cam_event_worker(cams, key, stop):
    delay = 3.0
    last_err, last_log = None, 0.0
    while not stop.is_set():
        t0 = time.time()
        err = ""
        try:
            cam_event_stream_once(cams, key, stop)
            err = "event stream closed by the DVR"
        except Exception as e:
            err = str(e) or e.__class__.__name__
        if stop.is_set():
            break
        _cam_ev_live_set(key, connected=False, error=err)
        if err != last_err or time.time() - last_log > 600:
            log("camera activity %s: %s" % (key, err))
            last_err, last_log = err, time.time()
        if time.time() - t0 > 20:
            delay = 3.0
        stop.wait(delay)
        delay = min(30.0, delay * 2)


def cam_event_groups(cams):
    """Cameras that share one DVR (same host, port and login)."""
    groups = {}
    for c in cams:
        key = "%s:%d|%s" % (c["host"], c["port"], c["user"])
        groups.setdefault(key, []).append(c)
    return {k: sorted(v, key=lambda c: int(c.get("channel") or 1)) for k, v in groups.items()}


def cam_event_refresh():
    """Start/stop one listener per DVR the camera list points at."""
    groups = cam_event_groups(cameras_load())
    for key in list(_cam_ev_threads):
        if key not in groups:
            _cam_ev_threads[key]["stop"].set()
            del _cam_ev_threads[key]
    for key, cams in groups.items():
        sig = tuple((c["id"], c["channel"], c["host"], c["port"], c["user"], c["password"]) for c in cams)
        cur = _cam_ev_threads.get(key)
        if cur and cur["sig"] == sig:
            continue
        if cur:
            cur["stop"].set()
        stop = threading.Event()
        t = threading.Thread(target=cam_event_worker, args=(cams, key, stop), daemon=True,
                             name="cam-events-" + key)
        _cam_ev_threads[key] = {"thread": t, "stop": stop, "sig": sig}
        t.start()


def cam_event_loop(every=15.0):
    cam_events_prune()
    log("camera activity listener started (codes=%s)" % CAM_EVENT_CODES)
    while True:
        try:
            cam_event_refresh()
        except Exception as e:
            log("camera activity refresh failed: %r" % e)
        time.sleep(every)


# ---------------------------------------------------------------- windows tools

TOOLS = {
    "diskmgmt": ("Disk Management", "diskmgmt.msc"),
    "devmgmt": ("Device Manager", "devmgmt.msc"),
    "eventvwr": ("Event Viewer", "eventvwr.msc"),
    "services": ("Services", "services.msc"),
    "taskmgr": ("Task Manager", "taskmgr.exe"),
    "printers": ("Printers & scanners", "ms-settings:printers"),
    "windowsupdate": ("Windows Update", "ms-settings:windowsupdate"),
    "security": ("Windows Security", "windowsdefender:"),
    "resmon": ("Resource Monitor", "resmon.exe"),
}
_sysinfo_cache = {"ts": 0.0, "data": None, "error": ""}
_sysinfo_lock = threading.Lock()

SYSINFO_PS = r"""
$ErrorActionPreference='SilentlyContinue'
$out=@{}
$out.disks=@(Get-PhysicalDisk | ForEach-Object { [pscustomobject]@{
  name=[string]$_.FriendlyName; media=[string]$_.MediaType; health=[string]$_.HealthStatus;
  status=[string]$_.OperationalStatus; size=[int64]$_.Size} })
$out.volumes=@(Get-Volume | Where-Object { $_.DriveLetter } | ForEach-Object { [pscustomobject]@{
  letter=[string]$_.DriveLetter; label=[string]$_.FileSystemLabel; fs=[string]$_.FileSystem;
  health=[string]$_.HealthStatus; size=[int64]$_.Size; free=[int64]$_.SizeRemaining} })
$pending=$false
if(Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending'){$pending=$true}
if(Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired'){$pending=$true}
$out.pendingReboot=$pending
$def=$null
$m=Get-MpComputerStatus
if($m){ $def=@{av=[bool]$m.AntivirusEnabled;rt=[bool]$m.RealTimeProtectionEnabled;
  sig=[string]$m.AntivirusSignatureLastUpdated} }
$out.defender=$def
$out.deviceErrors=@(Get-PnpDevice -Status Error | Select-Object -First 12 | ForEach-Object { [string]$_.FriendlyName })
$out.bitlocker=@(Get-BitLockerVolume | Select-Object -First 8 | ForEach-Object { [pscustomobject]@{
  mount=[string]$_.MountPoint; status=[string]$_.ProtectionStatus} })
$out | ConvertTo-Json -Depth 4 -Compress
"""


def sysinfo(force=False):
    if not IS_WIN:
        return {"ok": False, "error": "Windows tools are available on the Windows hub only"}
    with _sysinfo_lock:
        if not force and _sysinfo_cache["data"] is not None and time.time() - _sysinfo_cache["ts"] < 120:
            return _sysinfo_cache["data"]
        try:
            p = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive",
                                "-ExecutionPolicy", "Bypass", "-Command", SYSINFO_PS],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               timeout=30, creationflags=0x08000000)
            raw = p.stdout.decode("mbcs", "replace").strip()
            data = json.loads(raw) if raw else {}
            data = {"ok": True, "disks": data.get("disks") or [],
                    "volumes": data.get("volumes") or [],
                    "pendingReboot": bool(data.get("pendingReboot")),
                    "defender": data.get("defender"),
                    "deviceErrors": data.get("deviceErrors") or [],
                    "bitlocker": data.get("bitlocker") or [],
                    "scanned": int(time.time())}
            _sysinfo_cache.update({"ts": time.time(), "data": data, "error": ""})
        except Exception as e:
            data = {"ok": False, "error": "could not read Windows status: %r" % e}
            _sysinfo_cache.update({"ts": time.time(), "data": data, "error": str(e)})
        return data


def open_tool(key):
    if not IS_WIN:
        raise ValueError("Windows tools can only be opened on the hub PC")
    item = TOOLS.get(str(key or ""))
    if not item:
        raise ValueError("unknown tool")
    subprocess.Popen(["powershell.exe", "-NoProfile", "-Command",
                      "Start-Process '%s'" % item[1]],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=0x08000000)
    return item[0]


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

    def _serve_art(self, data, ctype):
        etag = '"' + hashlib.sha1(data).hexdigest() + '"'
        cache = "private, max-age=0, must-revalidate"
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", cache)
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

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
        try:
            real = inside_roots(path)
            if not real or not os.path.isfile(real):
                self._send(404, "file not found", "text/plain; charset=utf-8")
                return
            size = os.path.getsize(real)
            handle = open(real, "rb")
        except OSError:
            self._json({"ok": False,
                        "error": "this file is not readable right now (cloud placeholder or locked)"}, 409)
            return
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
                handle.close()
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            code = 206
        length = 0 if size == 0 else end - start + 1
        try:
            handle.seek(start)
            first = handle.read(min(262144, length)) if length else b""
        except OSError:
            handle.close()
            self._json({"ok": False,
                        "error": "this file is not readable right now (cloud placeholder or locked)"}, 409)
            return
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
        if getattr(self, "_dlna", False):
            self.send_header("transferMode.dlna.org", "Streaming")
            self.send_header("contentFeatures.dlna.org",
                             "DLNA.ORG_OP=01;DLNA.ORG_CI=0;"
                             "DLNA.ORG_FLAGS=01700000000000000000000000000000")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            left = length
            chunk = first
            while chunk and left > 0:
                self.wfile.write(chunk)
                left -= len(chunk)
                if left <= 0:
                    break
                chunk = handle.read(min(262144, left))
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            handle.close()

    def _serve_zip(self):
        z = deliverable_zip()
        if not z:
            self._json({"ok": False, "error": "HomeNAS-Final.zip is not next to this install"}, 404)
            return
        size = z.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", 'attachment; filename="HomeNAS-Final.zip"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            with open(z, "rb") as f:
                while True:
                    chunk = f.read(524288)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _soap(self, inner):
        xml = ('<?xml version="1.0" encoding="utf-8"?>'
               '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
               's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
               "<s:Body>%s</s:Body></s:Envelope>" % inner)
        self._send(200, xml, 'text/xml; charset="utf-8"')

    def _peer_serve_file(self):
        q = self._query()
        host = (q.get("host") or [""])[0]
        fpath = (q.get("path") or [""])[0]
        inline = (q.get("inline") or ["0"])[0] == "1"
        dl = (q.get("dl") or ["0"])[0] == "1"
        if _peer_is_self(host):
            self._serve_file()
            return
        conn = None
        try:
            conn = http.client.HTTPConnection(host, HUB_PORT, timeout=120)
            req = "/api/fs/file?path=" + urllib.parse.quote(fpath, safe="")
            if inline:
                req += "&inline=1"
            headers = {}
            if self.headers.get("Range"):
                headers["Range"] = self.headers.get("Range")
            conn.request("GET", req, headers=headers)
            resp = conn.getresponse()
            self.send_response(resp.status)
            for h in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                v = resp.getheader(h)
                if v:
                    self.send_header(h, v)
            if dl:
                name = os.path.basename((fpath or "").replace("\\", "/")) or "download"
                self.send_header("Content-Disposition",
                                 'attachment; filename="%s"' % re.sub(r'["\r\n]', "_", name))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            try:
                while True:
                    chunk = resp.read(262144)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass
        except Exception as e:
            try:
                self._json({"ok": False, "error": "peer file: %s" % e}, 502)
            except Exception:
                pass
        finally:
            if conn is not None:
                conn.close()

    def _peer_text(self):
        q = self._query()
        host = (q.get("host") or [""])[0]
        fpath = (q.get("path") or [""])[0]
        if _peer_is_self(host):
            real = inside_roots(fpath)
            if not real or not os.path.isfile(real):
                self._json({"ok": False, "error": "file not found"}, 404)
                return
            with open(real, "rb") as f:
                raw = f.read(262144)
            if b"\x00" in raw[:4096]:
                self._json({"ok": False, "error": "binary file"}, 415)
                return
            self._json({"ok": True, "text": raw.decode("utf-8", "replace"),
                        "truncated": os.path.getsize(real) > len(raw)})
            return
        try:
            data = _peer_json(_peer_base(host) + "/api/fs/text?path="
                              + urllib.parse.quote(fpath, safe=""))
            self._json(data)
        except urllib.error.HTTPError as e:
            try:
                data = json.loads(e.read().decode("utf-8", "replace"))
            except Exception:
                data = {"ok": False, "error": "HTTP %d" % e.code}
            self._json(data, e.code)
        except Exception as e:
            self._json({"ok": False, "error": "peer text: %s" % e}, 502)

    def _camera_by_id(self):
        cam_id = (self._query().get("id") or [""])[0]
        for cam in cameras_load():
            if cam["id"] == cam_id:
                return cam
        return None

    def _camera_snapshot(self):
        cam = self._camera_by_id()
        if not cam:
            self._json({"ok": False, "error": "camera not found"}, 404)
            return
        try:
            data, ctype = camera_snapshot(cam)
            self._send(200, data, ctype)
        except Exception as e:
            log("camera snapshot %s failed: %r" % (cam["id"], e))
            self._json({"ok": False, "error": "camera unreachable: %s" % e}, 502)

    def _camera_hd(self):
        cam = self._camera_by_id()
        if not cam:
            self._json({"ok": False, "error": "camera not found"}, 404)
            return
        try:
            data = camera_hd(cam)
            self._send(200, data, "image/jpeg")
        except Exception as e:
            log("camera hd %s failed: %r" % (cam["id"], e))
            self._json({"ok": False, "error": "HD view unavailable: %s" % e}, 502)

    def _camera_stream(self):
        cam = self._camera_by_id()
        if not cam:
            self._json({"ok": False, "error": "camera not found"}, 404)
            return
        try:
            upstream = camera_fetch(cam, "mjpeg", timeout=20)
        except Exception as e:
            log("camera stream %s failed: %r" % (cam["id"], e))
            self._json({"ok": False, "error": "camera unreachable: %s" % e}, 502)
            return
        try:
            ctype = upstream.headers.get("Content-Type") \
                or "multipart/x-mixed-replace; boundary=myboundary"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Pragma", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            while True:
                chunk = upstream.read(16384)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:
            log("camera stream %s ended: %r" % (cam["id"], e))
        finally:
            try:
                upstream.close()
            except Exception:
                pass

    def _camera_recordings(self):
        cam = self._camera_by_id()
        if not cam:
            self._json({"ok": False, "error": "camera not found"}, 404)
            return
        day = (self._query().get("date") or [""])[0].strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", day):
            day = time.strftime("%Y-%m-%d")
        files, error = camera_records(cam, day)
        self._json({"ok": not error, "error": error, "date": day,
                    "files": [{"start": f["start"], "end": f["end"],
                               "bytes": f["bytes"]} for f in files],
                    "has_ffmpeg": bool(ffmpeg_binary())})

    def _camera_playback(self):
        cam = self._camera_by_id()
        if not cam:
            self._json({"ok": False, "error": "camera not found"}, 404)
            return
        q = self._query()
        start = (q.get("start") or [""])[0].replace("T", " ").strip()
        try:
            minutes = int((q.get("minutes") or ["10"])[0])
        except ValueError:
            minutes = 10
        minutes = max(1, min(180, minutes))
        try:
            sess = cam_play_start(cam, start, minutes)
        except Exception as e:
            log("camera playback %s failed: %r" % (cam["id"], e))
            self._json({"ok": False, "error": str(e) or e.__class__.__name__}, 502)
            return
        proc = sess["proc"]
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            out = proc.stdout
            while True:
                chunk = out.read1(65536)
                if not chunk:
                    break
                self.wfile.write(("%x\r\n" % len(chunk)).encode("ascii")
                                 + chunk + b"\r\n")
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:
            log("camera playback %s ended: %r" % (cam["id"], e))
        finally:
            cam_play_stop(cam["id"])

    def _camera_events(self):
        cam = self._camera_by_id()
        if not cam:
            self._json({"ok": False, "error": "camera not found"}, 404)
            return
        day = (self._query().get("date") or [""])[0].strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", day):
            day = time.strftime("%Y-%m-%d")
        key = "%s:%d|%s" % (cam["host"], cam["port"], cam["user"])
        with _cam_ev_live_lock:
            ent = dict(_cam_ev_live.get(key) or {})
        live = {"connected": bool(ent.get("connected")),
                "since": int(ent.get("since") or 0),
                "error": ent.get("error") or "",
                "lastEvent": int(ent.get("lastEvent") or 0),
                "events": int(ent.get("events") or 0)}
        self._json({"ok": True, "date": day, "events": cam_events_day(cam["id"], day),
                    "live": live, "today": time.strftime("%Y-%m-%d"),
                    "keepDays": CAM_EVENT_KEEP_DAYS, "gap": CAM_EVENT_GAP})

    def do_HEAD(self):
        path = self.path.split("?")[0]
        if path == "/dlna/media":
            q = self._query()
            real = inside_roots((q.get("path") or [""])[0])
            if real and os.path.isfile(real):
                size = os.path.getsize(real)
                ctype = mimetypes.guess_type(real)[0] or "application/octet-stream"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(size))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("transferMode.dlna.org", "Streaming")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                return
        self.send_response(200 if path == "/" else 404)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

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
            elif path == "/sw.js":
                self._file(WEB / "sw.js", "application/javascript; charset=utf-8")
            elif path == "/icon-192.png":
                self._file(WEB / "icon-192.png", "image/png")
            elif path == "/icon-512.png":
                self._file(WEB / "icon-512.png", "image/png")
            elif path in ("/guide", "/guide.html"):
                self._file(ROOT / "START-HERE.html", "text/html; charset=utf-8")
            elif path == "/app.apk":
                apk = Path(APK)
                if not apk.is_file():
                    self._json({"ok": False,
                                "error": "Phone app is not bundled with this install. "
                                         "Reinstall from HomeNAS-Final.zip."}, 404)
                    return
                self._send(200, apk.read_bytes(), "application/vnd.android.package-archive",
                           {"Content-Disposition": 'attachment; filename="HomeNAS-Phone.apk"'})
            elif path == "/pair":
                self._send(200, PAIR_PAGE, "text/html; charset=utf-8")
            elif path == "/vendor/qrcode.js":
                self._file(WEB / "vendor" / "qrcode.js", "application/javascript; charset=utf-8")
            elif path == "/api/pair":
                self._json(pair_info())
            elif path == "/api/whoami":
                self._json({"ok": True, "host": host_name(), "hubPort": HUB_PORT})
            elif path == "/api/status":
                self._json(status_payload())
            elif path == "/update.json":
                self._json(update_info())
            elif path == "/api/update":
                self._json(update_check(force=(self._query().get("force") or ["0"])[0] == "1"))
            elif path == "/api/cloud":
                self._json({"providers": cloud_folders()})
            elif path == "/manifest.webmanifest":
                self._file(WEB / "manifest.webmanifest",
                           "application/manifest+json; charset=utf-8")
            elif path == "/download/HomeNAS.zip":
                self._serve_zip()
            elif path == "/dlna/description.xml":
                cfg = dlna_config()
                self._send(200, DLNA_DESC.format(
                    dtype=DLNA_DEVICE_TYPE, name=_xml(cfg["name"]),
                    version=VERSION, udn=dlna_uuid(), cds=DLNA_CDS_TYPE),
                    "text/xml; charset=utf-8")
            elif path == "/dlna/cds.xml":
                self._send(200, DLNA_SCPD, "text/xml; charset=utf-8")
            elif path == "/dlna/media":
                self._dlna = True
                self._serve_file()
            elif path == "/api/dlna":
                self._json(dlna_status())
            elif path == "/api/lan/scan":
                self._json(lan_scan(force=(self._query().get("force") or ["0"])[0] == "1"))
            elif path == "/api/tailscale":
                self._json(tailscale_status(force=(self._query().get("force") or ["0"])[0] == "1"))
            elif path == "/api/phones":
                self._json({"ok": True, "phones": phones_public()})
            elif path == "/api/phone/list":
                q = self._query()
                try:
                    self._json(phone_list((q.get("ip") or [""])[0],
                                          (q.get("root") or ["0"])[0],
                                          (q.get("path") or [""])[0]))
                except ValueError as e:
                    self._json({"ok": False, "error": str(e)}, 400)
                except Exception as e:
                    self._json({"ok": False, "error": "phone: %s" % e}, 502)
            elif path == "/api/phone/file":
                q = self._query()
                try:
                    r = phone_open((q.get("ip") or [""])[0],
                                   (q.get("root") or ["0"])[0],
                                   (q.get("path") or [""])[0])
                except ValueError as e:
                    self._json({"ok": False, "error": str(e)}, 400)
                    return
                except Exception as e:
                    self._json({"ok": False, "error": "phone: %s" % e}, 502)
                    return
                try:
                    name = os.path.basename((q.get("path") or ["file"])[0]) or "file"
                    self.send_response(200)
                    self.send_header("Content-Type",
                                     r.headers.get("Content-Type") or "application/octet-stream")
                    clen = r.headers.get("Content-Length")
                    if clen:
                        self.send_header("Content-Length", clen)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Disposition",
                                     'inline; filename="%s"' % re.sub(r'["\r\n]', "_", name))
                    self.end_headers()
                    while True:
                        chunk = r.read(262144)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                except Exception:
                    pass
                finally:
                    try:
                        r.close()
                    except Exception:
                        pass
            elif path == "/api/peer/roots":
                q = self._query()
                try:
                    self._json(peer_roots((q.get("host") or [""])[0]))
                except ValueError as e:
                    self._json({"ok": False, "error": str(e)}, 400)
                except Exception as e:
                    self._json({"ok": False, "error": "peer: %s" % e}, 502)
            elif path == "/api/peer/browse":
                q = self._query()
                try:
                    self._json(peer_browse((q.get("host") or [""])[0],
                                           (q.get("path") or [""])[0]))
                except ValueError as e:
                    self._json({"ok": False, "error": str(e)}, 400)
                except (PermissionError, FileNotFoundError) as e:
                    self._json({"ok": False, "error": str(e)}, 404)
                except Exception as e:
                    self._json({"ok": False, "error": "peer: %s" % e}, 502)
            elif path == "/api/peer/media":
                q = self._query()
                try:
                    limit = int((q.get("limit") or ["400"])[0])
                except ValueError:
                    limit = 400
                limit = max(1, min(1500, limit))
                try:
                    self._json(peer_media((q.get("host") or [""])[0],
                                          (q.get("root") or [""])[0],
                                          (q.get("kind") or ["all"])[0],
                                          limit))
                except ValueError as e:
                    self._json({"ok": False, "error": str(e)}, 400)
                except PermissionError as e:
                    self._json({"ok": False, "error": str(e)}, 403)
                except Exception as e:
                    self._json({"ok": False, "error": "peer: %s" % e}, 502)
            elif path == "/api/peer/art":
                q = self._query()
                try:
                    data, ctype = peer_art((q.get("host") or [""])[0],
                                           (q.get("path") or [""])[0])
                except ValueError as e:
                    self._json({"ok": False, "error": str(e)}, 400)
                    return
                except FileNotFoundError:
                    self._json({"ok": False, "error": "no album art"}, 404)
                    return
                except Exception as e:
                    self._json({"ok": False, "error": "peer: %s" % e}, 502)
                    return
                self._serve_art(data, ctype)
            elif path == "/api/peer/file":
                self._peer_serve_file()
            elif path == "/api/peer/text":
                self._peer_text()
            elif path == "/api/printers":
                self._json(discover_printers(
                    force=(self._query().get("force") or ["0"])[0] == "1"))
            elif path == "/api/cameras":
                cams = cameras_load()
                self._json({"ok": True, "cameras": [camera_public(c) for c in cams]})
            elif path == "/api/cameras/sync":
                if not _lan_client(self.client_address[0]):
                    self._json({"ok": False, "error": "LAN only"}, 403)
                else:
                    self._json(cameras_sync_export())
            elif path == "/api/cameras/snapshot":
                self._camera_snapshot()
            elif path == "/api/cameras/hd":
                self._camera_hd()
            elif path == "/api/cameras/stream":
                self._camera_stream()
            elif path == "/api/cameras/recordings":
                self._camera_recordings()
            elif path == "/api/cameras/events":
                self._camera_events()
            elif path == "/api/cameras/playback":
                self._camera_playback()
            elif path == "/api/phone":
                self._json(phone_devices())
            elif path == "/api/sysinfo":
                self._json(sysinfo(force=(self._query().get("force") or ["0"])[0] == "1"))
            elif path == "/api/autostart":
                self._json(autostart_status())
            elif path == "/api/speedtest":
                size = min(max(int((self._query().get("kb") or ["2048"])[0] or 2048), 64), 65536) * 1024
                blob = os.urandom(min(size, 1048576))
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(size))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                try:
                    left = size
                    while left > 0:
                        chunk = blob if left > len(blob) else blob[:left]
                        self.wfile.write(chunk)
                        left -= len(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    pass
            elif path == "/api/art/search":
                q = self._query()
                try:
                    results = search_album_art((q.get("q") or [""])[0])
                except ValueError as e:
                    self._json({"ok": False, "error": str(e)}, 400)
                    return
                except Exception as e:
                    self._json({"ok": False, "error": "cover search failed: %s" % e}, 502)
                    return
                self._json({"ok": True, "results": results})
            elif path == "/api/art":
                q = self._query()
                p = (q.get("path") or [""])[0]
                if (q.get("meta") or ["0"])[0] == "1":
                    self._json({"ok": True, **art_meta(p)})
                else:
                    art = album_art(p)
                    if not art:
                        self._json({"ok": False, "error": "no album art"}, 404)
                    else:
                        self._serve_art(art[0], art[1])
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
                try:
                    limit = int((q.get("limit") or ["400"])[0])
                except ValueError:
                    limit = 400
                limit = max(1, min(1500, limit))
                self._json({"ok": True, "items": scan_media(
                    (q.get("root") or [""])[0],
                    (q.get("kind") or ["all"])[0],
                    limit=limit)})
            else:
                self._send(404, "not found", "text/plain; charset=utf-8")
        except PermissionError as e:
            self._json({"ok": False, "error": str(e)}, 403)
        except Exception as e:
            log("GET %s failed: %r\n%s" % (path, e, traceback.format_exc()))
            self._json({"ok": False, "error": str(e)}, 500)

    def do_POST(self):
        path = self.path.split("?")[0]

        if path == "/dlna/cds/control":
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            try:
                inner = dlna_soap(raw.decode("utf-8", "replace"),
                                  self.headers.get("Host") or primary_ip())
            except Exception as e:
                log("dlna soap failed: %r" % e)
                self._send(500, "error", "text/plain; charset=utf-8")
                return
            self._soap(inner)
            return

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

        if path == "/api/phone/upload":
            try:
                q = self._query()
                ip = (q.get("ip") or [""])[0]
                root = (q.get("root") or ["0"])[0]
                rel = (q.get("path") or [""])[0]
                name = (q.get("name") or [""])[0]
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0:
                    self._json({"ok": False, "error": "empty upload"}, 400)
                    return
                result = phone_upload(ip, root, rel, name, self.rfile.read, length)
                self._json({"ok": True, "entry": result})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:
                log("phone upload failed: %r" % e)
                self._json({"ok": False, "error": str(e)}, 502)
            return

        if path == "/api/peer/upload":
            if self.headers.get("X-HomeNAS") != "1":
                self._json({"ok": False, "error": "upload header missing"}, 403)
                return
            try:
                q = self._query()
                host = (q.get("host") or [""])[0]
                ddir = (q.get("dir") or [""])[0]
                name = (q.get("name") or [""])[0]
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0:
                    self._json({"ok": False, "error": "empty upload"}, 400)
                    return
                entry = peer_upload(host, ddir, name, self.rfile.read, length)
                self._json({"ok": True, "entry": entry})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:
                log("peer upload failed: %r" % e)
                self._json({"ok": False, "error": str(e)}, 500)
            return

        ctype = (self.headers.get("Content-Type") or "").lower()
        if "application/json" not in ctype:
            self._json({"ok": False, "error": "JSON body expected"}, 415)
            return
        data = self._body()
        try:
            if path == "/api/fs/zip":
                try:
                    self._json(fs_zip(data.get("paths"), str(data.get("name") or "")))
                except ValueError as e:
                    self._json({"ok": False, "error": str(e)}, 400)
                except Exception as e:
                    log("zip failed: %r" % e)
                    self._json({"ok": False, "error": "zip failed: %s" % e}, 500)
                return
            if path == "/api/peer/zip":
                try:
                    r = peer_zip(str(data.get("host") or "").strip(), data.get("paths"),
                                 str(data.get("name") or ""))
                    self._json(r, 200 if r.get("ok", True) else 400)
                except ValueError as e:
                    self._json({"ok": False, "error": str(e)}, 400)
                except Exception as e:
                    log("peer zip failed: %r" % e)
                    self._json({"ok": False, "error": "zip failed: %s" % e}, 500)
                return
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
            elif path == "/api/dlna":
                cfg = dlna_set(enabled=data.get("enabled"), name=data.get("name"))
                _lan_cache["ts"] = 0
                self._json({"ok": True, **dlna_status(), "saved": cfg})
            elif path == "/api/cameras/sync":
                if not _lan_client(self.client_address[0]):
                    self._json({"ok": False, "error": "LAN only"}, 403)
                else:
                    try:
                        self._json(cameras_sync_import(data.get("cameras"),
                                                       data.get("updated")))
                    except ValueError as e:
                        self._json({"ok": False, "error": str(e)}, 400)
            elif path == "/api/cameras/save":
                raw = data.get("camera") if isinstance(data.get("camera"), dict) else data
                cam_id = str(raw.get("id") or "").strip()
                cams = cameras_load()
                if cam_id:
                    old = next((c for c in cams if c["id"] == cam_id), None)
                    if old and not str(raw.get("password") or ""):
                        raw = dict(raw, password=old.get("password", ""))
                else:
                    cam_id = "cam" + uuid.uuid4().hex[:8]
                cam = camera_norm(dict(raw, id=cam_id), len(cams))
                if not cam:
                    self._json({"ok": False, "error": "camera address required"}, 400)
                else:
                    cams = [c for c in cams if c["id"] != cam_id] + [cam]
                    cameras_save(cams)
                    cam_hd_stop(cam_id)
                    cam_play_stop(cam_id)
                    self._json({"ok": True, "cameras": [camera_public(c) for c in cams]})
            elif path == "/api/cameras/delete":
                cam_id = str(data.get("id") or "")
                cams = [c for c in cameras_load() if c["id"] != cam_id]
                cameras_save(cams)
                cam_hd_stop(cam_id)
                cam_play_stop(cam_id)
                self._json({"ok": True, "cameras": [camera_public(c) for c in cams]})
            elif path == "/api/cameras/discover":
                try:
                    host = str(data.get("host") or "").strip()
                    port = data.get("port") or 80
                    user = str(data.get("user") or "")
                    password = str(data.get("password") or "")
                    cam_id = str(data.get("id") or "").strip()
                    if cam_id:
                        old = next((c for c in cameras_load() if c["id"] == cam_id), None)
                        if old:
                            host = host or old["host"]
                            user = user or old["user"]
                            password = password or old["password"]
                    found = camera_discover(host, port, user, password)
                    self._json({"ok": True, "channels": found,
                                "hd": bool(ffmpeg_binary())})
                except Exception as e:
                    log("camera discover failed: %r" % e)
                    self._json({"ok": False,
                                "error": "device did not answer: %s" % e}, 502)
            elif path == "/api/autostart":
                self._json(autostart_set(bool(data.get("enabled"))))
            elif path == "/api/printer/test":
                ok, msg, raw = print_test_page(str(data.get("name") or ""))
                self._json({"ok": ok, "message": msg, "raw": raw}, 200 if ok else 500)
            elif path == "/api/scanner/scan":
                try:
                    self._json(scan_page())
                except (ValueError, RuntimeError) as e:
                    self._json({"ok": False, "error": str(e)}, 500)
            elif path == "/api/tool/open":
                try:
                    label = open_tool(str(data.get("tool") or ""))
                    self._json({"ok": True, "message": "%s opened on %s" % (label, host_name())})
                except ValueError as e:
                    self._json({"ok": False, "error": str(e)}, 400)
            elif path == "/api/art/set":
                try:
                    peer = str(data.get("peer") or "").strip()
                    if peer:
                        self._json(set_peer_art(peer, str(data.get("path") or ""),
                                                str(data.get("url") or "")))
                    else:
                        self._json(set_album_art(str(data.get("path") or ""),
                                                 str(data.get("url") or "")))
                except ValueError as e:
                    self._json({"ok": False, "error": str(e)}, 400)
                except Exception as e:
                    self._json({"ok": False, "error": "could not save that cover: %s" % e}, 502)
            elif path == "/api/remote/power":
                try:
                    r = remote_power(str(data.get("host") or ""),
                                     str(data.get("action") or "shutdown"),
                                     bool(data.get("force")))
                    self._json(r, 200 if r.get("ok") else 500)
                except ValueError as e:
                    self._json({"ok": False, "error": str(e)}, 400)
            elif path == "/api/phone/import":
                try:
                    self._json(phone_import(str(data.get("name") or "")))
                except (ValueError, RuntimeError) as e:
                    self._json({"ok": False, "error": str(e)}, 500)
            elif path == "/api/peer/copy":
                try:
                    self._json(peer_copy(str(data.get("from_host") or ""),
                                         str(data.get("to_host") or ""),
                                         data.get("items"),
                                         str(data.get("dest_dir") or ""),
                                         bool(data.get("move"))))
                except ValueError as e:
                    self._json({"ok": False, "error": str(e)}, 400)
                except Exception as e:
                    log("peer copy failed: %r" % e)
                    self._json({"ok": False, "error": str(e)}, 500)
            elif path == "/api/peer/fs":
                try:
                    self._json(peer_fs(str(data.get("host") or ""),
                                       str(data.get("op") or ""),
                                       str(data.get("path") or ""),
                                       str(data.get("name") or "")))
                except ValueError as e:
                    self._json({"ok": False, "error": str(e)}, 400)
                except Exception as e:
                    log("peer fs failed: %r" % e)
                    self._json({"ok": False, "error": str(e)}, 500)
            elif path == "/api/phone/mkdir":
                try:
                    result = phone_mkdir(str(data.get("ip") or ""),
                                         str(data.get("root") or "0"),
                                         str(data.get("path") or ""),
                                         str(data.get("name") or ""))
                except ValueError as e:
                    self._json({"ok": False, "error": str(e)}, 400)
                    return
                except Exception as e:
                    self._json({"ok": False, "error": str(e)}, 502)
                    return
                self._json(result)
            elif path == "/api/phone/announce":
                try:
                    result = phone_announce(self.client_address[0], data)
                except ValueError as e:
                    self._json({"ok": False, "error": str(e)}, 400)
                    return
                self._json({"ok": True, "phones": result})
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
            elif path == "/api/pair/rename":
                if pair_rename(str(data.get("id") or ""), str(data.get("name") or "")):
                    self._json({"ok": True, "devices": pair_info()["devices"]})
                else:
                    self._json({"ok": False, "error": "phone not found or empty name"}, 400)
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
                elif data.get("mac"):
                    mac = str(data.get("mac") or "").strip()
                    if not re.sub(r"[^0-9A-Fa-f]", "", mac) or len(re.sub(r"[^0-9A-Fa-f]", "", mac)) != 12:
                        self._json({"ok": False, "error": "invalid MAC address"}, 400)
                        return
                    targets = [{"name": mac, "mac": mac}]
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
            elif path == "/api/expose":
                on = bool(data.get("on"))
                write_text(CONFIG / "expose.txt", "1" if on else "0")
                log("expose-all drives %s" % ("on" if on else "off"))
                self._json({"ok": True, "exposeAll": on,
                            "sources": read_sources()})
            elif path == "/api/update/auto":
                auto = auto_update_set(bool(data.get("enabled")))
                self._json({"ok": True, "auto": auto, "update": update_check(force=True)})
            elif path == "/api/update/apply":
                r = auto_update_apply()
                self._json(r, 200 if r.get("ok") else 502)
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

    # Self-heal the install on every start: a fresh or updated copy must keep
    # devices.ini (Wake targets) and the config files, otherwise paired PCs
    # disappear from the Devices page and the Wake button is lost.
    try:
        ensure_files()
    except Exception as e:
        log("ensure_files failed: %r" % e)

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

    # Boot scripts: started once with the hub, before it begins serving.
    try:
        launch_autostart()
    except Exception as e:
        log("autostart launch failed: %r" % e)

    try:
        httpd = Server(("0.0.0.0", args.port), Handler)
    except OSError as e:
        log("hub already running? %r" % e)
        return 0
    log("hub listening on %d" % args.port)
    try:
        threading.Thread(target=auto_update_loop, daemon=True, name="auto-update").start()
    except Exception as e:
        log("auto-update thread failed: %r" % e)
    try:
        threading.Thread(target=cam_event_loop, daemon=True, name="cam-events").start()
    except Exception as e:
        log("camera activity thread failed: %r" % e)
    try:
        start_dlna()
    except Exception as e:
        log("dlna start failed: %r" % e)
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
