#!/usr/bin/env python3
"""HomeNAS "Ports & dashboards" reference panel installer.

Adds a machine-level "Ports & dashboards on this PC" card to the HomeNAS hub
home page (hub/web/index.html) and removes hard-coded catalog IPs from that
page (links are built from location.hostname + MagicDNS `catalog-cloud:8089`).

Idempotent: safe to run on every HomeNAS install / boot. If the panel is
already in index.html it does nothing.

Usage:
  python homenas_ports_ref.py                      # auto: this script sits in <HomeNAS>/scripts/
  python homenas_ports_ref.py --root <HomeNAS dir> [--apps <apps.json>] [--quiet] [--check]
  python homenas_ports_ref.py --index <index.html> [--apps <apps.json>] [--out <html>]
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

PUB_OFFSET = 10000

DESC = {
    "homelan-suite": "Home LAN dashboard suite",
    "HomeNAS-Final": "This NAS hub — files, media, drives, phones",
    "cpr-scanner": "CPR Pulse",
    "ZoneDesk": "ZoneDesk",
    "PulseDeck": "PulseDeck",
    "india-ds-scanner": "NiftyZone Pro",
    "Fusion-setup": "NSE Setup Fusion",
    "copilot-ds": "Demand/Supply scanner (Streamlit)",
    "copilot-pattern": "Pattern scanner (Streamlit)",
    "copilot-udts": "UDTS scanner (Streamlit)",
    "daily-screener": "Daily pattern screener (Streamlit)",
    "nse-dashboard-html": "Investment tracker (static HTML)",
    "demand-supply-html": "Demand/Supply dashboard (static HTML)",
    "DeepTrack1": "DeepTrack investment tracker",
    "qoder-drishti": "Drishti chart studio",
    "qoder-index-options": "Index options scanner",
    "qoder-nifty50-vd": "Nifty50 volume-delta scanner",
    "qoder-pattern-radar": "NSE pattern radar",
    "qoder-nse-scanner": "NSE momentum scanner",
    "qoder-options-scanner": "Options scanner (demo)",
    "qoder-sd-radar": "SD Radar",
    "qoder-nse-hub": "NSE scanner hub",
    "qoder-nse500": "NSE 500 pattern scanner",
}

# Fallback list (used when no project-catalog apps.json is found on this PC).
DEFAULT_ITEMS = [
    {"name": "Project Catalog (launcher)", "port": 8089, "pub": None, "open": "catalog", "note": "Starts and proxies every dashboard below"},
    {"name": "FileBrowser file engine", "port": 8080, "pub": None, "open": None, "note": "Built-in file manager behind Files (this PC only)"},
]
for _a in [
    ("homelan-suite", "HomeLAN Suite", 8095),
    ("HomeNAS-Final", "HomeNAS hub", 8090),
    ("cpr-scanner", "CPR Pulse", 8000),
    ("ZoneDesk", "ZoneDesk", 8777),
    ("PulseDeck", "PulseDeck", 8787),
    ("india-ds-scanner", "NiftyZone Pro", 3001),
    ("Fusion-setup", "NSE Setup Fusion", 8091),
    ("copilot-ds", "DemandSupplyScanner (Streamlit)", 8501),
    ("copilot-pattern", "PatternScanner (Streamlit)", 8502),
    ("copilot-udts", "UDTS Scanner (Streamlit)", 8503),
    ("daily-screener", "Daily Pattern Screener (Streamlit)", 8504),
    ("nse-dashboard-html", "Investment Tracker (HTML)", None),
    ("demand-supply-html", "Demand/Supply dashboard (HTML)", None),
    ("DeepTrack1", "DeepTrack", 5000),
    ("qoder-drishti", "Drishti", 8788),
    ("qoder-index-options", "Index Options Scanner", 8078),
    ("qoder-nifty50-vd", "Nifty50 Volume-Delta Scanner", 8077),
    ("qoder-pattern-radar", "NSE Pattern Radar", 8001),
    ("qoder-nse-scanner", "NSE Momentum Scanner", 8766),
    ("qoder-options-scanner", "OptionsScanner (demo)", 8765),
    ("qoder-sd-radar", "SD Radar", 8789),
    ("qoder-nse-hub", "NSE scanner hub", 8081),
    ("qoder-nse500", "NSE 500 Pattern Scanner", 8002),
]:
    _id, _name, _port = _a
    DEFAULT_ITEMS.append({
        "name": _name,
        "port": _port,
        "pub": None if _port is None else PUB_OFFSET + _port,
        "open": "go/" + _id,
        "note": DESC.get(_id, ""),
        "static": _port is None,
    })

CARD_HTML = """      <article class="card" id="portsCard" style="margin-top:16px">
        <div class="card-head"><h2>Ports &amp; dashboards on this PC</h2><span class="fine" id="portsCount">—</span></div>
        <p class="fine">Every web dashboard on this machine. <b>Internal ports</b> listen on this PC only — use <b>Open</b>: it goes through the Project Catalog launcher (port 8089), which starts the dashboard if needed and serves it on its public port (10000 + internal port).</p>
        <div style="overflow-x:auto;margin-top:8px">
          <table style="width:100%;border-collapse:collapse;font-size:13px">
            <thead>
              <tr style="text-align:left;color:var(--muted)">
                <th style="padding:6px 10px 6px 0">Dashboard</th>
                <th style="padding:6px 10px">Internal port</th>
                <th style="padding:6px 10px">Public port</th>
                <th style="padding:6px 10px">Status</th>
                <th style="padding:6px 0"></th>
              </tr>
            </thead>
            <tbody id="portsBody"></tbody>
          </table>
        </div>
        <p class="fine" id="portsHint" style="margin-top:8px"></p>
        <p class="fine" style="margin-top:4px">Full catalog: <a id="catalogLan2" href="#" target="_blank" rel="noopener" style="color:var(--accent);font-weight:600;word-break:break-all">—</a> &middot; anywhere over Tailscale: <a href="http://catalog-cloud:8089/" target="_blank" rel="noopener" style="color:var(--accent);font-weight:600;word-break:break-all">http://catalog-cloud:8089/</a></p>
      </article>"""

SCRIPT_TEMPLATE = """<script>
(function () {
  var h = location.hostname || "localhost";
  var catBase = location.protocol + "//" + h + ":8089";
  var catUrl = catBase + "/";
  ["catalogBtn", "catalogHero"].forEach(function (id) {
    var el = document.getElementById(id);
    if (el) el.href = catUrl;
  });
  ["catalogLan", "catalogLan2"].forEach(function (id) {
    var el = document.getElementById(id);
    if (el) { el.href = catUrl; el.textContent = catUrl; }
  });
  var ext = document.getElementById("catalogExt");
  if (ext) { ext.href = "http://catalog-cloud:8089/"; ext.textContent = "http://catalog-cloud:8089/"; }

  // ---- Ports & dashboards on this PC ----
  var ITEMS = __ITEMS__;
  var body = document.getElementById("portsBody");
  var countEl = document.getElementById("portsCount");
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) {
      return {"&": "&amp;", "<": "&lt;", ">": "&gt;", "\\"": "&quot;"}[c];
    });
  }
  if (body) {
    var nApps = 0;
    ITEMS.forEach(function (it) {
      var tr = document.createElement("tr");
      tr.style.borderTop = "1px solid var(--line)";
      var open = "";
      if (it.open === "catalog") { open = catUrl; }
      else if (it.open) { open = catBase + "/" + it.open; }
      if (it.open) nApps++;
      tr.innerHTML =
        '<td style="padding:7px 10px 7px 0"><b>' + esc(it.name) + '</b>' +
        (it.note ? '<div class="fine">' + esc(it.note) + '</div>' : "") + "</td>" +
        '<td style="padding:7px 10px">' + (it.port ? it.port : "—") + (it.static ? ' <span class="fine">static</span>' : "") + "</td>" +
        '<td style="padding:7px 10px">' + (it.pub ? it.pub : "—") + "</td>" +
        '<td style="padding:7px 10px"><span class="badge"' + (it.open ? ' data-st="' + esc(it.open.replace("go/", "")) + '"' : "") + ">—</span></td>" +
        '<td style="padding:7px 0;text-align:right">' + (open
          ? '<a class="btn small" href="' + esc(open) + '" target="_blank" rel="noopener">Open</a>'
          : '<span class="fine">internal only</span>') + "</td>";
      body.appendChild(tr);
    });
    var nInternal = 0;
    ITEMS.forEach(function (it) { if (!it.open) nInternal++; });
    if (countEl) countEl.textContent = nApps + " dashboards + " + nInternal + " internal";
  }

  // Live status (best effort — works only if the launcher allows cross-origin reads)
  var hint = document.getElementById("portsHint");
  function paint(st) {
    var got = 0;
    Object.keys(st || {}).forEach(function (id) {
      var el = body ? body.querySelector('[data-st="' + id + '"]') : null;
      if (!el) return;
      var s = (st[id] && st[id].state) || "?";
      got++;
      if (s === "running") { el.textContent = "Running"; el.classList.add("good"); }
      else if (s === "static") { el.textContent = "Static page"; el.classList.add("good"); }
      else { el.textContent = "Idle — Open starts it"; }
    });
    return got;
  }
  function poll() {
    fetch(catBase + "/api/status", {cache: "no-store"})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (st) {
        if (st && paint(st) && hint) hint.textContent = "Live status from the catalog launcher.";
      })
      .catch(function () {
        if (hint && !hint.textContent) hint.textContent = "Live status is not readable from this page (launcher cross-origin policy) — click Open to start or reach a dashboard.";
        if (body) Array.prototype.forEach.call(body.querySelectorAll("[data-st]"), function (el) { if (el.textContent === "—") el.textContent = "click Open"; });
      });
  }
  poll();
  setInterval(poll, 15000);
})();
</script>"""


def build_items(apps_path=None, root=None):
    """Build the panel item list from a project-catalog apps.json when found."""
    cands = []
    if apps_path:
        cands.append(Path(apps_path))
    if root:
        root = Path(root)
        cands += [root / "apps.json", root.parent / "project-catalog" / "home" / "apps.json"]
    env = os.environ.get("HOMENAS_PORTS_APPS")
    if env:
        cands.append(Path(env))
    home = Path.home()
    cands += [
        home / "project-catalog" / "home" / "apps.json",
        Path("E:/Projects/project-catalog/home/apps.json"),
        Path("/root/project-catalog/home/apps.json"),
        Path("/opt/project-catalog/home/apps.json"),
    ]
    for c in cands:
        try:
            if c and c.is_file():
                d = json.loads(c.read_text(encoding="utf-8"))
                apps = d.get("apps") if isinstance(d, dict) else d
                if isinstance(apps, dict):
                    apps = [dict(v, id=k) for k, v in apps.items()]
                if not isinstance(apps, list) or not apps:
                    continue
                items = [
                    {"name": "Project Catalog (launcher)", "port": 8089, "pub": None, "open": "catalog", "note": "Starts and proxies every dashboard below"},
                    {"name": "FileBrowser file engine", "port": 8080, "pub": None, "open": None, "note": "Built-in file manager behind Files (this PC only)"},
                ]
                for a in apps:
                    port = a.get("port")
                    is_static = a.get("kind") == "static" or port is None
                    items.append({
                        "name": a.get("name") or a.get("id"),
                        "port": None if is_static else port,
                        "pub": None if is_static else PUB_OFFSET + port,
                        "open": "go/" + str(a.get("id")),
                        "note": a.get("desc") or a.get("description") or DESC.get(a.get("id"), ""),
                        "static": bool(is_static),
                    })
                return items, str(c)
        except Exception:
            continue
    return DEFAULT_ITEMS, None


def patch_html(t, items):
    """Return patched html text; raise ValueError if layout not recognised."""
    if 'id="portsBody"' in t:
        return t  # already installed

    nl = "\r\n" if "\r\n" in t else "\n"

    # --- clean hard-coded catalog IPs (if an older catalog patch is present) ---
    t = re.sub(r'(<a[^>]*\bid="catalogBtn"[^>]*?\bhref=")[^"]*(")', r'\1#\2', t)
    t = re.sub(r'(<a[^>]*\bid="catalogBtn"[^>]*?\btitle=")[^"]*(")', r'\1Project Catalog — all dashboards\2', t)
    t = re.sub(r'(<a[^>]*\bid="catalogHero"[^>]*?\bhref=")[^"]*(")', r'\1#\2', t)
    t = re.sub(r'(<a[^>]*\bid="catalogLan"[^>]*?\bhref=")[^"]*("[^>]*>)[^<]*(</a>)', r'\1#\2—\3', t)
    t = re.sub(r'(<a[^>]*\bid="catalogExt"[^>]*?\bhref=")[^"]*("[^>]*>)[^<]*(</a>)',
               r'\1http://catalog-cloud:8089/\2http://catalog-cloud:8089/\3', t)
    t = t.replace("LAN: <a id=\"catalogLan\"", "This network: <a id=\"catalogLan\"")
    t = t.replace("External (via Tailscale): <a id=\"catalogExt\"", "Via Tailscale (anywhere): <a id=\"catalogExt\"")

    # --- insert the card on the home view ---
    card = CARD_HTML.replace("\n", nl)
    qa = t.find('<div class="card-head"><h2>Quick access</h2>')
    pos = -1
    if qa != -1:
        grid = t.rfind('<div class="grid g2"', 0, qa)
        if grid != -1:
            pos = t.rfind("\n", 0, grid) + 1
    if pos == -1:
        home = t.find('id="view-home"')
        if home != -1:
            end = t.find("</section>", home)
            if end != -1:
                pos = t.rfind("\n", 0, end) + 1
    if pos == -1:
        raise ValueError("home view anchor not found in index.html")
    t = t[:pos] + card + nl + nl + t[pos:]

    # --- script: replace old catalog-link script or append before </body> ---
    items_js = json.dumps(items, ensure_ascii=False).replace("</", "<\\/")
    script = SCRIPT_TEMPLATE.replace("__ITEMS__", items_js).replace("\n", nl)

    body_end = t.rfind("</body>")
    if body_end == -1:
        raise ValueError("</body> not found in index.html")
    region = t[max(0, body_end - 2500):body_end]
    m = None
    for mm in re.finditer(r"<script>\s*\(function \(\) \{.*?\}\)\(\);\s*</script>\s*$", region, re.S):
        if "catalogBtn" in mm.group(0):
            m = mm
    if m is not None:
        start = max(0, body_end - 2500) + m.start()
        t = t[:start] + script + nl + t[body_end:]
    else:
        line_start = t.rfind("\n", 0, body_end) + 1
        t = t[:line_start] + script + nl + t[line_start:]
    return t


def patch_install(root, apps_path=None, quiet=False, check=False):
    root = Path(root)
    idx = root / "hub" / "web" / "index.html"
    if not idx.is_file():
        print("no hub/web/index.html under %s" % root)
        return 2
    raw = idx.read_bytes()
    t = raw.decode("utf-8")
    if 'id="portsBody"' in t:
        if not quiet:
            print("already installed:", idx)
        return 0
    if check:
        print("NOT installed:", idx)
        return 1
    items, src = build_items(apps_path, root)
    try:
        new_t = patch_html(t, items)
    except ValueError as e:
        print("FAILED %s: %s" % (idx, e))
        return 3
    tmp = idx.with_name("index.html.tmp-ports")
    tmp.write_bytes(new_t.encode("utf-8"))
    os.replace(tmp, idx)
    if not quiet:
        print("patched:", idx, "(%d dashboards from %s)" % (len(items) - 2, src or "built-in list"))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Install the HomeNAS Ports & dashboards panel into hub/web/index.html")
    ap.add_argument("--root", help="HomeNAS folder (contains hub/web/index.html)")
    ap.add_argument("--index", help="patch this index.html directly")
    ap.add_argument("--out", help="with --index: write result here instead of in-place")
    ap.add_argument("--apps", help="project-catalog apps.json")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--check", action="store_true", help="only report whether the panel is installed")
    a = ap.parse_args(argv)

    if a.index:
        p = Path(a.index)
        t = p.read_bytes().decode("utf-8")
        if 'id="portsBody"' in t:
            if not a.quiet:
                print("already installed:", p)
            return 0
        if a.check:
            print("NOT installed:", p)
            return 1
        items, src = build_items(a.apps, None)
        new_t = patch_html(t, items)
        (Path(a.out) if a.out else p).write_bytes(new_t.encode("utf-8"))
        if not a.quiet:
            print("patched:", a.out or p, "(%d dashboards from %s)" % (len(items) - 2, src or "built-in list"))
        return 0

    root = a.root
    if not root:
        # this script normally lives in <HomeNAS>/scripts/
        here = Path(__file__).resolve()
        if here.parent.name == "scripts" and (here.parent.parent / "hub" / "web" / "index.html").is_file():
            root = str(here.parent.parent)
        else:
            root = os.getcwd()
    return patch_install(root, a.apps, a.quiet, a.check)


if __name__ == "__main__":
    sys.exit(main())
