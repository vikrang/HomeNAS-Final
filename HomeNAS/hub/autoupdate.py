#!/usr/bin/env python3
"""HomeNAS auto-update - keep this install on the live build from GitHub.

Every hub periodically asks GitHub for the newest commit on main of
vikrang/HomeNAS-Final.  When it differs from the commit this install was
last updated to, the hub downloads the tarball, unpacks it into
data/updates/stage-<sha>/ and starts this file as a detached runner:

    python hub/autoupdate.py --apply data/updates/plan.json

The runner waits for the old hub to exit, swaps the staged files over the
install (never touching data/, config/, Shares/, devices.ini, ...), starts
the hub again (scheduled task when it points at this folder, otherwise a
detached python), and checks /api/status.  If the hub does not come back the
previous files are restored and it is started once more.

hub.py imports this module for the state, the GitHub check and the download;
the same file also runs standalone, as described above.  Stdlib only.
"""

import argparse
import datetime
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
IS_WIN = os.name == "nt"

REPO = "vikrang/HomeNAS-Final"
BRANCH = "main"
API_HEAD = "https://api.github.com/repos/%s/commits/%s" % (REPO, BRANCH)
TARBALL_SHA = "https://codeload.github.com/%s/tar.gz/%%s" % REPO
TARBALL_BRANCH = "https://codeload.github.com/%s/tar.gz/refs/heads/%s" % (REPO, BRANCH)
FEED = "https://raw.githubusercontent.com/%s/%s/HomeNAS/version.json" % (REPO, BRANCH)
REPO_URL = "https://github.com/%s" % REPO
TASK_NAME = "HomeNAS Hub"

UPDATES = DATA / "updates"
STATE = DATA / "update_state.json"
PLAN = UPDATES / "plan.json"
LOG = DATA / "logs" / "update.log"

# Never overwritten by an update: user data, user config and local-only files.
APPLY_SKIP_DIRS = {"data", "config", "Shares", "__pycache__", ".git", ".venv",
                   ".idea", ".vscode", "node_modules"}
APPLY_SKIP_FILES = {"devices.ini", "access-info.txt", "phone-account.txt",
                    ".seltest.log", ".env", ".env.local"}
APPLY_SKIP_PATHS = {"scripts/autostart_scripts.txt"}

_state_lock = threading.RLock()
_check_lock = threading.Lock()
_check_cache = {"ts": 0.0, "data": None}


# ---------------------------------------------------------------- helpers

def ulog(message):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + str(message)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    try:
        if sys.stdout is not None:
            print(line)
    except Exception:
        pass


def _ver_tuple(v):
    parts = [int(x) for x in re.findall(r"\d+", str(v))[:4]]
    return tuple(parts + [0] * (4 - len(parts)))


def local_version(root=None):
    try:
        j = json.loads((Path(root or ROOT) / "version.json").read_text(encoding="utf-8"))
        return str(j.get("version") or "")
    except Exception:
        return ""


def _user_agent():
    return "HomeNAS/" + (local_version() or "0")


def _fetch_json(url, timeout=8):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _user_agent()})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


# ---------------------------------------------------------------- state file

def state_load():
    try:
        st = json.loads(STATE.read_text(encoding="utf-8"))
        if not isinstance(st, dict):
            st = {}
    except Exception:
        st = {}
    st.setdefault("enabled", True)
    return st


def state_save(st):
    with _state_lock:
        try:
            STATE.parent.mkdir(parents=True, exist_ok=True)
            tmp = STATE.with_name(STATE.name + ".tmp")
            tmp.write_text(json.dumps(st, indent=1), encoding="utf-8")
            os.replace(tmp, STATE)
        except Exception:
            pass


def _state_update(**fields):
    with _state_lock:
        st = state_load()
        st.update(fields)
        state_save(st)
        return st


def state_view():
    st = state_load()
    sha = str(st.get("sha") or "")
    hsha = str(st.get("headSha") or "")
    return {"enabled": bool(st.get("enabled", True)),
            "sha": sha, "short": sha[:7],
            "version": str(st.get("version") or ""),
            "phase": str(st.get("phase") or ""),
            "message": str(st.get("message") or ""),
            "lastResult": str(st.get("lastResult") or ""),
            "error": str(st.get("error") or ""),
            "checkedAt": st.get("checkedAt") or 0,
            "updatedAt": st.get("updatedAt") or 0,
            "head": {"sha": hsha, "short": hsha[:7],
                     "version": str(st.get("headVersion") or ""),
                     "date": str(st.get("headDate") or ""),
                     "message": str(st.get("headNote") or "")}}


def set_enabled(enabled):
    _state_update(enabled=bool(enabled))


def set_phase(phase, message=""):
    _state_update(phase=str(phase or ""), message=str(message or ""),
                  error="", lastResult="applying" if phase else "")


def fail(error):
    _state_update(phase="", message="", error=str(error or ""), lastResult="error")


# ---------------------------------------------------------------- GitHub check

def fetch_head(timeout=8):
    """Newest commit on main: {"ok", "sha", "version", "date", "message", ...}."""
    ua = _user_agent()
    api_err = ""
    try:
        req = urllib.request.Request(API_HEAD, headers={
            "User-Agent": ua, "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            j = json.loads(r.read().decode("utf-8", "replace"))
        sha = str(j.get("sha") or "")
        if not re.match(r"^[0-9a-f]{40}$", sha):
            raise ValueError("GitHub did not return a commit id")
        commit = j.get("commit") or {}
        lines = [ln.strip() for ln in str(commit.get("message") or "").splitlines() if ln.strip()]
        feed = _fetch_json(FEED, timeout) or {}
        return {"ok": True, "sha": sha, "version": str(feed.get("version") or ""),
                "source": "api",
                "date": str((commit.get("committer") or {}).get("date") or ""),
                "message": lines[0] if lines else "", "error": ""}
    except Exception as e:
        api_err = str(e) or e.__class__.__name__
    # GitHub API can be rate-limited or blocked; version.json still works.
    feed = _fetch_json(FEED, timeout)
    if feed and feed.get("version"):
        return {"ok": True, "sha": "", "version": str(feed["version"]), "source": "feed",
                "date": "", "message": str(feed.get("notes") or ""), "error": api_err}
    return {"ok": False, "sha": "", "version": "", "source": "", "date": "",
            "message": "", "error": api_err or "GitHub did not answer"}


def check(force=False):
    """Cached GitHub check with the "is this install behind?" decision."""
    now = time.time()
    with _check_lock:
        if not force and _check_cache["data"] is not None and now - _check_cache["ts"] < 600:
            cached = dict(_check_cache["data"])
            head = cached.get("head") or {}
            if head.get("ok") and head.get("sha"):
                # The state can change without a new GitHub fetch (an update
                # just finished, or a fresh install adopted its baseline).
                with _state_lock:
                    state_sha = str(state_load().get("sha") or "")
                cached["available"] = bool(state_sha) and state_sha != head["sha"]
            return cached
    head = fetch_head()
    data = {"ok": bool(head.get("ok")), "checked": int(now), "head": head,
            "available": False, "error": head.get("error") or ""}
    if head.get("ok"):
        with _state_lock:
            st = state_load()
            state_sha = str(st.get("sha") or "")
            local_ver = local_version()
            if head.get("sha"):
                if state_sha:
                    avail = state_sha != head["sha"]
                else:
                    # First check on a fresh install: if the local version is
                    # already the newest, remember this commit as the baseline.
                    avail = _ver_tuple(head.get("version") or "") > _ver_tuple(local_ver)
                    if not avail:
                        st["sha"] = head["sha"]
                        st["version"] = local_ver
                    else:
                        st["sha"] = ""
            else:
                avail = _ver_tuple(head.get("version") or "") > _ver_tuple(local_ver)
            st.update({"headSha": head.get("sha") or "",
                       "headVersion": head.get("version") or "",
                       "headDate": head.get("date") or "",
                       "headNote": head.get("message") or "",
                       "checkedAt": int(now)})
            state_save(st)
            data["available"] = bool(avail)
    with _check_lock:
        _check_cache["ts"] = now
        _check_cache["data"] = data
    return data


# ---------------------------------------------------------------- download

def download(url, dest, timeout=180):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    last = None
    for _ in (1, 2):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": _user_agent()})
            with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as out:
                while True:
                    chunk = r.read(262144)
                    if not chunk:
                        break
                    out.write(chunk)
            if tmp.stat().st_size < 1024:
                raise IOError("the download was empty")
            os.replace(tmp, dest)
            return dest.stat().st_size
        except Exception as e:
            last = e
            try:
                tmp.unlink()
            except OSError:
                pass
            time.sleep(1.0)
    raise IOError("download failed: %s" % (last,))


def _safe_rel(parts):
    if not parts:
        return None
    for p in parts:
        if p in ("", ".", "..") or ":" in p or "\\" in p:
            return None
    return Path(*parts)


def extract(tarball, stage_dir):
    """Unpack the HomeNAS/ folder of a GitHub tarball into stage_dir."""
    stage_dir = Path(stage_dir)
    if stage_dir.exists():
        shutil.rmtree(stage_dir, ignore_errors=True)
    stage_dir.mkdir(parents=True, exist_ok=True)
    count = 0
    root = stage_dir.resolve()
    with tarfile.open(str(tarball), "r:gz") as tf:
        for m in tf.getmembers():
            parts = m.name.replace("\\", "/").split("/")
            # <top folder>/HomeNAS/<relative path>
            if len(parts) < 3 or parts[1] != "HomeNAS":
                continue
            rel = _safe_rel(parts[2:])
            if rel is None:
                continue
            target = (stage_dir / rel)
            if root not in target.resolve().parents and target.resolve() != root:
                continue
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if not m.isfile():
                continue  # no links or device nodes
            target.parent.mkdir(parents=True, exist_ok=True)
            src = tf.extractfile(m)
            if src is None:
                continue
            with src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            if not IS_WIN and (m.mode & 0o111):
                try:
                    os.chmod(target, 0o755)
                except OSError:
                    pass
            count += 1
    if count < 5 or not (stage_dir / "hub" / "hub.py").is_file():
        raise RuntimeError("the GitHub tarball did not look like a HomeNAS install")
    return count


def download_and_stage(ref):
    """Download the tarball for a commit (or main) and unpack it for apply."""
    UPDATES.mkdir(parents=True, exist_ok=True)
    ref = str(ref or BRANCH)
    short = ref[:12]
    url = (TARBALL_SHA % ref) if re.match(r"^[0-9a-f]{40}$", ref) else TARBALL_BRANCH
    tarball = UPDATES / ("HomeNAS-%s.tar.gz" % short)
    size = download(url, tarball)
    stage = UPDATES / ("stage-%s" % short)
    count = extract(tarball, stage)
    ver = ""
    try:
        ver = str(json.loads((stage / "version.json").read_text(encoding="utf-8")).get("version") or "")
    except Exception:
        pass
    ulog("staged %s: %.1f MB, %d files, version %s" % (short, size / 1048576.0, count, ver or "?"))
    return {"dir": stage, "version": ver, "tarball": tarball, "files": count, "bytes": size}


def write_plan(plan):
    UPDATES.mkdir(parents=True, exist_ok=True)
    tmp = PLAN.with_name(PLAN.name + ".tmp")
    tmp.write_text(json.dumps(plan, indent=1), encoding="utf-8")
    os.replace(tmp, PLAN)
    return PLAN


def spawn_runner(plan_path=None):
    """Start this file as a detached '--apply' process (the hub then exits)."""
    plan_path = str(plan_path or PLAN)
    logf = None
    try:
        (DATA / "logs").mkdir(parents=True, exist_ok=True)
        logf = open(DATA / "logs" / "update-runner.log", "ab")
    except Exception:
        pass
    argv = [sys.executable, str(Path(__file__).resolve()), "--apply", plan_path]
    kw = {"cwd": str(ROOT), "close_fds": True}
    if IS_WIN:
        exe = Path(sys.executable)
        if exe.name.lower() == "python.exe":
            pw = exe.with_name("pythonw.exe")
            if pw.is_file():
                argv[0] = str(pw)
        kw["creationflags"] = 0x08000000 | 0x00000200  # NO_WINDOW | NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    if logf is not None:
        kw["stdin"] = subprocess.DEVNULL
        kw["stdout"] = logf
        kw["stderr"] = logf
    try:
        proc = subprocess.Popen(argv, **kw)
    finally:
        if logf is not None:
            try:
                logf.close()
            except Exception:
                pass
    return proc.pid


# ---------------------------------------------------------------- apply runner

def _skip_rel(rel):
    parts = rel.split("/")
    if parts[0] in APPLY_SKIP_DIRS:
        return True
    if IS_WIN and parts[0] == "bin":
        return True  # Windows binaries (ffmpeg, filebrowser.exe) are not in the repo
    name = parts[-1]
    if name in APPLY_SKIP_FILES or name.startswith("."):
        return True
    if name.endswith((".log", ".pyc", ".pyo")):
        return True
    if rel in APPLY_SKIP_PATHS:
        return True
    return False


def _copy_file(src, dst):
    last = None
    for _ in range(6):
        try:
            shutil.copyfile(src, dst)
            return
        except PermissionError as e:
            last = e
            time.sleep(0.7)
    raise last or IOError("could not write %s" % dst)


def _copy_tree(stage, root, backup, manifest):
    stage = Path(stage)
    root = Path(root)
    for src in sorted(stage.rglob("*")):
        if src.is_dir():
            continue
        rel = src.relative_to(stage)
        rp = rel.as_posix()
        if _skip_rel(rp):
            continue
        dst = root / rel
        if dst.is_file():
            b = backup / rel
            b.parent.mkdir(parents=True, exist_ok=True)
            if not b.exists():
                shutil.copy2(dst, b)
            manifest["replaced"].append(rp)
        elif dst.exists():
            continue  # a folder (or something else) where the repo has a file: leave it
        else:
            manifest["created"].append(rp)
        dst.parent.mkdir(parents=True, exist_ok=True)
        _copy_file(src, dst)
        try:
            shutil.copystat(src, dst)
        except Exception:
            pass


def _rollback(root, backup, manifest):
    root = Path(root)
    for rp in manifest.get("created") or []:
        try:
            p = root / rp
            if p.is_file():
                p.unlink()
        except OSError:
            pass
    for rp in manifest.get("replaced") or []:
        b = backup / rp
        dst = root / rp
        if b.is_file():
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                _copy_file(b, dst)
            except Exception as e:
                ulog("rollback: could not restore %s: %r" % (rp, e))


def _state_path(data_dir):
    return Path(data_dir) / "update_state.json"


def _read_state(data_dir):
    try:
        st = json.loads(_state_path(data_dir).read_text(encoding="utf-8"))
        return st if isinstance(st, dict) else {}
    except Exception:
        return {}


def _write_state(data_dir, st):
    try:
        p = _state_path(data_dir)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(st, indent=1), encoding="utf-8")
        os.replace(tmp, p)
    except Exception as e:
        ulog("could not write state: %r" % e)


def _set_state(data_dir, **fields):
    st = _read_state(data_dir)
    st.update(fields)
    _write_state(data_dir, st)


def _port_open(port):
    try:
        socket.create_connection(("127.0.0.1", int(port)), 0.5).close()
        return True
    except OSError:
        return False


def _kill_pid(pid):
    if not pid or int(pid) == os.getpid():
        return
    try:
        if IS_WIN:
            subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=15, creationflags=0x08000000)
        else:
            os.kill(int(pid), 15)
    except Exception as e:
        ulog("kill pid %s: %r" % (pid, e))


def _wait_hub_down(port, pid, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline and _port_open(port):
        time.sleep(0.4)
    if _port_open(port):
        ulog("old hub still listens on %d; stopping pid %s" % (port, pid))
        _kill_pid(pid)
        t2 = time.time()
        while time.time() - t2 < 8 and _port_open(port):
            time.sleep(0.3)
    time.sleep(0.7)


def _wait_status(port, timeout):
    url = "http://127.0.0.1:%d/api/status" % int(port)
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "HomeNAS-updater"})
            with urllib.request.urlopen(req, timeout=2) as r:
                j = json.loads(r.read().decode("utf-8", "replace"))
            if j.get("ok"):
                ulog("hub answered on %d: version %s" % (int(port), j.get("version")))
                return True
        except Exception:
            pass
        time.sleep(0.8)
    return False


def _task_matches(root):
    """True when the 'HomeNAS Hub' scheduled task launches this install."""
    try:
        kw = {"creationflags": 0x08000000} if IS_WIN else {}
        p = subprocess.run(["schtasks", "/Query", "/TN", TASK_NAME, "/XML"],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=15, **kw)
        if p.returncode != 0:
            ulog("scheduled task %r not readable (rc %s)" % (TASK_NAME, p.returncode))
            return False
        xml = p.stdout.decode("utf-8", "replace")
        ulog("task xml: %s" % re.sub(r"\s+", " ", xml)[:500])
        low = xml.lower().replace("/", "\\")
        hub_low = str(Path(root) / "hub" / "hub.py").lower()
        root_low = str(Path(root)).lower()
        return hub_low in low or root_low in low
    except Exception as e:
        ulog("task query failed: %r" % e)
        return False


def _start_via_task(root, port):
    if not IS_WIN or not _task_matches(root):
        return False
    try:
        p = subprocess.run(["schtasks", "/Run", "/TN", TASK_NAME],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20,
                           creationflags=0x08000000)
        ulog("schtasks /Run: rc=%s %s" % (p.returncode, p.stdout.decode("utf-8", "replace").strip()[:120]))
    except Exception as e:
        ulog("schtasks /Run failed: %r" % e)
        return False
    if _wait_status(port, 50):
        return True
    ulog("the scheduled task did not bring the hub up on %d" % int(port))
    return False


def _spawn_hub(root, port):
    root = Path(root)
    try:
        exe = sys.executable
        if IS_WIN:
            pw = Path(sys.executable).with_name("pythonw.exe")
            if pw.is_file():
                exe = str(pw)
        data_dir = root / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        out = open(data_dir / "hub.out.log", "ab")
        err = open(data_dir / "hub.err.log", "ab")
        argv = [exe, str(root / "hub" / "hub.py"), "--no-open", "--port", str(int(port))]
        kw = {"cwd": str(root), "stdin": subprocess.DEVNULL, "stdout": out,
              "stderr": err, "close_fds": True}
        if IS_WIN:
            kw["creationflags"] = 0x08000000 | 0x00000200
        else:
            kw["start_new_session"] = True
        proc = subprocess.Popen(argv, **kw)
        out.close()
        err.close()
        ulog("started hub directly: pid %d (%s) on port %d" % (proc.pid, exe, int(port)))
    except Exception as e:
        ulog("could not start the hub: %r" % e)
        return False
    return _wait_status(port, 45)


def _start_via_systemd():
    try:
        unit = Path.home() / ".config" / "systemd" / "user" / "homenas.service"
        if unit.is_file() and shutil.which("systemctl"):
            subprocess.run(["systemctl", "--user", "restart", "homenas"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
            return True
    except Exception as e:
        ulog("systemctl restart failed: %r" % e)
    return False


def _restart_hub(root, port):
    if IS_WIN:
        if _start_via_task(root, port):
            return True
        return _spawn_hub(root, port)
    if _start_via_systemd() and _wait_status(port, 30):
        return True
    return _spawn_hub(root, port)


def _cleanup(data_dir, plan_path, plan):
    upd = Path(data_dir) / "updates"
    try:
        stage = Path(plan.get("stage") or "")
        if str(stage).lower().startswith(str(upd).lower()) and stage.is_dir():
            shutil.rmtree(stage, ignore_errors=True)
        for t in upd.glob("HomeNAS-*.tar.gz"):
            try:
                t.unlink()
            except OSError:
                pass
        backups = sorted([p for p in upd.glob("backup-*") if p.is_dir()],
                         key=lambda p: p.name)
        for old in backups[:-3]:
            shutil.rmtree(old, ignore_errors=True)
        try:
            Path(plan_path).unlink()
        except OSError:
            pass
    except Exception as e:
        ulog("cleanup: %r" % e)


def runner_main(plan_path):
    try:
        plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    except Exception as e:
        ulog("cannot read plan %s: %r" % (plan_path, e))
        return 2
    root = Path(plan.get("root") or ROOT)
    data_dir = root / "data"
    if not (root / "hub" / "hub.py").is_file():
        ulog("plan root is not a HomeNAS install: %s" % root)
        return 2
    port = int(plan.get("port") or 8090)
    stage = Path(plan.get("stage") or "")
    sha = str(plan.get("sha") or "")
    ver = str(plan.get("version") or "")
    pid = int(plan.get("pid") or 0)
    ulog("apply: commit %s, version %s, port %d, root %s" % (sha[:12] or "main", ver or "?", port, root))

    # 1. the old hub must be gone before its files are replaced
    _wait_hub_down(port, pid, 30)

    # 2. copy the staged files over the install, keeping a backup
    backup = Path(data_dir) / "updates" / ("backup-" + time.strftime("%Y%m%d-%H%M%S"))
    manifest = {"sha": sha, "version": ver, "replaced": [], "created": []}
    try:
        _copy_tree(stage, root, backup, manifest)
    except Exception as e:
        ulog("apply: file copy failed: %r" % e)
        _rollback(root, backup, manifest)
        _set_state(data_dir, phase="", message="",
                   lastResult="error", error="could not copy the new files: %s" % e)
        _restart_hub(root, port)
        return 1
    try:
        backup.mkdir(parents=True, exist_ok=True)
        (backup / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    except Exception:
        pass
    ulog("apply: %d file(s) replaced, %d added; backup %s"
         % (len(manifest["replaced"]), len(manifest["created"]), backup))

    # 3. record the new commit, then start the hub again
    _set_state(data_dir, sha=sha, version=ver, phase="restarting",
               message="Starting the new version…", lastResult="applying",
               error="", updatedAt=int(time.time()))
    ok = _restart_hub(root, port)
    if not ok:
        ulog("apply: the new hub did not answer on %d; rolling back" % port)
        _wait_hub_down(port, 0, 4)
        _rollback(root, backup, manifest)
        _set_state(data_dir, sha=str(plan.get("oldSha") or ""),
                   version=str(plan.get("oldVersion") or ""), phase="", message="",
                   lastResult="rolled-back",
                   error="the new version did not start; the previous files were put back",
                   updatedAt=0)
        ok2 = _restart_hub(root, port)
        ulog("apply: rolled back, hub restart %s" % ("ok" if ok2 else "FAILED"))
        return 3
    _set_state(data_dir, sha=sha, version=ver, phase="", message="",
               lastResult="applied", error="", updatedAt=int(time.time()))
    ulog("apply: done - hub is up on version %s (%s)" % (ver or "?", sha[:12] or "main"))
    _cleanup(data_dir, plan_path, plan)
    return 0


def main():
    ap = argparse.ArgumentParser(description="HomeNAS auto-update runner")
    ap.add_argument("--apply", metavar="PLAN", help="apply a staged update plan")
    ap.add_argument("--check", action="store_true", help="print the GitHub check as JSON")
    args = ap.parse_args()
    if args.apply:
        return runner_main(args.apply)
    if args.check:
        print(json.dumps(check(force=True), indent=1))
        print(json.dumps(state_view(), indent=1))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
