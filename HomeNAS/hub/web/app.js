/* ============================================================ HomeNAS v2.3 */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
const enc = encodeURIComponent;

const state = {
  status: null,
  view: "home",
  path: localStorage.getItem("hn.path") || "",
  root: "",
  rootName: "",
  entries: [],
  sort: localStorage.getItem("hn.sort") || "name",
  dir: 1,
  layout: localStorage.getItem("hn.layout") || "list",
  search: "",
  remote: null,
  media: { items: [], kind: "all", root: "", name: "", peer: null, busy: false, token: 0, pending: null, limit: 400, sel: new Set(), addScan: false },
  mediaLimit: 400,
  player: { items: [], idx: -1, timer: null, query: "" },
  lan: null,
  lanBusy: false,
  tailscale: null,
  printers: null,
  printersBusy: false,
  sysinfo: null,
  sysinfoBusy: false,
  autostart: null,
  cameras: null,
  camTimers: [],
  camStage: null,
  cloudProviders: null,
  cloudLoading: false,
  pair: null,
  selected: new Set(),
  parent: "",
  hist: { stack: [], idx: -1, jump: false },
  dest: null,
  peer: { from: "", to: "", fromPath: "", toPath: "", items: [], sel: new Map(), busy: false,
          dlg: { side: "", host: "", path: "", atRoots: true, parent: null, entries: [] } },
  rail: { sel: "local", host: "", name: "", roots: null, busy: false, error: "" },
  twin: { ready: false, active: "l", busy: false, l: null, r: null },
  artV: Date.now(),
};

const ICON = {
  dir: "folder", img: "image", vid: "video", aud: "audio", pdf: "pdf",
  arc: "archive", txt: "text", code: "code", file: "file",
};
const KIND = {
  img: new Set(["jpg", "jpeg", "png", "gif", "webp", "bmp", "heic", "avif", "svg", "tif", "tiff", "jfif"]),
  vid: new Set(["mp4", "webm", "mkv", "mov", "avi", "m4v", "mpg", "mpeg", "wmv", "flv", "3gp", "m2ts", "mts", "ts", "vob"]),
  aud: new Set(["mp3", "m4a", "aac", "wav", "flac", "ogg", "opus", "wma", "aiff", "ape", "m4b", "amr", "mid", "midi", "aif"]),
  pdf: new Set(["pdf"]),
  arc: new Set(["zip", "rar", "7z", "tar", "gz", "bz2", "xz", "iso"]),
  txt: new Set(["txt", "md", "log", "ini", "cfg", "conf", "csv", "rtf"]),
  code: new Set(["json", "js", "mjs", "ts", "css", "html", "htm", "py", "bat", "sh", "ps1", "yml", "yaml", "xml", "c", "cpp", "java", "go"]),
};
const TEXT_EXT = new Set([...KIND.txt, ...KIND.code]);

function svg(name, cls = "i") {
  return `<svg class="${cls}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
}
function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, c =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function fmtBytes(n) {
  if (!n || n < 0) return "—";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0, v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return (v >= 10 || i === 0 ? Math.round(v) : v.toFixed(1)) + " " + u[i];
}
function fmtDate(ts) {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  return d.toLocaleDateString(undefined, { day: "2-digit", month: "short" }) + " " +
         d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}
function norm(p) {
  return String(p || "").replace(/[\\/]+$/, "").toLowerCase();
}
function kindOf(entry) {
  if (entry.dir) return "dir";
  const ext = (entry.ext || entry.name.split(".").pop() || "").toLowerCase();
  for (const k of ["img", "vid", "aud", "pdf", "arc", "txt", "code"]) {
    if (KIND[k].has(ext)) return k;
  }
  return "file";
}
const PHONE_RE = /^phone:\/\/([^/]+)\/(\d+)(?:\/(.+))?$/;
function phonePart(path) {
  const m = PHONE_RE.exec(path || "");
  if (!m) return null;
  return { ip: m[1], root: m[2], rel: m[3] || "" };
}
function fileUrl(path, inline = true) {
  const p = phonePart(path);
  if (p) return "/api/phone/file?ip=" + enc(p.ip) + "&root=" + enc(p.root) + "&path=" + enc(p.rel);
  return "/api/fs/file?path=" + enc(path) + (inline ? "&inline=1" : "");
}

async function api(path, body) {
  const opt = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  const r = await fetch(path, opt);
  let data = {};
  try { data = await r.json(); } catch (e) { /* non-JSON */ }
  if (!r.ok || data.ok === false) throw new Error(data.error || ("HTTP " + r.status));
  return data;
}

/* ---------------------------------------------------------------- toast */
let toastTimer = null;
function toast(message, isError = false) {
  const el = $("#toast");
  el.textContent = message;
  el.className = "toast show" + (isError ? " err" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = "toast" + (isError ? " err" : ""); }, 3400);
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (e) {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
  }
  toast("Copied: " + text);
}

/* ---------------------------------------------------------------- theme */
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  localStorage.setItem("hn.theme", theme);
  $("#themeBtn").innerHTML = svg(theme === "light" ? "moon" : "sun");
}
function initTheme() {
  const q = new URLSearchParams(location.search).get("theme");
  const saved = q || localStorage.getItem("hn.theme") ||
    (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
  applyTheme(saved);
}

/* ---------------------------------------------------------------- dialogs */
function askText({ title, hint = "", value = "", ok = "Save" }) {
  return new Promise(resolve => {
    $("#promptTitle").textContent = title;
    $("#promptHint").textContent = hint;
    $("#promptInput").value = value;
    $("#promptOk").textContent = ok;
    const form = $("#promptForm");
    const finish = value => {
      form.removeEventListener("submit", onSubmit);
      dialog.removeEventListener("close", onClose);
      resolve(value);
    };
    const onSubmit = e => {
      e.preventDefault();
      if (e.submitter && e.submitter.value === "cancel") { dialog.close(); finish(null); return; }
      const v = $("#promptInput").value.trim();
      if (!v) return;
      dialog.close();
      finish(v);
    };
    const onClose = () => finish(null);
    const dialog = $("#promptDialog");
    form.addEventListener("submit", onSubmit);
    dialog.addEventListener("close", onClose);
    dialog.showModal();
    setTimeout(() => { $("#promptInput").focus(); $("#promptInput").select(); }, 40);
  });
}

function askConfirm({ title, text, ok = "Delete", danger = true }) {
  return new Promise(resolve => {
    $("#confirmTitle").textContent = title;
    $("#confirmText").textContent = text;
    const btn = $("#confirmOk");
    btn.textContent = ok;
    btn.className = "btn small " + (danger ? "btn-danger" : "btn-primary");
    const form = btn.form;
    const dialog = $("#confirmDialog");
    const finish = value => {
      form.removeEventListener("submit", onSubmit);
      dialog.removeEventListener("close", onClose);
      resolve(value);
    };
    const onSubmit = e => {
      e.preventDefault();
      const yes = !(e.submitter && e.submitter.value === "cancel");
      dialog.close();
      finish(yes);
    };
    const onClose = () => finish(false);
    form.addEventListener("submit", onSubmit);
    dialog.addEventListener("close", onClose);
    dialog.showModal();
  });
}

/* ---------------------------------------------------------------- status */
async function loadStatus(silent = true) {
  try {
    const st = await api("/api/status");
    state.status = st;
    renderStatus(st);
    return st;
  } catch (e) {
    if (!silent) toast("Cannot reach the hub: " + e.message, true);
    return null;
  }
}

function primaryIp(st) {
  const ips = (st.ips || []).slice().sort((a, b) => {
    const rank = ip => ip.startsWith("192.168.") ? 0 : ip.startsWith("10.") ? 1 : ip.startsWith("172.") ? 2 : 3;
    return rank(a) - rank(b);
  });
  return ips[0] || location.hostname;
}

function otherDevices(st) {
  return (st.devices || []).filter(d => d.name.toLowerCase() !== String(st.host).toLowerCase());
}

function lanComputers(st) {
  const hosts = (state.lan && state.lan.hosts) || [];
  const known = st.devices || [];
  const macKey = m => String(m || "").replace(/[^0-9A-Fa-f]/g, "").toUpperCase();
  const knownMacs = new Set(known.filter(d => d.mac).map(d => macKey(d.mac)));
  const knownIps = new Set(known.filter(d => d.ip).map(d => d.ip));
  const knownNames = new Set(known.map(d => String(d.name).toLowerCase()));
  return hosts.filter(h => {
    if (!h.ip || h.this || h.away || h.paired) return false;
    if (!["pc", "file", "nas"].includes(h.kind)) return false;
    if (h.mac && knownMacs.has(macKey(h.mac))) return false;
    if (knownIps.has(h.ip)) return false;
    if (h.hostname && knownNames.has(String(h.hostname).toLowerCase())) return false;
    return true;
  });
}

function renderStatus(st) {
  $("#cpuChip").textContent = st.cpu + "%";
  $("#ramChip").textContent = st.memPct + "%";
  const ip = primaryIp(st);
  const phoneUrl = `http://${ip}:${st.hubPort}/`;
  $("#phoneUrl").textContent = phoneUrl;
  $("#phoneUrl2").textContent = phoneUrl;

  const exposeChk = $("#exposeAll");
  if (exposeChk) exposeChk.checked = !!st.exposeAll;
  renderMachines(st);
  renderRailDrives(st);
  renderPhoneRail(st);
  renderHome(st, phoneUrl);
  renderDrivesView(st);
  renderDevices(st);
  updateWakeLabel(st);
  fillMediaRoots(st);
  fillFileRoots(st);
  renderDlna(st);
  if (state.twin.ready) twinFillHosts();
}

function fillFileRoots(st) {
  const sel = $("#fileRootSel");
  if (!sel) return;
  const roots = (st.sources || []).filter(s => s.exists);
  const phones = (st.phones || []).filter(p => p.online && p.roots && p.roots.length);
  const sig = roots.map(s => s.path + "|" + s.name).join("~") + "#" +
    phones.map(p => p.ip + "|" + p.name + "|" + p.roots.join(",")).join("~");
  if (sel.dataset.sig !== sig) {
    sel.innerHTML =
      roots.map(s => `<option value="${esc(s.path)}">${esc(srcLabel(s))}</option>`).join("") +
      phones.flatMap(p => p.roots.map((r, i) =>
        `<option value="phone://${esc(p.ip)}/${i}">Phone: ${esc(p.name)} · ${esc(r)}</option>`)).join("");
    sel.dataset.sig = sig;
  }
  if (state.root && (roots.some(s => norm(s.path) === norm(state.root)) || phonePart(state.root)))
    sel.value = state.root;
  sel.hidden = !(roots.length || phones.length);
}

function fillMediaRoots(st) {
  const sel = $("#mediaRootSel");
  if (!sel) return;
  const remote = state.rail && state.rail.sel !== "local";
  const raw = remote ? (state.rail.roots || []) : ((st && st.sources) || []);
  const isDrive = s => /^[A-Za-z]:\\?$/.test(s.path) || /^\/(media|mnt|run\/media)\//.test(s.path);
  const isSystem = s => /^c:\\?$/i.test(s.path);
  const roots = raw.filter(s => s.exists)
    .sort((a, b) => (isSystem(b) - isSystem(a)) || (isDrive(b) - isDrive(a)) || ((b.total || 0) - (a.total || 0)));
  const sig = (remote ? "peer:" + state.rail.host + "|" : "local|") +
    roots.map(s => s.path + "|" + s.name).join("~");
  if (sel.dataset.sig !== sig) {
    const prev = sel.dataset.user ? sel.value : "";
    const opts = remote
      ? [["", "All drives"], ...roots.map(s => [s.path, srcLabel(s)])]
      : roots.map(s => [s.path, srcLabel(s)]);
    sel.innerHTML = opts.map(([v, label]) => `<option value="${esc(v)}">${esc(label)}</option>`).join("");
    sel.dataset.sig = sig;
    const has = v => opts.some(o => o[0] === v);
    let want = remote
      ? ((state.media.peer && state.media.root) || "")
      : (state.media.root || state.root || "");
    if (!has(want)) want = opts[0]?.[0] || "";
    if (sel.dataset.user && has(prev)) want = prev;
    sel.value = want;
  }
}

function updateWakeLabel(st) {
  const dev = otherDevices(st)[0] || (st.devices || [])[0];
  const label = dev ? "Wake " + dev.name : "Wake";
  $("#heroWakeLabel").textContent = label;
  $("#heroWakeBtn").disabled = !dev;
}

function agoText(ts) {
  const s = Math.max(0, Math.floor(Date.now() / 1000) - Number(ts || 0));
  if (!ts || s < 90) return "just now";
  if (s < 3600) return Math.floor(s / 60) + " min ago";
  if (s < 86400) return Math.floor(s / 3600) + " h ago";
  return Math.floor(s / 86400) + " d ago";
}

function renderMachines(st) {
  const rail = state.rail;
  const rows = [];
  rows.push(`<button class="machine${rail.sel === "local" ? " is-sel" : ""}" data-machine="local" title="Show this PC's shared drives">
    <span class="dot on"></span>
    <span class="m-text"><b>${esc(st.host)} (This PC)</b><i>${esc(st.platform === "linux" ? "Linux" : "Windows")} · ${esc(primaryIp(st))}</i></span>
  </button>`);
  const macKey = m => String(m || "").replace(/[^0-9A-Fa-f]/g, "").toUpperCase();
  const known = otherDevices(st);
  const seenName = new Set(), seenIp = new Set(), seenMac = new Set();
  const note = (name, ip, mac) => {
    if (name) seenName.add(String(name).toLowerCase());
    if (ip) seenIp.add(String(ip));
    if (mac) seenMac.add(macKey(mac));
  };
  known.forEach(d => note(d.name, d.ip, d.mac));
  // Machines found on the LAN itself (any PC/NAS that answers the hub port),
  // even when they are not listed in devices.ini.
  const lanHosts = (state.lan && state.lan.hosts) || [];
  const lanMachines = lanHosts.filter(h => {
    if (!h.ip || h.this || h.away || h.paired) return false;
    if (!["pc", "nas", "file"].includes(h.kind) || !(h.ports || []).includes(8090)) return false;
    return !seenName.has(String(h.hostname || h.name || "").toLowerCase()) &&
           !seenIp.has(h.ip) && !(h.mac && seenMac.has(macKey(h.mac)));
  });
  lanMachines.forEach(h => note(h.hostname || h.name || h.ip, h.ip, ""));
  // Machines seen earlier that are not on the network right now.
  const offline = ((state.lan && state.lan.offline) || []).filter(o =>
    !seenName.has(String(o.name || o.hostname || "").toLowerCase()) &&
    !(o.ip && seenIp.has(o.ip)));
  known.forEach(d => {
    const ip = d.ip || "";
    const sub = (d.online ? "Online" : "Offline") + (ip ? " · " + ip : "");
    rows.push(`<button class="machine${rail.sel === d.name ? " is-sel" : ""}${d.online ? "" : " is-offline"}" data-machine="${esc(d.name)}"${d.online ? "" : " data-offline=\"1\""} title="${d.online ? `Show ${esc(d.name)}'s shared drives` : `${esc(d.name)} is offline — wake it first`}">
      <span class="dot ${d.online ? "on" : "off"}"></span>
      <span class="m-text"><b>${esc(d.name)}</b><i>${esc(sub)}</i></span>
    </button>`);
  });
  lanMachines.forEach(h => {
    const label = h.hostname || h.name || h.ip;
    rows.push(`<button class="machine${rail.sel === label ? " is-sel" : ""}" data-machine="${esc(label)}" title="Show ${esc(label)}'s shared drives">
      <span class="dot on"></span>
      <span class="m-text"><b>${esc(label)}</b><i>Online · ${esc(h.ip)}${h.vendor ? " · " + esc(h.vendor) : ""}</i></span>
    </button>`);
  });
  // CCTV cameras / DVRs found on the LAN — click opens the Cameras tab.
  lanHosts.filter(h => h.kind === "camera" && h.ip && !h.this).forEach(h => {
    const brand = (h.camera && h.camera.brand) || h.vendor || "IP camera";
    rows.push(`<button class="machine machine-cam" data-cam-add-host="${esc(h.ip)}" title="CCTV camera on the LAN — open the Cameras tab">
      <span class="dot on"></span>
      <span class="m-text"><b>${esc(brand)}</b><i>Camera · ${esc(h.ip)}</i></span>
    </button>`);
  });
  offline.forEach(o => {
    const label = o.name || o.ip || "Machine";
    const when = o.lastSeen ? "Offline · last seen " + agoText(o.lastSeen) : "Offline";
    const full = o.lastSeen ? new Date(o.lastSeen * 1000).toLocaleString() : "earlier";
    rows.push(`<button class="machine is-offline" data-machine="${esc(label)}" data-offline="1" title="${esc(label)} is offline — last seen ${esc(full)}">
      <span class="dot off"></span>
      <span class="m-text"><b>${esc(label)}</b><i>${esc(when)}</i></span>
    </button>`);
  });
  ((state.pair && state.pair.devices) || []).forEach(p => {
    const fresh = p.last && (Date.now() / 1000 - Number(p.last)) < 300;
    rows.push(`<button class="machine machine-phone" data-phone-pair="${esc(p.id)}" title="Paired phone — tap to see how to browse files">
      <span class="dot ${fresh ? "on" : ""}"></span>
      <span class="m-text"><b>${esc(p.name)}</b><i>Paired phone · ${esc(p.ip || "same network")}</i></span>
    </button>`);
  });
  $("#machineList").innerHTML = rows.join("");
}

function railMachineIp(name) {
  const st = state.status || {};
  const d = (st.devices || []).find(x => x.name === name);
  if (d && d.ip) return d.ip;
  const lan = (state.lan && state.lan.hosts) || [];
  const h = lan.find(x => (d && sameMac(x.mac, d.mac)) || x.hostname === name || x.name === name || x.ip === name);
  return (h && h.ip) || name;
}

function selectMachine(name) {
  const st = state.status || {};
  const mediaSel = $("#mediaRootSel");
  if (mediaSel) delete mediaSel.dataset.user;
  if (!name || name === "local") {
    state.rail = { sel: "local", host: "", name: st.host || "This PC", roots: null, busy: false, error: "" };
    state.remote = null;
    renderMachines(st);
    renderRailDrives(st);
    renderDevices(st);
    if (state.view === "drives") renderDrivesView(st);
    if (state.view === "files" && state.status) {
      const first = (st.sources || []).find(s => s.exists);
      if (first) openPath(first.path, first.name);
    }
    if (state.view === "media") { state.media.peer = null; fillMediaRoots(st); scanMedia(); }
    return;
  }
  state.rail = { sel: name, host: railMachineIp(name), name, roots: null, busy: true, error: "" };
  renderMachines(st);
  renderRailRoots();
  renderDevices(st);
  if (state.view === "drives") renderDrivesView(st);
  if (state.view === "media") { fillMediaRoots(st); scanPeerMedia(state.rail.host, "", "all drives"); }
  loadRailRoots();
}

async function loadRailRoots() {
  const r = state.rail;
  if (r.sel === "local") return;
  r.busy = true;
  r.error = "";
  renderRailRoots();
  try {
    const data = await api(`/api/peer/roots?host=${enc(r.host)}`);
    if (state.rail !== r) return;
    r.roots = (data.sources || []).filter(s => s.exists);
  } catch (e) {
    if (state.rail !== r) return;
    r.error = e.message || "That PC is not reachable";
  } finally {
    if (state.rail === r) {
      r.busy = false;
      renderRailRoots();
      if (state.status) fillMediaRoots(state.status);
      if (state.view === "drives" && state.status) renderDrivesView(state.status);
      if (state.view === "files" && !state.remote && r.roots && r.roots.length) {
        openPeerPath(r.host, r.roots[0].path, r.roots[0].name);
      }
    }
  }
}

function renderRailRoots() {
  const r = state.rail;
  const box = $("#driveList");
  if (!box) return;
  const title = $("#railDrivesTitle");
  if (title) title.textContent = "Drives · " + (r.name || r.host);
  if (r.busy) {
    box.innerHTML = `<p class="fine" style="padding:6px 8px">Reading shared folders from ${esc(r.name || r.host)}…</p>`;
    return;
  }
  if (r.error) {
    box.innerHTML = `<p class="fine error" style="padding:6px 8px">${esc(r.name || r.host)}: ${esc(r.error)}</p>
      <div class="mini-actions" style="padding:0 8px 6px">
        <button class="btn small" data-railwake="${esc(r.name)}">${svg("power")} Wake</button>
        <button class="btn small" data-railretry>Retry</button>
      </div>`;
    return;
  }
  const roots = r.roots || [];
  box.innerHTML = roots.map(s => `
    <button class="drive plain" data-rhost="${esc(r.host)}" data-rpath="${esc(s.path)}" data-rname="${esc(s.name)}" title="Browse ${esc(s.path)}">
      <span class="d-icon">${svg("folder")}</span>
      <span class="d-text"><b>${esc(s.name)}</b><i>${s.total ? fmtBytes(s.free) + " free of " + fmtBytes(s.total) : esc(s.path)}</i></span>
    </button>`).join("") || `<p class="fine" style="padding:6px 8px">That PC shares no folders yet. Add them on its Drives tab.</p>`;
}

function renderRailDrives(st) {
  if (state.rail.sel !== "local") {
    renderRailRoots();
    return;
  }
  const title = $("#railDrivesTitle");
  if (title) title.textContent = "Drives";
  const items = (st.disks || []).map(d => {
    const shared = (st.sources || []).some(s => norm(s.path) === norm(d.name + "\\") || norm(s.path).startsWith(norm(d.name + "\\")));
    const isDvd = d.type === "dvd";
    const sub = isDvd
      ? "DVD drive" + (d.total ? " · " + fmtBytes(d.free) + " free of " + fmtBytes(d.total) : " · no disc")
      : fmtBytes(d.free) + " free of " + fmtBytes(d.total);
    return `<button class="drive" data-drive="${esc(d.name)}" title="${isDvd ? "DVD drive" : shared ? "Browse" : "Echo in Drives tab"}">
      <span class="d-icon">${svg(isDvd ? "disc" : "hdd")}</span>
      <span class="d-text"><b>${esc(d.label || (isDvd ? "DVD" : "Local Disk"))} (${esc(d.name)})</b><i>${sub}</i></span>
      <span class="d-bar"><i class="${d.pct >= 90 ? "hot" : ""}" style="width:${d.pct}%"></i></span>
    </button>`;
  });
  $("#driveList").innerHTML = items.join("") || `<p class="fine" style="padding:6px 8px">No drives detected.</p>`;
}

function renderHome(st, phoneUrl) {
  $("#hostName").textContent = st.host;
  const store = (st.sources || []).filter(s => s.total > 0)
    .reduce((a, s) => ({ total: a.total + s.total, free: a.free + s.free }), { total: 0, free: 0 });
  const storePct = store.total ? Math.round(100 * (store.total - store.free) / store.total) : 0;
  setRing("#ringCpu", "#ringCpuText", st.cpu);
  setRing("#ringRam", "#ringRamText", st.memPct);
  setRing("#ringStore", "#ringStoreText", storePct);

  $("#osLine").textContent = st.os;
  $("#cpuPct").textContent = st.cpu + "%";
  $("#memPct").textContent = st.memPct + "%";
  $("#cpuBar").style.width = Math.min(st.cpu, 100) + "%";
  $("#memBar").style.width = Math.min(st.memPct, 100) + "%";
  $("#uptimeLine").textContent = "Up " + fmtUptime(st.uptime) + " · " + st.host;

  const badge = $("#engineBadge");
  badge.textContent = st.fbUp ? "Online" : "Offline";
  badge.className = "badge" + (st.fbUp ? "" : " off");
  $("#engineMeta").textContent = `${(st.sources || []).length} location${(st.sources || []).length === 1 ? "" : "s"} served on port ${st.fbPort}`;
  $("#engineLine").textContent = st.fbUp
    ? `File engine online · port ${st.fbPort} · up ${fmtUptime(st.uptime)}`
    : `File engine is offline · press Restart`;

  const ip = primaryIp(st);
  const rows = [
    ["Dashboard", `http://${ip}:${st.hubPort}/`],
    ["Classic engine", `http://${ip}:${st.fbPort}/`],
  ];
  const second = (st.ips || []).find(x => x !== ip);
  if (second) rows.push(["Also", `http://${second}:${st.hubPort}/`]);
  $("#netUrls").innerHTML = rows.map(([k, v]) =>
    `<div class="net-row"><span>${k}</span><code>${esc(v)}</code></div>`).join("");

  $("#quickSources").innerHTML = (st.sources || []).map(s =>
    `<button class="chip${s.exists ? "" : " off"}" data-source="${esc(s.path)}" title="${s.exists ? "Open" : "Not connected right now"}">${svg("folder")} ${esc(srcLabel(s))}</button>`).join("");
}
function setRing(ringSel, textSel, pct) {
  pct = Math.max(0, Math.min(100, pct || 0));
  const el = $(ringSel);
  if (!el) return;
  el.style.strokeDashoffset = String(314.16 * (1 - pct / 100));
  $(textSel).textContent = pct + "%";
}
function fmtUptime(sec) {
  sec = sec || 0;
  const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60);
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  return `${m}m`;
}

/* ---------------------------------------------------------------- glance */
// Glance = the auto-generated project index from vikrang/project-catalog
// (glance/ folder). It belongs to the catalog launcher and runs on RYZ5000 as
// the app "glance-index" (public port 18099); HomeNAS only embeds it. The URL
// is discovered when the tab opens instead of being hard-coded to one machine:
//   1. this hub's own host :18099   (hub on RYZ5000 — LAN IP or MagicDNS)
//   2. ryz5000:18099                (Tailscale MagicDNS)
//   3. catalog-cloud:18099          (Oracle gateway alias, Tailscale)
//   4. 127.0.0.1:8099               (local dev instance, this PC only)
// When none answers, each candidate's catalog launcher (:8089) is asked to
// start the app (/go/glance-index) and the probe is repeated for a few seconds.
const GLANCE_APP = "glance-index";
const GLANCE = { url: null, busy: false };
function glanceCandidates() {
  const h = location.hostname || "localhost";
  const proto = location.protocol === "https:" ? "https:" : "http:";
  const list = [`${proto}//${h}:18099`, "http://ryz5000:18099", "http://catalog-cloud:18099"];
  if (h === "localhost" || h === "127.0.0.1") list.push("http://127.0.0.1:8099");
  return list.filter((u, i) => list.indexOf(u) === i);
}
function glanceHost(url) {
  return String(url || "").replace(/^https?:\/\//, "").replace(/\/$/, "");
}
function glancePing(url, ms = 2500) {
  // no-cors: any HTTP answer resolves, a dead host / closed port rejects.
  return new Promise(resolve => {
    const ctl = new AbortController();
    const timer = setTimeout(() => { try { ctl.abort(); } catch (e) { /* ignore */ } resolve(false); }, ms);
    fetch(url, { mode: "no-cors", cache: "no-store", signal: ctl.signal })
      .then(() => { clearTimeout(timer); resolve(true); })
      .catch(() => { clearTimeout(timer); resolve(false); });
  });
}
function glanceCatalogBase(url) {
  try {
    const u = new URL(url);
    return u.protocol + "//" + u.hostname + ":8089";
  } catch (e) {
    return null;
  }
}
async function glanceEnsure(force = false) {
  const frame = $("#glanceFrame");
  if (!frame || GLANCE.busy) return;
  if (GLANCE.url && !force) return;
  GLANCE.busy = true;
  const status = $("#glanceStatus");
  const empty = $("#glanceEmpty");
  const note = $("#glanceEmptyNote");
  const open = $("#glanceOpen");
  const setStatus = t => { if (status) status.textContent = t; };
  setStatus("Locating Glance…");
  if (empty) empty.hidden = true;
  const cands = glanceCandidates();
  const tried = [];
  let found = null;
  for (const url of cands) {
    if (await glancePing(url + "/?probe=" + Date.now())) { found = url; break; }
    tried.push(url);
  }
  // Not up yet: ask a reachable catalog launcher to start the app, then re-probe.
  for (let n = 0; !found && n < tried.length; n++) {
    const url = tried[n];
    const base = glanceCatalogBase(url);
    if (!base) continue;
    if (!(await glancePing(base + "/api/health", 2000))) continue;
    setStatus("Starting Glance via " + glanceHost(base) + " …");
    try {
      fetch(base + "/go/" + GLANCE_APP + "?t=" + Date.now(), { mode: "no-cors", cache: "no-store" }).catch(() => {});
    } catch (e) { /* ignore */ }
    for (let i = 0; i < 10 && !found; i++) {
      await new Promise(r => setTimeout(r, 1200));
      if (await glancePing(url + "/?probe=" + Date.now(), 1500)) found = url;
    }
    if (found) break;
  }
  GLANCE.busy = false;
  if (!found) {
    GLANCE.url = null;
    try { frame.src = "about:blank"; } catch (e) { /* ignore */ }
    setStatus("Not reachable");
    if (note) note.textContent = "Tried " + tried.map(glanceHost).join(", ") + ".";
    if (empty) empty.hidden = false;
    return;
  }
  GLANCE.url = found;
  if (open) open.href = found + "/";
  setStatus("Served from " + glanceHost(found));
  if (empty) empty.hidden = true;
  const want = found + "/";
  if (frame.getAttribute("src") !== want) frame.src = want;
}

/* ---------------------------------------------------------------- views */
const VIEWS = ["home", "files", "twin", "media", "drives", "devices", "cameras", "printers", "glance", "tools", "install"];
function setView(name, push = true) {
  if (!VIEWS.includes(name)) name = "home";
  if (state.camStage && name !== "cameras") closeCamStage();
  state.view = name;
  document.body.dataset.view = name;
  $$(".tab").forEach(t => t.classList.toggle("is-active", t.dataset.view === name));
  // On narrow screens the tab strip scrolls sideways — keep the active tab in view.
  if (push) { const at = $('.tab[data-view="' + name + '"]'); if (at && at.scrollIntoView) { const nav = at.closest(".tabs"); if (nav && nav.scrollWidth > nav.clientWidth) at.scrollIntoView({ inline: "center", block: "nearest" }); } }
  VIEWS.forEach(v => $("#view-" + v).classList.toggle("is-active", v === name));
  if (push) history.replaceState(null, "", "#" + name);
  localStorage.setItem("hn.view", name);
  if (name === "files") {
    if (state.rail.sel !== "local" && !state.remote) {
      const rr = state.rail.roots && state.rail.roots[0];
      if (rr) { openPeerPath(state.rail.host, rr.path, rr.name); return; }
      if (!state.rail.busy) loadRailRoots();
      return;
    }
    if (state.rail.sel === "local" && state.remote) state.remote = null;
    if (!state.path) {
      const first = (state.status?.sources || []).find(s => s.exists);
      if (first) openSource(first);
    } else if (!state.entries.length && !state.loading) {
      openPath(state.path, state.rootName);
    }
  }
  if (name === "media") {
    $("#mediaWhere").textContent = state.media.items.length
      ? `${state.media.items.length} items from ${state.media.name}`
      : "Scan a drive to collect photos, videos and audio in one wall.";
    renderDlna(state.status);
    if (state.status) fillMediaRoots(state.status);
    if (state.rail.sel !== "local" && state.rail.roots === null && !state.rail.busy) loadRailRoots();
    if (!state.media.items.length && !state.media.busy) {
      if (state.rail.sel !== "local") scanPeerMedia(state.rail.host, "", "all drives");
      else scanMedia();
    }
  }
  if (name === "twin") {
    twinInit();
    // Peers come from the LAN scan, which otherwise only the Devices page runs.
    ensureLan().then(() => { if (state.view === "twin") twinRefreshHosts(); });
  }
  if (name === "drives" && state.status) renderDrivesView(state.status);
  if (name === "devices" && state.status) renderDevices(state.status);
  if (name === "devices") {
    renderLan();
    const stale = !state.lan || (Date.now() / 1000 - (state.lan.scanned || 0) > 60);
    if (stale && !state.lanBusy) scanLan();
    if (!state.printers && !state.printersBusy) loadPrinters();
    if (!state.tailscale) loadTailscale();
  }
  if (name === "cameras") {
    renderCameras();
    if (!state.cameras) loadCameras();
    // LAN scan feeds the "Found on the LAN" list above the camera cards.
    ensureLan().then(() => { if (state.view === "cameras") renderFoundCameras(); });
  }
  if (name === "printers") {
    if (state.status) $("#printerHost").textContent = state.status.host || "this PC";
    renderPrinters();
    if (!state.printers) loadPrinters();
  }
  if (name === "glance") glanceEnsure();
  if (name === "tools") {
    if (state.status) $("#toolHost").textContent = state.status.host || "this PC";
    renderSysinfo();
    loadSysinfo();
  }
  if (name === "install") initInstall(state.status || {});
}

/* ---------------------------------------------------------------- files */
function openSource(src) {
  openPath(src.path, src.name);
}

function deadSource(path) {
  const p = norm(path).replace(/[\\/]+$/, "");
  return (state.status?.sources || []).find(s => !s.exists && norm(s.path).replace(/[\\/]+$/, "") === p) || null;
}

function srcDriveSuffix(p) {
  const m = /^([A-Za-z]):[\\/]?$/.exec(p || "");
  return m ? " (" + m[1].toUpperCase() + ":)" : "";
}

function srcLabel(s) {
  const suf = srcDriveSuffix(s.path);
  if (!suf) return s.name;
  const letter = suf.charAt(2);
  const named = new RegExp("(^|[^A-Za-z])" + letter.toUpperCase() + "($|[^A-Za-z])", "i").test(s.name);
  return named ? s.name : s.name + suf;
}

async function openPath(path, name = "", host = "") {
  if (host && !isSelfHost(host)) return openPeerPath(host, path, name);
  const ph = phonePart(path);
  if (ph) return openPhonePath(ph, name);
  state.phone = null;
  state.remote = null;
  ensureLocalRail();
  const dead = deadSource(path);
  if (dead) {
    toast(`${dead.name} is not connected — plug the drive in, then reopen.`, true);
    return;
  }
  state.loading = true;
  try {
    const data = await api("/api/fs/list?path=" + enc(path));
    state.path = data.path;
    state.root = data.root;
    state.rootName = data.rootName || name || data.root;
    state.entries = data.entries || [];
    state.parent = data.parent || "";
    state.selected.clear();
    updateSelBar();
    state.search = "";
    $("#searchInput").value = "";
    localStorage.setItem("hn.path", state.path);
    localStorage.setItem("hn.root", state.root);
    localStorage.setItem("hn.rootName", state.rootName);
    if ($("#fileRootSel")) $("#fileRootSel").value = state.root;
    setView("files", false);
    history.replaceState(null, "", "#files");
    recordHistory({ path: state.path, host: "", name: state.rootName });
    renderFiles();
  } catch (e) {
    toast(e.message, true);
    const first = (state.status?.sources || []).find(s => s.exists);
    if (first && norm(first.path) !== norm(path)) openPath(first.path, first.name);
    else {
      state.entries = [];
      renderFiles();
    }
  } finally {
    state.loading = false;
  }
}

async function openPhonePath(ph, name = "") {
  state.loading = true;
  try {
    const d = await api(`/api/phone/list?ip=${enc(ph.ip)}&root=${enc(ph.root)}&path=${enc(ph.rel)}`);
    const base = `phone://${ph.ip}/${ph.root}`;
    state.remote = null;
    ensureLocalRail();
    state.phone = { ip: ph.ip, root: ph.root, rel: ph.rel };
    state.path = base + (ph.rel ? "/" + ph.rel : "");
    state.root = base;
    state.rootName = name || `Phone ${ph.ip}`;
    const relParent = ph.rel ? ph.rel.split("/").slice(0, -1).join("/") : "";
    state.parent = ph.rel ? (relParent ? base + "/" + relParent : base) : "";
    state.entries = (d.entries || []).map(e => ({ ...e, path: base + "/" + e.path }));
    state.selected.clear();
    updateSelBar();
    state.search = "";
    $("#searchInput").value = "";
    setView("files", false);
    history.replaceState(null, "", "#files");
    recordHistory({ path: state.path, host: "", name: state.rootName });
    renderFiles();
    toast("Phone storage · open files here, or send new ones to this folder.");
  } catch (e) {
    toast(e.message, true);
  } finally {
    state.loading = false;
  }
}

async function openPeerPath(host, path, name = "") {
  state.loading = true;
  try {
    const data = await api(`/api/peer/browse?host=${enc(host)}&path=${enc(path)}`);
    const label = state.rail && state.rail.sel !== "local" && state.rail.name ? state.rail.name : host;
    state.phone = null;
    state.remote = { host, name: label };
    if (state.rail && state.rail.sel === "local") {
      const dev = ((state.status && state.status.devices) || []).find(d => d.ip === host || d.name === host);
      const mname = (dev && dev.name) || label || host;
      state.rail = { sel: mname, host, name: mname, roots: null, busy: true, error: "" };
      if (state.status) {
        renderMachines(state.status);
        renderRailDrives(state.status);
      }
      loadRailRoots();
    }
    state.path = data.path;
    state.root = data.root;
    state.rootName = label + " · " + (data.rootName || name || data.root);
    state.entries = data.entries || [];
    state.parent = data.parent || "";
    state.selected.clear();
    updateSelBar();
    state.search = "";
    $("#searchInput").value = "";
    setView("files", false);
    history.replaceState(null, "", "#files");
    recordHistory({ path: state.path, host: state.remote ? state.remote.host : "", name: state.rootName });
    renderFiles();
    toast(`Browsing ${label} — read-only here. Use Twin to copy files between PCs.`);
  } catch (e) {
    toast(e.message, true);
  } finally {
    state.loading = false;
  }
}

function navTo(path) {
  if (state.remote) return openPeerPath(state.remote.host, path);
  return openPath(path);
}

function ensureLocalRail() {
  if (!state.rail || state.rail.sel === "local") return;
  const st = state.status || {};
  state.rail = { sel: "local", host: "", name: st.host || "This PC", roots: null, busy: false, error: "" };
  if (state.status) {
    renderMachines(st);
    renderRailDrives(st);
  }
}

function closePathEditor() {
  const form = $("#pathForm");
  if (form) form.hidden = true;
  const crumbs = $("#crumbs");
  if (crumbs) crumbs.hidden = false;
  const pe = $("#pathEditBtn");
  if (pe) pe.hidden = false;
}

function openPathEditor() {
  const form = $("#pathForm");
  const input = $("#pathInput");
  if (!form || !input) return;
  input.value = state.path || "";
  form.hidden = false;
  const crumbs = $("#crumbs");
  if (crumbs) crumbs.hidden = true;
  const pe = $("#pathEditBtn");
  if (pe) pe.hidden = true;
  input.focus();
  input.select();
}

function recordHistory(loc) {
  closePathEditor();
  const h = state.hist;
  if (h.jump) { h.jump = false; updateNavButtons(); return; }
  const cur = h.stack[h.idx];
  if (cur && norm(cur.path) === norm(loc.path) && (cur.host || "") === (loc.host || "")) {
    updateNavButtons();
    return;
  }
  h.stack = h.stack.slice(0, h.idx + 1);
  h.stack.push(loc);
  if (h.stack.length > 100) h.stack.shift();
  h.idx = h.stack.length - 1;
  updateNavButtons();
}

function updateNavButtons() {
  const h = state.hist;
  const back = $("#navBackBtn"), fwd = $("#navFwdBtn"), up = $("#navUpBtn");
  if (back) back.disabled = h.idx <= 0;
  if (fwd) fwd.disabled = h.idx < 0 || h.idx >= h.stack.length - 1;
  if (up) up.disabled = !state.parent;
}

async function openHistory(delta) {
  const h = state.hist;
  const ni = h.idx + delta;
  if (ni < 0 || ni >= h.stack.length) return;
  const loc = h.stack[ni];
  h.idx = ni;
  h.jump = true;
  try {
    if (loc.host && !isSelfHost(loc.host)) await openPeerPath(loc.host, loc.path, loc.name || "");
    else if (phonePart(loc.path)) await openPhonePath(phonePart(loc.path), loc.name || "");
    else await openPath(loc.path, loc.name || "");
  } finally {
    h.jump = false;
    updateNavButtons();
  }
}

function goUp() {
  if (!state.parent) return;
  navTo(state.parent);
}

async function refreshFiles(keepSearch = true) {
  if (state.loading) return;
  const q = keepSearch ? state.search : "";
  if (state.remote) await openPeerPath(state.remote.host, state.path, "");
  else await openPath(state.path);
  if (q) {
    state.search = q;
    const si = $("#searchInput");
    if (si) si.value = q;
    renderFiles();
  }
}

async function goToTypedPath(raw) {
  const p = String(raw || "").trim().replace(/^"|"$/g, "");
  if (!p) return;
  await navTo(p);
}

function viewUrl(path, inline = true) {
  if (state.remote) return twinFileUrl(state.remote.host, path, inline);
  return fileUrl(path, inline);
}

function remoteReadonly() {
  if (!state.remote) return false;
  toast("This is another PC's folder — read-only here. Use Twin to copy files across.", true);
  return true;
}

function sortEntries(rows) {
  const k = state.sort, dir = state.dir;
  return rows.slice().sort((a, b) => {
    if (a.dir !== b.dir) return a.dir ? -1 : 1;
    let r = 0;
    if (k === "size") r = (a.size || 0) - (b.size || 0);
    else if (k === "mtime") r = (a.mtime || 0) - (b.mtime || 0);
    else r = a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: "base" });
    return r * dir;
  });
}

function visibleEntries() {
  const q = state.search.trim().toLowerCase();
  return sortEntries(state.entries.filter(e => !q || e.name.toLowerCase().includes(q)));
}

function renderFiles() {
  renderCrumbs();
  const rows = visibleEntries();
  const remote = !!state.remote;
  const totalSize = rows.reduce((a, e) => a + (e.size || 0), 0);
  $("#fileMeta").textContent = `${rows.length} item${rows.length === 1 ? "" : "s"} · ${fmtBytes(totalSize)}` +
    (remote ? ` · ${state.remote.name} · read-only` : "");
  const upLabel = $("#uploadInput") && $("#uploadInput").closest("label");
  const dirLabel = $("#uploadDir") && $("#uploadDir").closest("label");
  const mk = $("#newFolderBtn");
  if (upLabel) upLabel.hidden = remote;
  if (dirLabel) dirLabel.hidden = remote;
  if (mk) mk.hidden = remote;
  $("#fileEmpty").hidden = rows.length > 0;
  $("#fileList").hidden = state.layout !== "list" || rows.length === 0;
  $("#fileGrid").hidden = state.layout !== "grid" || rows.length === 0;
  $("#listBtn").classList.toggle("is-active", state.layout === "list");
  $("#gridBtn").classList.toggle("is-active", state.layout === "grid");
  updateSelBar();
  if (!rows.length) return;

  if (state.layout === "list") {
    $("#fileList").innerHTML = `
      <div class="ft-head"><label class="ft-check"><input type="checkbox" id="selAll" title="Select all in this folder"></label><span>Name</span><span>Size</span><span>Modified</span><span></span></div>` +
      rows.map(e => {
        const k = kindOf(e);
        const sel = state.selected.has(e.path);
        return `<div class="ft-row ${sel ? "is-selected" : ""}" data-path="${esc(e.path)}" data-dir="${e.dir ? 1 : 0}" data-name="${esc(e.name)}">
          <label class="ft-check"><input type="checkbox" data-select="${esc(e.path)}" title="Select"${sel ? " checked" : ""}></label>
          <div class="ft-name">
            <span class="f-ico ${k}">${svg(ICON[k])}</span>
            <button data-open="${esc(e.path)}" data-kind="${e.dir ? "dir" : "file"}">${esc(e.name)}</button>
          </div>
          <span class="ft-size">${e.dir ? "—" : fmtBytes(e.size)}</span>
          <span class="ft-date">${fmtDate(e.mtime)}</span>
          <div class="ft-actions">
            ${e.dir ? "" : `<a class="icon-btn" href="${viewUrl(e.path, false)}" title="Download">${svg("download")}</a>`}
            ${remote ? "" : `<button class="icon-btn" data-act="rename" title="Rename">${svg("pencil")}</button>
            <button class="icon-btn danger" data-act="delete" title="Delete">${svg("trash")}</button>`}
          </div>
        </div>`;
      }).join("");
  } else {
    $("#fileGrid").innerHTML = rows.map(e => {
      const k = kindOf(e);
      const sel = state.selected.has(e.path);
      const thumb = k === "img"
        ? `<img src="${viewUrl(e.path)}" alt="" loading="lazy">`
        : svg(ICON[k]);
      return `<div class="f-tile ${sel ? "is-selected" : ""}" data-path="${esc(e.path)}" data-dir="${e.dir ? 1 : 0}" data-name="${esc(e.name)}">
        <label class="ft-check t-select"><input type="checkbox" data-select="${esc(e.path)}" title="Select"${sel ? " checked" : ""}></label>
        <div class="thumb${k === "img" ? "" : " f-ico " + k}">${thumb}</div>
        <button class="t-name" data-open="${esc(e.path)}" data-kind="${e.dir ? "dir" : "file"}">${esc(e.name)}</button>
        <span class="t-meta">${e.dir ? "Folder" : fmtBytes(e.size)} · ${fmtDate(e.mtime)}</span>
        <div class="t-actions">
          ${e.dir ? "" : `<a class="icon-btn" href="${viewUrl(e.path, false)}" title="Download">${svg("download")}</a>`}
          ${remote ? "" : `<button class="icon-btn" data-act="rename" title="Rename">${svg("pencil")}</button>
          <button class="icon-btn danger" data-act="delete" title="Delete">${svg("trash")}</button>`}
        </div>
      </div>`;
    }).join("");
  }
  syncSelAll();
  updateSelectAllBtn();
}

function selectedEntries() {
  return state.entries.filter(e => state.selected.has(e.path));
}

function updateSelBar() {
  const n = state.selected.size;
  const bar = $("#selBar");
  if (!bar) return;
  const remote = !!state.remote;
  const phone = !!state.phone;
  bar.hidden = n === 0;
  $("#selCount").textContent = n + " selected";
  const one = n === 1 ? selectedEntries()[0] : null;
  $("#selViewBtn").hidden = !one;
  $("#selViewBtn").textContent = one && one.dir ? "Open" : "View";
  $("#selRenameBtn").hidden = !one || remote || phone;
  ["#selCopyBtn", "#selMoveBtn", "#selDeleteBtn"].forEach(s => { const b = $(s); if (b) b.hidden = remote; });
  const zip = $("#selZipBtn");
  if (zip) {
    zip.hidden = phone;
    zip.innerHTML = svg("archive") + (remote ? " Zip & download" : " Zip");
  }
  updateSelectAllBtn();
  updateNavButtons();
}

function updateSelectAllBtn() {
  const btn = $("#selectAllBtn");
  if (!btn) return;
  const vis = visibleEntries();
  const allOn = vis.length > 0 && vis.every(e => state.selected.has(e.path));
  btn.disabled = vis.length === 0;
  btn.innerHTML = svg(allOn ? "x" : "list") + (allOn ? " Clear selection" : " Select all");
  btn.title = allOn ? "Clear the selection" : "Select all items shown";
}

function viewSelected() {
  const e = selectedEntries()[0];
  if (!e) return;
  if (e.dir) navTo(e.path);
  else preview(e, state.remote ? state.remote.host : "");
}

function renameSelected() {
  const e = selectedEntries()[0];
  if (e) renameEntry(e);
}

function syncSelAll() {
  const all = $("#selAll");
  if (!all) return;
  const vis = visibleEntries().map(e => e.path);
  const on = vis.filter(p => state.selected.has(p)).length;
  all.checked = vis.length > 0 && on === vis.length;
  all.indeterminate = on > 0 && on < vis.length;
}

function paintSelection() {
  $$("[data-select]").forEach(box => {
    const row = box.closest("[data-path]");
    const on = state.selected.has(box.dataset.select);
    box.checked = on;
    if (row) row.classList.toggle("is-selected", on);
  });
  updateSelBar();
  syncSelAll();
}

function selectAllVisible(on) {
  visibleEntries().forEach(e => {
    if (on) state.selected.add(e.path);
    else state.selected.delete(e.path);
  });
  paintSelection();
}

async function deleteSelected() {
  if (phoneReadonly() || remoteReadonly()) return;
  const paths = Array.from(state.selected);
  if (!paths.length) return;
  const ok = await askConfirm({
    title: `Delete ${paths.length} selected item${paths.length === 1 ? "" : "s"}?`,
    text: "They are removed from disk and this cannot be undone. Shared roots are skipped.",
    ok: "Delete",
  });
  if (!ok) return;
  let done = 0;
  const fails = [];
  for (const p of paths) {
    try { await api("/api/fs/delete", { path: p }); done++; }
    catch (e) { fails.push(e.message); }
  }
  state.selected.clear();
  toast(fails.length
    ? `Deleted ${done}, ${fails.length} failed: ${fails[0]}`
    : `Deleted ${done} item${done === 1 ? "" : "s"}`, fails.length > 0);
  await openPath(state.path);
}

async function openDest(mode) {
  if (!state.selected.size) return;
  if (phoneReadonly() || remoteReadonly()) return;
  state.dest = { mode, path: state.path, root: state.root };
  $("#destTitle").textContent = mode === "copy" ? "Copy selected items to…" : "Move selected items to…";
  $("#destGoBtn").textContent = mode === "copy" ? "Copy here" : "Move here";
  $("#destRootSel").innerHTML = (state.status?.sources || [])
    .filter(s => s.exists).map(s => `<option value="${esc(s.path)}">${esc(s.name)}</option>`).join("");
  $("#destDialog").showModal();
  await loadDest(state.path);
}

async function loadDest(path) {
  try {
    const d = await api("/api/fs/list?path=" + enc(path));
    state.dest.path = d.path;
    state.dest.root = d.root;
    $("#destPath").textContent = d.path;
    $("#destRootSel").value = d.root;
    const dirs = (d.entries || []).filter(e => e.dir);
    $("#destList").innerHTML = dirs.map(e =>
      `<button type="button" class="dest-row" data-dest="${esc(e.path)}">${svg("folder")}<span>${esc(e.name)}</span>${svg("chev-r")}</button>`
    ).join("") || `<p class="fine">No subfolders here — you can use this folder.</p>`;
    $("#destUp").disabled = !d.root || norm(d.path) === norm(d.root) || !norm(d.path).startsWith(norm(d.root));
  } catch (e) { toast(e.message, true); }
}

async function runTransfer() {
  const d = state.dest;
  if (!d) return;
  const paths = Array.from(state.selected);
  const btn = $("#destGoBtn");
  btn.disabled = true;
  try {
    const r = await api(d.mode === "copy" ? "/api/fs/copy" : "/api/fs/move", { paths, dest: d.path });
    const n = (r.done || []).length;
    const verb = d.mode === "copy" ? "Copied" : "Moved";
    if ((r.errors || []).length) toast(`${verb} ${n}, ${r.errors.length} skipped: ${r.errors[0]}`, true);
    else toast(`${verb} ${n} item${n === 1 ? "" : "s"}`);
    state.selected.clear();
    $("#destDialog").close();
    await openPath(state.path);
  } catch (e) { toast(e.message, true); }
  finally { btn.disabled = false; }
}

async function zipSelected() {
  if (phoneReadonly()) return;
  const paths = Array.from(state.selected);
  if (!paths.length) return;
  const btn = $("#selZipBtn");
  if (btn) { btn.disabled = true; btn.textContent = "Zipping…"; }
  let msg = "", bad = false;
  try {
    if (state.remote) {
      const host = state.remote.host;
      const pc = state.remote.name || host;
      const r = await api("/api/peer/zip", { host, paths });
      const skipped = (r.skipped || []).length;
      msg = `Zipped ${r.name || "archive"} on ${pc}` + (r.count ? ` · ${r.count} file${r.count === 1 ? "" : "s"}` : "") + (skipped ? ` · ${skipped} skipped` : "");
      bad = skipped > 0;
      const a = document.createElement("a");
      a.href = twinFileUrl(host, r.path, false);
      a.download = r.name || "";
      document.body.appendChild(a);
      a.click();
      a.remove();
    } else {
      const r = await api("/api/fs/zip", { paths });
      const size = r.entry && r.entry.size ? " · " + fmtBytes(r.entry.size) : "";
      const skipped = (r.skipped || []).length;
      msg = `Created ${r.name || "zip"}${size}` + (skipped ? ` · ${skipped} skipped` : "");
      bad = skipped > 0;
    }
    state.selected.clear();
    await refreshFiles(true);
    toast(msg, bad);
  } catch (e) {
    toast(e.message, true);
  } finally {
    if (btn) btn.disabled = false;
    updateSelBar();
  }
}

function closeCtx() {
  const m = $("#ctxMenu");
  if (m) m.hidden = true;
}

function openCtx(x, y) {
  const menu = $("#ctxMenu");
  const sel = selectedEntries();
  const one = sel.length === 1 ? sel[0] : null;
  const many = sel.length > 1 ? ` <small>${sel.length} items</small>` : "";
  const items = [];
  if (one) {
    items.push(`<button class="ctx-item" data-ctx="view">${svg(one.dir ? "folder" : "file")} ${one.dir ? "Open folder" : "View"}</button>`);
    if (!state.phone && !state.remote) items.push(`<button class="ctx-item" data-ctx="rename">${svg("pencil")} Rename</button>`);
    if (!one.dir) {
      items.push(`<a class="ctx-item" href="${viewUrl(one.path, false)}" download>${svg("download")} Download</a>`);
    }
    items.push(`<div class="ctx-sep"></div>`);
  }
  if (sel.length && !state.phone) {
    items.push(`<button class="ctx-item" data-ctx="zip">${svg("archive")} ${state.remote ? "Zip & download" : "Zip selected"}${many}</button>`);
    if (!state.remote) {
      items.push(`<button class="ctx-item" data-ctx="copy">${svg("copy")} Copy${many}</button>`);
      items.push(`<button class="ctx-item" data-ctx="move">${svg("move")} Move${many}</button>`);
      items.push(`<button class="ctx-item danger" data-ctx="delete">${svg("trash")} Delete${many}</button>`);
    }
  } else if (!sel.length) {
    if (!state.phone) items.push(`<button class="ctx-item" data-ctx="newfolder">${svg("plus")} New folder</button>`);
    items.push(`<button class="ctx-item" data-ctx="selectall">${svg("list")} Select all</button>`);
  }
  menu.innerHTML = items.join("");
  menu.hidden = false;
  const r = menu.getBoundingClientRect();
  menu.style.left = Math.max(6, Math.min(x, innerWidth - r.width - 8)) + "px";
  menu.style.top = Math.max(6, Math.min(y, innerHeight - r.height - 8)) + "px";
}

function renderCrumbs() {
  const root = state.root || state.path;
  const parts = [];
  if (root) {
    parts.push({ label: state.rootName || root, path: root });
    let rel = state.path.slice(root.length).replace(/^[\\/]+/, "");
    if (rel) {
      let acc = root;
      rel.split(/[\\/]+/).filter(Boolean).forEach(seg => {
        acc = acc.replace(/[\\/]+$/, "") + (acc.includes("\\") ? "\\" : "/") + seg;
        parts.push({ label: seg, path: acc });
      });
    }
  }
  $("#crumbs").innerHTML = parts.map((p, i) =>
    `<button class="${i === 0 ? "root" : ""}" data-crumb="${esc(p.path)}">${esc(p.label)}</button>` +
    (i < parts.length - 1 ? `<span class="sep">${svg("chev-r", "i")}</span>` : "")
  ).join("");
}

function phoneReadonly() {
  if (!state.phone) return false;
  toast("Delete, rename and move are off for phone storage. You can still send files here.", true);
  return true;
}

async function renameEntry(entry) {
  if (phoneReadonly() || remoteReadonly()) return;
  const name = await askText({
    title: "Rename",
    hint: entry.name,
    value: entry.name,
    ok: "Rename",
  });
  if (!name || name === entry.name) return;
  try {
    await api("/api/fs/rename", { path: entry.path, name });
    toast("Renamed to " + name);
    await openPath(state.path);
  } catch (e) { toast(e.message, true); }
}

async function deleteEntry(entry) {
  if (phoneReadonly() || remoteReadonly()) return;
  const ok = await askConfirm({
    title: "Delete “" + entry.name + "”?",
    text: entry.dir
      ? "This deletes the folder and everything inside it. This cannot be undone."
      : "This file is permanently deleted. This cannot be undone.",
  });
  if (!ok) return;
  try {
    await api("/api/fs/delete", { path: entry.path });
    toast("Deleted " + entry.name);
    await openPath(state.path);
  } catch (e) { toast(e.message, true); }
}

/* ---------------------------------------------------------------- preview */
function isSelfHost(host) {
  if (!host) return true;
  const st = state.status || {};
  const h = String(host).toLowerCase();
  return h === String(st.ip || "").toLowerCase() ||
    h === String(st.host || "").toLowerCase() ||
    (st.ips || []).some(x => String(x).toLowerCase() === h);
}

function twinFileUrl(host, path, inline) {
  if (isSelfHost(host)) return fileUrl(path, inline);
  return `/api/peer/file?host=${enc(host)}&path=${enc(path)}` + (inline ? "&inline=1" : "&dl=1");
}

async function preview(entry, host = "") {
  const k = kindOf(entry);
  const self = isSelfHost(host);
  $("#pvName").textContent = entry.name;
  $("#pvMeta").textContent = `${entry.dir ? "Folder" : fmtBytes(entry.size)} · ${fmtDate(entry.mtime)}`;
  $("#pvDownload").href = twinFileUrl(host, entry.path, false);
  $("#pvDownload").style.display = entry.dir ? "none" : "";
  const body = $("#pvBody");
  const url = twinFileUrl(host, entry.path, true);

  if (k === "img") {
    body.innerHTML = `<img src="${url}" alt="${esc(entry.name)}">`;
  } else if (k === "vid") {
    body.innerHTML = `<video src="${url}" controls autoplay playsinline></video>`;
  } else if (k === "aud") {
    body.innerHTML = `<audio src="${url}" controls autoplay></audio>`;
  } else if (k === "pdf") {
    body.innerHTML = `<iframe src="${url}" title="${esc(entry.name)}"></iframe>`;
  } else if (TEXT_EXT.has((entry.ext || "").toLowerCase())) {
    body.innerHTML = `<pre>Loading…</pre>`;
    try {
      const t = await api(self
        ? "/api/fs/text?path=" + enc(entry.path)
        : "/api/peer/text?host=" + enc(host) + "&path=" + enc(entry.path));
      body.innerHTML = `<pre>${esc(t.text)}${t.truncated ? "\n\n… truncated preview" : ""}</pre>`;
    } catch (e) {
      body.innerHTML = `<div class="pv-none">${svg("file")}<b>No preview</b><a href="${url}">Open file</a></div>`;
    }
  } else {
    body.innerHTML = `<div class="pv-none">${svg(ICON[k] || "file")}<b>No inline preview</b>
      <span>${esc(entry.name)}</span><a href="${twinFileUrl(host, entry.path, false)}">Download instead</a></div>`;
  }
  $("#previewDialog").showModal();
}

/* ---------------------------------------------------------------- uploads */
function ensureRemoteDir(base, relDirs, made) {
  return relDirs.reduce(async (chain, seg) => {
    const parent = await chain;
    const target = parent.replace(/[\\/]+$/, "") + (parent.includes("\\") ? "\\" : "/") + seg;
    if (!made.has(norm(target))) {
      try { await api("/api/fs/mkdir", { path: parent, name: seg }); } catch (e) { /* exists */ }
      made.add(norm(target));
    }
    return target;
  }, Promise.resolve(base));
}

async function uploadFiles(fileList, keepTree) {
  if (remoteReadonly()) return;
  const files = Array.from(fileList);
  if (!files.length) return;
  const ph = state.phone ? { ...state.phone } : null;
  const made = new Set();
  const total = files.reduce((a, f) => a + f.size, 0);
  let done = 0;
  $("#uploadStatus").hidden = false;
  $("#uploadBar").style.width = "0%";

  for (let i = 0; i < files.length; i++) {
    const f = files[i];
    try {
      let dir = state.path;
      let rel = ph ? ph.rel : "";
      if (keepTree && f.webkitRelativePath) {
        const segs = f.webkitRelativePath.split("/").slice(0, -1);
        if (ph) rel = await ensurePhoneDir(ph, rel, segs, made);
        else dir = await ensureRemoteDir(state.path, segs, made);
      }
      const onp = (loaded) => {
        const pct = total ? Math.round(100 * (done + loaded) / total) : 0;
        $("#uploadBar").style.width = pct + "%";
        $("#uploadText").textContent =
          `${ph ? "Sending" : "Uploading"} ${i + 1}/${files.length} · ${f.name}`;
      };
      if (ph) await uploadToPhone(f, ph, rel, onp);
      else await uploadOne(f, dir, onp);
      done += f.size;
    } catch (e) {
      toast(`Upload failed: ${f.name} — ${e.message}`, true);
    }
  }
  $("#uploadStatus").hidden = true;
  await openPath(state.path);
  toast(ph ? `Sent ${files.length} file${files.length === 1 ? "" : "s"} to the phone`
           : `Uploaded ${files.length} file${files.length === 1 ? "" : "s"}`);
}

async function ensurePhoneDir(ph, rel, segs, made) {
  let cur = rel;
  for (const seg of segs) {
    const parent = cur;
    cur = cur ? cur + "/" + seg : seg;
    if (made.has(cur)) continue;
    try {
      await api("/api/phone/mkdir", { ip: ph.ip, root: ph.root, path: parent, name: seg });
    } catch (e) { /* may already exist */ }
    made.add(cur);
  }
  return cur;
}

function uploadOne(file, dir, onProgress) {
  return xhrUpload(file, `/api/fs/upload?dir=${enc(dir)}&name=${enc(file.name)}`, onProgress);
}

function uploadToPhone(file, ph, rel, onProgress) {
  const url = `/api/phone/upload?ip=${enc(ph.ip)}&root=${enc(ph.root)}`
    + `&path=${enc(rel)}&name=${enc(file.name)}`;
  return xhrUpload(file, url, onProgress);
}

function xhrUpload(file, url, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.setRequestHeader("X-HomeNAS", "1");
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.upload.onprogress = e => { if (e.lengthComputable) onProgress(e.loaded); };
    xhr.onload = () => {
      let data = {};
      try { data = JSON.parse(xhr.responseText); } catch (e) { /* ignore */ }
      if (xhr.status < 300 && data.ok !== false) resolve(data);
      else reject(new Error(data.error || ("HTTP " + xhr.status)));
    };
    xhr.onerror = () => reject(new Error("network error"));
    xhr.send(file);
  });
}

/* ---------------------------------------------------------------- media */
function mediaKindOf(ext) {
  if (KIND.img.has(ext)) return "photo";
  if (KIND.vid.has(ext)) return "video";
  if (KIND.aud.has(ext)) return "audio";
  return "";
}

function mediaMeta() {
  const sel = $("#mediaRootSel");
  const remote = state.rail && state.rail.sel !== "local";
  if (remote) {
    const root = (sel && sel.value) || "";
    const name = sel && sel.selectedIndex >= 0 && sel.options[sel.selectedIndex]
      ? sel.options[sel.selectedIndex].text
      : "all drives";
    return { root, name };
  }
  const root = (sel && sel.value) || state.root ||
    (state.status?.sources || []).find(s => s.exists)?.path || "";
  const name = sel && sel.selectedIndex >= 0 && sel.options[sel.selectedIndex]
    ? sel.options[sel.selectedIndex].text
    : (state.root ? state.rootName : root);
  return { root, name };
}

async function scanMedia(meta) {
  const remote = state.rail && state.rail.sel !== "local";
  if (remote) {
    const m = meta || mediaMeta();
    return scanPeerMedia(state.rail.host, m.root || "", m.root ? (m.name || m.root) : "all drives");
  }
  const m = meta || mediaMeta();
  if (!m.root) { toast("Add a shared drive first", true); return; }
  if (state.media.busy) { state.media.pending = m; return; }
  await runMediaScan(m);
}

async function runMediaScan(meta) {
  const token = ++state.media.token;
  const btn = $("#scanBtn");
  state.media.busy = true;
  state.media.peer = null;
  state.media.root = meta.root;
  state.media.name = meta.name || meta.root;
  state.media.items = [];
  state.media.sel.clear();
  $("#mediaGrid").innerHTML = "";
  $("#mediaEmpty").hidden = true;
  $("#mediaWhere").textContent = `Scanning ${state.media.name}…`;
  $("#mediaGrid").classList.add("scanning");
  btn.disabled = true;
  try {
    const data = await api("/api/media?root=" + enc(meta.root) + "&kind=all&limit=" + (state.mediaLimit || 400));
    if (token !== state.media.token) return;
    state.media.items = data.items || [];
    if (!state.media.items.length) {
      $("#mediaWhere").textContent =
        `No photos, videos or audio found in ${state.media.name} — try another drive`;
    }
    renderMedia();
  } catch (e) {
    if (token !== state.media.token) return;
    if (e instanceof TypeError && !meta.retried) {
      $("#mediaWhere").textContent = `Reconnecting to ${state.media.name}…`;
      setTimeout(() => {
        if (!state.media.busy && !state.media.pending) runMediaScan({ ...meta, retried: true });
      }, 800);
      return;
    }
    const msg = e instanceof TypeError
      ? "could not reach the hub — check it is running, then scan again"
      : e.message;
    state.media.items = [];
    $("#mediaWhere").textContent = `Could not scan ${state.media.name}: ${msg}`;
    $("#mediaEmptyTitle").textContent = "Scan failed";
    $("#mediaEmptyText").textContent = msg;
    $("#mediaEmpty").hidden = false;
    toast("Scan failed: " + msg, true);
  } finally {
    state.media.busy = false;
    btn.disabled = false;
    $("#mediaGrid").classList.remove("scanning");
    const next = state.media.pending;
    state.media.pending = null;
    if (next) runMediaScan(next);
  }
}

function switchMediaRoot() {
  const meta = mediaMeta();
  if (state.rail && state.rail.sel !== "local") { scanMedia(meta); return; }
  if (!meta.root) { toast("Add a shared drive first", true); return; }
  state.media.token++;
  state.media.items = [];
  state.media.sel.clear();
  state.media.peer = null;
  state.media.root = meta.root;
  state.media.name = meta.name;
  $("#mediaGrid").innerHTML = "";
  $("#mediaEmpty").hidden = true;
  $("#mediaWhere").textContent = `Scanning ${meta.name}…`;
  scanMedia(meta);
}

async function scanPeerMedia(host, root, name) {
  const machine = (state.rail && state.rail.sel !== "local" && state.rail.name) || host;
  const token = ++state.media.token;
  state.media.busy = true;
  state.media.sel.clear();
  state.media.peer = { host, label: machine };
  state.media.root = root;
  state.media.name = name;
  state.media.items = [];
  $("#mediaGrid").innerHTML = "";
  $("#mediaEmpty").hidden = true;
  $("#mediaWhere").textContent = `Scanning ${name || "all drives"} on ${machine}…`;
  $("#mediaGrid").classList.add("scanning");
  if (state.view !== "media") { setView("media", false); history.replaceState(null, "", "#media"); }
  try {
    const q = `/api/peer/media?host=${enc(host)}&root=${enc(root)}&kind=all&limit=${state.mediaLimit || 400}`;
    const r = await api(q);
    if (token !== state.media.token) return;
    state.media.items = (r.items || []).map(it => ({ ...it, peer: r.host || "", base: r.base || "", srcHost: host }));
    state.media.name = `${r.host || host} · ${r.rootName || name}`;
    $("#mediaWhere").textContent = state.media.items.length
      ? `${state.media.items.length} media items in ${state.media.name}`
      : `No media found in ${state.media.name} — try another drive`;
    renderMedia();
  } catch (e) {
    if (token !== state.media.token) return;
    state.media.items = [];
    $("#mediaWhere").textContent = `Could not scan ${name}: ${e.message}`;
    renderMedia();
    toast(e.message, true);
  } finally {
    if (token === state.media.token) {
      state.media.busy = false;
      $("#mediaGrid").classList.remove("scanning");
    }
  }
}

function peerItemHost(it) {
  if (it.srcHost) return it.srcHost;
  if (it.peer && /^\d{1,3}(\.\d{1,3}){3}$/.test(it.peer)) return it.peer;
  const m = /^https?:\/\/([^:/]+)/.exec(it.base || "");
  return m ? m[1] : (it.peer || "");
}

function peerMediaUrl(it, inline = true) {
  if (it.base) {
    return `/api/peer/file?host=${enc(peerItemHost(it))}&path=${enc(it.path)}` + (inline ? "&inline=1" : "&dl=1");
  }
  return fileUrl(it.path, inline);
}

function peerArtUrl(it) {
  if (it.base) return `/api/peer/art?host=${enc(peerItemHost(it))}&path=${enc(it.path)}&v=${state.artV || 0}`;
  return `/api/art?path=${enc(it.path)}&v=${state.artV || 0}`;
}

function mediaVisible() {
  return state.media.items.filter(it =>
    state.media.kind === "all" || mediaKindOf((it.ext || "").toLowerCase()) === state.media.kind);
}

function mediaUpdateSel() {
  const bar = $("#mediaSelBar");
  if (!bar) return;
  const local = state.media.items.filter(it => !it.base);
  const items = mediaVisible().filter(it => !it.base).slice(0, 400);
  const sel = state.media.sel;
  for (const p of [...sel]) if (!local.some(it => it.path === p)) sel.delete(p);
  const n = sel.size;
  bar.hidden = !local.length;
  $("#mediaSelCount").textContent = n ? `${n} selected` : "Tick files to select, or use Select all";
  const all = $("#mediaSelAll");
  all.checked = items.length > 0 && items.every(it => sel.has(it.path));
  all.indeterminate = n > 0 && !all.checked;
  $("#mediaDownloadBtn").disabled = !n;
  $("#mediaDeleteBtn").disabled = !n;
  $("#mediaClearBtn").disabled = !n;
}

function mediaTogglePick(cb) {
  const on = cb.checked;
  const path = cb.dataset.mselect;
  if (on) state.media.sel.add(path); else state.media.sel.delete(path);
  const tile = cb.closest(".m-tile");
  if (tile) tile.classList.toggle("picked", on);
  mediaUpdateSel();
}

function mediaSelectAll(on) {
  for (const it of mediaVisible().slice(0, 400)) {
    if (it.base) continue;
    if (on) state.media.sel.add(it.path); else state.media.sel.delete(it.path);
  }
  renderMedia();
}

async function mediaDownloadSelected() {
  const picks = state.media.items.filter(it => state.media.sel.has(it.path));
  if (!picks.length) return;
  toast(`Downloading ${picks.length} file${picks.length === 1 ? "" : "s"}…`);
  for (const it of picks) {
    const a = document.createElement("a");
    a.href = fileUrl(it.path, false);
    a.download = it.name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    await new Promise(r => setTimeout(r, 350));
  }
}

async function mediaDeleteSelected() {
  const picks = state.media.items.filter(it => state.media.sel.has(it.path));
  if (!picks.length) return;
  const ok = await askConfirm({
    title: `Delete ${picks.length} file${picks.length === 1 ? "" : "s"}?`,
    text: "They are removed from disk permanently. This cannot be undone.",
    ok: "Delete",
  });
  if (!ok) return;
  let done = 0, fails = [];
  for (const it of picks) {
    try {
      await api("/api/fs/delete", { path: it.path });
      done++;
      state.media.sel.delete(it.path);
      state.media.items = state.media.items.filter(x => x.path !== it.path);
    } catch (e) { fails.push(it.name); }
  }
  renderMedia();
  toast(`Deleted ${done} file${done === 1 ? "" : "s"}` +
    (fails.length ? ` · ${fails.length} failed` : ""), fails.length > 0);
}

function renderMedia() {
  const items = mediaVisible();
  $("#mediaEmpty").hidden = items.length > 0;
  if (items.length) {
    $("#mediaWhere").textContent = items.length > 400
      ? `${items.length} media items in ${state.media.name} · showing first 400`
      : `${items.length} media items in ${state.media.name}`;
  }
  if (!items.length) {
    const label = { all: "photos, videos or audio", photo: "photos", video: "videos", audio: "audio" }[state.media.kind];
    if (state.media.name) {
      $("#mediaEmptyTitle").textContent = "No " + label + " in this scan";
      $("#mediaEmptyText").textContent = `${state.media.name} returned no ${label}. Pick another drive above and scan again.`;
    }
  }
  $("#mediaGrid").innerHTML = items.slice(0, 400).map((it, idx) => {
    const ext = (it.ext || "").toLowerCase();
    const kind = MEDIA_ICON(ext);
    let body;
    if (kind === "photo") {
      body = `<img class="m-art" src="${peerMediaUrl(it)}" alt="" loading="lazy">`;
    } else if (kind === "video") {
      body = `<div class="m-fallback">${svg("video", "i big")}</div><span class="m-play">${svg("play")}</span>`;
    } else {
      body = `<div class="m-fallback">${svg("audio", "i big")}</div>
        <img class="m-art" loading="lazy" src="${peerArtUrl(it)}" alt=""
             onerror="this.remove()">`;
    }
    const picked = !it.base && state.media.sel.has(it.path);
    const kindLabel = (kind === "photo" ? "Photo" : kind === "video" ? "Video" : "Audio") +
      (it.base ? " · " + (it.peer || "other PC") : "");
    return `<div class="m-tile${picked ? " picked" : ""}" data-idx="${idx}" data-media="${esc(it.path)}" data-ext="${esc(ext)}">
      ${body}${it.base ? "" : `<label class="m-check" title="Select"><input type="checkbox" data-mselect="${esc(it.path)}"${picked ? " checked" : ""}></label>`}
      <span class="m-kind">${esc(kindLabel)}</span>
      <span class="m-cap">${esc(it.name)}</span>
    </div>`;
  }).join("");
  mediaUpdateSel();
}
function MEDIA_ICON(ext) {
  if (KIND.img.has(ext)) return "photo";
  if (KIND.vid.has(ext)) return "video";
  return "audio";
}

async function scanAllMedia() {
  const sources = (state.status?.sources || []).filter(s => s.exists);
  if (!sources.length) { toast("Add a shared drive first", true); return; }
  if (state.media.busy) return;
  const token = ++state.media.token;
  state.media.busy = true;
  state.media.sel.clear();
  state.media.peer = null;
  $("#mediaGrid").innerHTML = "";
  $("#mediaGrid").classList.add("scanning");
  $("#mediaEmpty").hidden = true;
  const limit = state.mediaLimit || 400;
  const seen = new Set();
  const merged = [];
  let done = 0;
  const failed = [];
  for (const s of sources) {
    $("#mediaWhere").textContent = `Scanning ${s.name} … ${done}/${sources.length} drives · ${merged.length} items`;
    try {
      const d = await api(`/api/media?root=${enc(s.path)}&kind=all&limit=${limit}`);
      for (const it of d.items || []) {
        if (!seen.has(it.path)) { seen.add(it.path); merged.push(it); }
      }
    } catch (e) { failed.push(s.name); }
    done++;
    if (token !== state.media.token) { state.media.busy = false; return; }
  }
  const peers = mediaPeerHosts();
  const peerNames = [];
  for (const p of peers) {
    $("#mediaWhere").textContent = `Scanning ${p.name} … ${merged.length} items`;
    try {
      const r = await api(`/api/peer/media?host=${enc(p.host)}&kind=all&limit=${Math.min(limit, 200)}`);
      const name = r.host || p.name;
      for (const it of r.items || []) {
        const key = (r.base || "") + "|" + it.path;
        if (!seen.has(key)) {
          seen.add(key);
          merged.push({ ...it, peer: name, base: r.base || "", srcHost: p.host });
        }
      }
      peerNames.push(name);
    } catch (e) { failed.push(p.name); }
    if (token !== state.media.token) { state.media.busy = false; return; }
  }
  merged.sort((a, b) => (b.mtime || 0) - (a.mtime || 0));
  state.media.items = merged;
  state.media.root = "";
  state.media.name = "all drives" + (peerNames.length ? " + " + peerNames.join(", ") : "");
  state.media.busy = false;
  $("#mediaGrid").classList.remove("scanning");
  renderMedia();
  if (failed.length) toast("Could not scan: " + failed.join(", "), true);
}

function mediaPeerHosts() {
  const st = state.status || {};
  const self = String(st.host || "").toLowerCase();
  const out = [];
  const have = new Set();
  for (const d of st.devices || []) {
    if (String(d.name || "").toLowerCase() === self || !d.ip) continue;
    have.add(d.ip);
    out.push({ host: d.ip, name: d.name });
  }
  for (const h of (state.lan && state.lan.hosts) || []) {
    if (h.this || !h.ip || have.has(h.ip)) continue;
    if (!(h.ports || []).includes(8090)) continue;
    have.add(h.ip);
    out.push({ host: h.ip, name: h.hostname || h.ip });
  }
  return out;
}

async function deepScanMedia() {
  const remote = state.rail && state.rail.sel !== "local";
  const meta = mediaMeta();
  if (!remote && !meta.root) { toast("Add a shared drive first", true); return; }
  state.mediaLimit = 1500;
  toast("Deep scan running — this can take a while on big drives");
  await scanMedia(meta);
}

/* ---------------------------------------------------------------- player */
function openPlayer(path) {
  const items = mediaVisible();
  let idx = items.findIndex(x => x.path === path);
  if (idx < 0) return;
  state.player.items = items;
  state.player.idx = idx;
  showPlayerItem();
  const dlg = $("#playerDialog");
  if (!dlg.open) dlg.showModal();
}

function stopSlideshow() {
  if (state.player.timer) {
    clearInterval(state.player.timer);
    state.player.timer = null;
  }
  const btn = $("#mpPlay");
  if (btn) btn.innerHTML = `${svg("play")} Slideshow`;
}

function showPlayerItem(keepTimer = false) {
  const it = state.player.items[state.player.idx];
  if (!it) return;
  if (!keepTimer) stopSlideshow();
  const ext = (it.ext || "").toLowerCase();
  const kind = mediaKindOf(ext);
  const url = peerMediaUrl(it);
  $("#mpName").textContent = it.name;
  $("#mpMeta").textContent = `${kind || "file"} · ${fmtBytes(it.size)} · ${fmtDate(it.mtime)}` +
    (it.base ? ` · ${it.peer || "other PC"}` : "");
  $("#mpDownload").href = peerMediaUrl(it, false);
  const stage = $("#mpStage");
  if (kind === "photo") {
    stage.innerHTML = `<img src="${url}" alt="${esc(it.name)}">`;
  } else if (kind === "video") {
    stage.innerHTML = `<video src="${url}" controls autoplay playsinline preload="metadata"
      x-webkit-airplay="allow" x5-playsinline webkit-playsinline></video>`;
  } else {
    stage.innerHTML = `<div class="mp-audio">
      <img id="mpArt" src="${peerArtUrl(it)}" alt="" onerror="this.classList.add('hidden')">
      <audio src="${url}" controls autoplay preload="auto"></audio>
      <button class="btn small" id="mpArtFind">Cover missing? Choose one</button>
    </div>`;
    const find = $("#mpArtFind");
    if (find) find.addEventListener("click", () => openArtSearch());
  }
  $("#mpPos").textContent = `${state.player.idx + 1} / ${state.player.items.length}`;
  $("#mpPrev").disabled = state.player.items.length < 2;
  $("#mpNext").disabled = state.player.items.length < 2;
  $("#mpPlay").disabled = kind !== "photo";
  const base = it.name.replace(/\.[^.]+$/, "");
  state.player.query = base;
  setArtSearchQuery(base);
  if (it.base) return;
  api("/api/art?meta=1&path=" + enc(it.path)).then(m => {
    const q = m.query || [m.artist, m.album || m.title].filter(Boolean).join(" ") || base;
    state.player.query = q;
    setArtSearchQuery(q);
  }).catch(() => {});
}

function setArtSearchQuery(q) {
  $("#mpArtSearch").href = "https://www.google.com/search?tbm=isch&q=" +
    enc((q || $("#mpName").textContent) + " album cover");
}

function openArtSearch() {
  const it = state.player.items[state.player.idx];
  if (!it) return;
  const dlg = $("#coverDialog");
  const fallback = it.name.replace(/\.[^.]+$/, "");
  $("#coverQuery").value = state.player.query || fallback;
  $("#coverResults").innerHTML = "";
  $("#coverUrl").value = "";
  $("#coverHint").textContent = "Click a cover to save it in this PC's cover cache.";
  dlg.showModal();
  coverSearch();
}

function cleanSearchWords(q) {
  return (q || "")
    .replace(/[_.\-]+/g, " ")
    .replace(/\b(full|complete|audio|video|song|lyrics|mp3|flac|1080p|720p|hd)\b/gi, " ")
    .replace(/\s+/g, " ")
    .trim();
}

async function coverSearch() {
  const q = ($("#coverQuery").value || "").trim();
  if (!q) return;
  $("#coverHint").textContent = "Searching…";
  $("#coverResults").innerHTML = "";
  try {
    let res = (await api("/api/art/search?q=" + enc(q))).results || [];
    if (!res.length) {
      const alt = cleanSearchWords(q);
      if (alt && alt !== q) {
        $("#coverHint").textContent = `Nothing for “${q}” — trying “${alt}”…`;
        res = (await api("/api/art/search?q=" + enc(alt))).results || [];
        if (res.length) $("#coverQuery").value = alt;
      }
    }
    $("#coverHint").textContent = res.length
      ? "Click a cover to save it in this PC's cover cache."
      : "Nothing found — try different words, or paste an image link below.";
    $("#coverResults").innerHTML = res.map(c =>
      `<button class="cover-pick" data-cover-url="${esc(c.url)}" title="${esc((c.artist ? c.artist + " — " : "") + c.title)}">
        <img src="${esc(c.url)}" alt="" loading="lazy">
        <span>${esc(c.title || c.artist)}</span>
        <i>${esc(c.artist)}</i>
      </button>`).join("");
  } catch (e) {
    $("#coverHint").textContent = e.message;
  }
}

async function saveCover(url) {
  const it = state.player.items[state.player.idx];
  if (!it || !url) return;
  $("#coverHint").textContent = "Saving cover…";
  try {
    const peer = it.base ? peerItemHost(it) : "";
    await api("/api/art/set", { path: it.path, url, peer });
    const dlg = $("#coverDialog");
    if (dlg.open) dlg.close();
    toast("Cover saved in data\\artcache");
    state.artV = Date.now();
    const art = $("#mpArt");
    if (art) {
      art.classList.remove("hidden");
      art.src = peerArtUrl(it);
    }
    renderMedia();
  } catch (e) {
    $("#coverHint").textContent = e.message;
    toast(e.message, true);
  }
}

function playerStep(delta) {
  if (!state.player.items.length) return;
  state.player.idx = (state.player.idx + delta + state.player.items.length) % state.player.items.length;
  showPlayerItem();
}

function toggleSlideshow() {
  if (state.player.timer) { stopSlideshow(); return; }
  const it = state.player.items[state.player.idx];
  if (!it || mediaKindOf((it.ext || "").toLowerCase()) !== "photo") return;
  state.player.timer = setInterval(() => {
    const cur = state.player.items[state.player.idx];
    if (!cur || mediaKindOf((cur.ext || "").toLowerCase()) !== "photo") return stopSlideshow();
    state.player.idx = (state.player.idx + 1) % state.player.items.length;
    showPlayerItem(true);
  }, 5000);
  $("#mpPlay").innerHTML = `${svg("x")} Stop`;
}

/* ---------------------------------------------------------------- dlna */
function renderDlna(st) {
  const badge = $("#dlnaBadge");
  if (!badge) return;
  const d = (st && st.dlna) || {};
  badge.textContent = d.enabled ? "Running" : "Off";
  badge.className = "badge" + (d.enabled ? " good" : "");
  const toggle = $("#dlnaToggle");
  if (toggle) toggle.textContent = d.enabled ? "Disable" : "Enable";
  const hint = $("#dlnaHint");
  if (hint) {
    hint.textContent = d.enabled
      ? `On your TV open Sources / Media servers → “${d.name || "HomeNAS"}”. Works with Samsung & LG TVs, Android TV, PS5/Xbox and VLC (${d.host || location.hostname}:${d.port || location.port}).`
      : "Turn the media server on so TVs and consoles on this Wi-Fi can browse Photos, Music and Videos straight from your drives.";
  }
  const note = $("#dlnaNote");
  if (note) note.textContent = d.ssdp ? "" : (d.error ? "SSDP: " + d.error : "");
}

async function toggleDlna() {
  const on = !!(state.status && state.status.dlna && state.status.dlna.enabled);
  try {
    const r = await api("/api/dlna", { enabled: !on });
    if (state.status) state.status.dlna = r;
    renderDlna(state.status);
    toast(r.enabled ? "DLNA media server enabled" : "DLNA media server disabled");
  } catch (e) { toast(e.message, true); }
}

/* ---------------------------------------------------------------- lan scanner */
const LAN_KIND = { printer: "printer", pc: "desktop", nas: "hdd", file: "folder", gateway: "cloud", device: "phone", camera: "camera" };
function sameMac(a, b) {
  return String(a || "").replace(/[^0-9a-f]/gi, "").toUpperCase() ===
         String(b || "").replace(/[^0-9a-f]/gi, "").toUpperCase();
}

async function scanLan(force = false) {
  if (state.lanBusy) return;
  state.lanBusy = true;
  const btn = $("#lanScanBtn");
  if (btn) btn.disabled = true;
  const hint = $("#lanHint");
  if (hint) hint.textContent = "Scanning the LAN… ARP sweep + service ports (a few seconds).";
  const list = $("#lanList");
  if (list) list.innerHTML = `<p class="fine">Scanning…</p>`;
  try {
    state.lan = await api("/api/lan/scan" + (force ? "?force=1" : ""));
    renderLan();
  } catch (e) {
    if (list) list.innerHTML = `<p class="fine error">${esc(e.message)}</p>`;
    toast(e.message, true);
  } finally {
    state.lanBusy = false;
    if (btn) btn.disabled = false;
  }
}

// Some panels (Twin, peer pickers) need the LAN scan, but it is normally only
// triggered by the Devices page. Without it they see just this PC.
async function ensureLan() {
  const stale = !state.lan || (Date.now() / 1000 - (state.lan.scanned || 0) > 60);
  if (!stale || state.lanBusy) return;
  await scanLan();
}

function twinRefreshHosts() {
  twinFillHosts();
  const t = state.twin;
  if (!t.ready) return;
  const other = peerMachines().find(m => m.value !== t.l.host);
  if (t.r.host === t.l.host && other) {
    t.r.host = other.value;
    const sel = $("#cmdHostR");
    if (sel) sel.value = other.value;
    twinLoad("r");
  }
}

function renderLan() {
  const d = state.lan;
  if (!d) return;
  const wol = state.status ? (state.status.devices || []).filter(x => x.mac) : [];
  const rows = d.hosts.map(h => {
    const match = wol.find(w => sameMac(w.mac, h.mac));
    const web = h.ports.includes(631) || h.ports.includes(80) || h.ports.includes(443) || h.ports.includes(8090);
    const make = (h.vendor || "").trim();
    const camBrand = (h.camera && h.camera.brand) || "";
    const kindLabel = make || camBrand || h.kind;
    const isCam = h.kind === "camera" && !h.this;
    return `<div class="lan-row${h.paired ? " is-paired" : ""}${h.away ? " is-away" : ""}">
      <span class="dot${h.away ? "" : " on"}"></span>
      <span class="lan-name"><b>${esc(h.hostname || h.name)}${h.paired ? ` <span class="pair-tag">paired${h.away ? " · offline" : ""}</span>` : ""}${h.camera && h.camera.brand ? ` <span class="pair-tag">${esc(h.camera.brand)}</span>` : ""}</b><i>${esc(h.ip)}${h.mac ? " · " + esc(h.mac) : ""}</i></span>
      <span class="lan-kind" title="${esc((make ? make + " · " : "") + h.kind)}">${svg(LAN_KIND[h.kind] || "phone")}<span class="lan-make">${esc(kindLabel)}</span></span>
      <span class="lan-ports">${h.ports.length ? h.ports.join(" · ") : "—"}</span>
      <span class="lan-act">
        ${h.this ? `<span class="fine">this PC</span>` : `
          ${match ? `<button class="btn small" data-wake="${esc(match.name)}">${svg("power")} Wake</button>` : ""}
          ${isCam ? `<button class="btn small btn-primary" data-cam-add-host="${esc(h.ip)}" title="Add this camera in the Cameras tab">${svg("camera")} Cameras</button>` : ""}
          ${web ? `<a class="btn small" href="http://${esc(h.ip)}${h.ports.includes(631) && !h.ports.includes(80) ? ":631" : ""}" target="_blank" rel="noopener">Open</a>` : ""}
          <button class="btn small" data-copyip="${esc(h.ip)}">Copy IP</button>`}
      </span>
    </div>`;
  }).join("");
  $("#lanList").innerHTML = rows || `<p class="fine">No devices answered. Check the Wi-Fi / LAN, then scan again.</p>`;
  $("#lanHint").textContent = `Subnet ${d.subnet || "—"} · ${d.hosts.length} device(s)${(d.offline || []).length ? ` · ${d.offline.length} offline` : ""} · scanned ${new Date(d.scanned * 1000).toLocaleTimeString()}`;
  if (state.status) renderPeer(state.status);
  if (state.status) renderDevices(state.status);
  if (state.status) renderMachines(state.status);
  renderFoundCameras();
}

/* ---------------------------------------------------------------- tailscale */
async function loadTailscale(force = false) {
  const box = $("#tailscaleBox");
  if (!box) return;
  if (force) box.innerHTML = `<p class="fine">Checking Tailscale…</p>`;
  try {
    state.tailscale = await api("/api/tailscale" + (force ? "?force=1" : ""));
    renderTailscale();
  } catch (e) {
    box.innerHTML = `<p class="fine error">${esc(e.message)}</p>`;
  }
}

function renderTailscale() {
  const box = $("#tailscaleBox");
  if (!box) return;
  const t = state.tailscale || {};
  const getBtn = `<a class="btn btn-primary small" href="${esc(t.installUrl || "https://tailscale.com/download")}" target="_blank" rel="noopener">Get Tailscale</a>`;
  if (!t.installed && !t.ip) {
    box.innerHTML = `<div class="mini-actions">
        ${getBtn}
        <span class="fine">Install on this PC, sign in, then install the Tailscale app on your phone.</span>
      </div>`;
    return;
  }
  if (!t.running || !t.ip) {
    const why = t.backend === "NeedsLogin"
      ? "Tailscale is installed but needs you to sign in."
      : t.backend === "Stopped" || t.backend === ""
        ? "Tailscale is installed but not connected."
        : `Tailscale state: ${esc(t.backend || "unknown")}.`;
    box.innerHTML = `<p class="fine">${why} Open Tailscale on this PC, sign in, then press Check again.</p>
      <div class="mini-actions">
        <a class="btn small" href="https://login.tailscale.com/admin/machines" target="_blank" rel="noopener">Tailscale admin</a>
        <button class="btn small" data-ts-refresh>Check again</button>
      </div>`;
    return;
  }
  box.innerHTML = `<div class="dev-top" style="margin-bottom:8px">
      <span class="dev-name"><svg class="i"><use href="#i-cloud"/></svg><b>Connected</b></span>
      <span class="state on">tailnet</span>
    </div>
    <div class="ts-addr">${esc(t.url)}</div>
    ${t.dns ? `<span class="dev-meta">MagicDNS · <span>${esc(t.dns)}</span></span>` : ""}
    ${t.host || t.version ? `<p class="fine" style="margin-top:6px">${esc(t.host || "this PC")}${t.version ? " · Tailscale " + esc(t.version) : ""}</p>` : ""}
    <div class="mini-actions" style="margin-top:10px">
      <button class="btn btn-primary small" data-ts-copy>Copy link</button>
      <a class="btn small" href="${esc(t.url)}" target="_blank" rel="noopener">Open</a>
      <a class="btn small" href="https://login.tailscale.com/admin/machines" target="_blank" rel="noopener">Admin</a>
      <button class="btn small" data-ts-refresh>Check again</button>
    </div>
    <div class="qr-frame" id="tsQr" style="width:150px;height:150px;margin-top:12px"><span class="fine">Generating QR…</span></div>
    <p class="fine">Install the Tailscale app on your phone and sign in to the same tailnet — this link then works on mobile data.</p>`;
  drawQrInto("#tsQr", t.url);
}

/* ---------------------------------------------------------------- printers */
async function loadPrinters(force = false) {
  if (state.printersBusy) return;
  state.printersBusy = true;
  const btn = $("#printerScanBtn");
  const box = $("#printerCards");
  if (btn) btn.disabled = true;
  if (box) box.innerHTML = `<p class="fine">Looking for network printers…</p>`;
  try {
    state.printers = await api("/api/printers" + (force ? "?force=1" : ""));
    if (state.view === "devices" && state.status) renderDevices(state.status);
    else renderPrinters();
  } catch (e) {
    if (box) box.innerHTML = `<p class="fine error">${esc(e.message)}</p>`;
    toast(e.message, true);
  } finally {
    state.printersBusy = false;
    if (btn) btn.disabled = false;
  }
}

function renderPrinters() {
  const box = $("#printerCards");
  if (!box) return;
  const list = (state.printers && state.printers.printers) || [];
  if (!list.length) {
    box.innerHTML = `<article class="dev-card"><div class="dev-top"><span class="dev-name">${svg("printer")}<b>No printer found yet</b></span></div>
      <span class="dev-meta">Look for “Brother DCP-T820DW” with IPP on port 631. Press “Find printers”, or open this page while the printer is awake.</span></article>`;
    return;
  }
  box.innerHTML = list.map(p => `
    <article class="dev-card">
      <div class="dev-top">
        <span class="dev-name">${svg("printer")}<b>${esc(p.model || p.name)}</b></span>
        <span class="state ${p.asleep ? "off" : (p.state === "idle" || p.state === "ready" ? "on" : "off")}">${esc(p.asleep ? "Asleep" : p.state)}</span>
      </div>
      <span class="dev-meta">${esc(p.ip)}${p.mac ? " · " + esc(p.mac) : ""}${p.ipp ? " · IPP" : ""}${p.raw ? " · RAW 9100" : ""}${p.reasons ? " · " + esc(p.reasons) : ""}</span>
      <div class="dev-actions">
        ${p.mac
          ? `<button class="btn small" data-wake-mac="${esc(p.mac)}" title="Send a magic packet to this printer">${svg("power")} Wake</button>`
          : `<button class="btn small" disabled title="No MAC address known for this printer">${svg("power")} Wake</button>`}
        <a class="btn small" href="${esc(p.web)}" target="_blank" rel="noopener">Web admin</a>
        <button class="btn small btn-primary" data-print="${esc(p.model || p.name)}" data-printip="${esc(p.ip)}">Test page</button>
        <button class="btn small" data-copyip="${esc(p.ip)}">Copy IP</button>
      </div>
    </article>`).join("");
}

function testPrint(name) {
  askConfirm({
    title: "Send a test page?",
    text: `The hub PC will print a short test page on “${name}”. Make sure paper is loaded.`,
    ok: "Print", danger: false,
  }).then(ok => {
    if (!ok) return;
    toast("Sending test page…");
    api("/api/printer/test", { name }).then(r => {
      toast(r.message || "Test page sent");
    }).catch(e => toast(e.message, true));
  });
}

async function scanPage() {
  const btn = $("#scanPageBtn");
  btn.disabled = true;
  $("#scanStatus").textContent = "Scanning — put the page on the glass…";
  $("#scanResult").innerHTML = "";
  try {
    const r = await api("/api/scanner/scan", {});
    $("#scanStatus").textContent = `${r.name} · ${fmtBytes(r.size)}`;
    $("#scanResult").innerHTML = `<img src="${fileUrl(r.path)}" alt="Scanned page">
      <div class="fine">${esc(r.dir)}</div>`;
    toast("Page scanned into HomeNAS Scans");
  } catch (e) {
    $("#scanStatus").textContent = "";
    $("#scanResult").innerHTML = `<p class="fine error">${esc(e.message)}</p>`;
    toast(e.message, true);
  } finally {
    btn.disabled = false;
  }
}

/* ---------------------------------------------------------------- tools */
async function loadSysinfo(force = false) {
  if (state.sysinfoBusy) return;
  state.sysinfoBusy = true;
  try {
    state.sysinfo = await api("/api/sysinfo" + (force ? "?force=1" : ""));
    renderSysinfo();
  } catch (e) {
    $("#winHealth").innerHTML = `<p class="fine error">${esc(e.message)}</p>`;
  } finally {
    state.sysinfoBusy = false;
  }
}

function renderSysinfo() {
  const s = state.sysinfo;
  if (!s) return;
  if (s.ok === false) {
    $("#diskHealth").innerHTML = `<p class="fine error">${esc(s.error || "Windows status unavailable")}</p>`;
    $("#winHealth").innerHTML = "";
    $("#winBadge").textContent = "—";
    return;
  }
  const disks = s.disks || [];
  const vols = s.volumes || [];
  $("#diskHealth").innerHTML = disks.map(d => {
    const gb = d.size ? (d.size / 1073741824).toFixed(1) + " GB" : "";
    const ok = String(d.health).toLowerCase() === "healthy";
    return `<div class="kv-row"><span class="dot ${ok ? "on" : ""}"></span>
      <span class="kv-name"><b>${esc(d.name || "Disk")}</b><i>${esc(d.media || "")} ${gb} · ${esc(d.status || "")}</i></span>
      <span class="badge ${ok ? "good" : ""}">${esc(d.health || "?")}</span></div>`;
  }).join("") || `<p class="fine">No physical disks reported.</p>`;
  $("#diskHealth").innerHTML += vols.map(v => `
    <div class="kv-row"><span class="dot ${String(v.health).toLowerCase() === "healthy" ? "on" : ""}"></span>
      <span class="kv-name"><b>${esc(v.letter)}: ${esc(v.label || v.fs || "volume")}</b>
        <i>${fmtBytes(v.free)} free of ${fmtBytes(v.size)}</i></span>
      <span class="badge">${esc(v.fs || "")}</span></div>`).join("");
  $("#diskNote").textContent = new Date((s.scanned || 0) * 1000).toLocaleTimeString();

  const def = s.defender;
  const errs = s.deviceErrors || [];
  const rows = [];
  if (def) {
    rows.push(`<div class="kv-row"><span class="dot ${def.rt ? "on" : ""}"></span>
      <span class="kv-name"><b>Defender</b><i>Real-time ${def.rt ? "on" : "off"} · signatures ${esc(String(def.sig || "—").slice(0, 16))}</i></span>
      <span class="badge ${def.av ? "good" : ""}">${def.av ? "On" : "Off"}</span></div>`);
  }
  rows.push(`<div class="kv-row"><span class="dot ${s.pendingReboot ? "" : "on"}"></span>
    <span class="kv-name"><b>Pending reboot</b><i>${s.pendingReboot ? "Restart to finish updates / repairs" : "Nothing waiting"}</i></span>
    <span class="badge ${s.pendingReboot ? "" : "good"}">${s.pendingReboot ? "Yes" : "No"}</span></div>`);
  (s.bitlocker || []).forEach(b => rows.push(`<div class="kv-row"><span class="dot on"></span>
    <span class="kv-name"><b>${esc(b.mount || "Drive")}</b><i>BitLocker</i></span>
    <span class="badge">${esc(b.status || "")}</span></div>`));
  rows.push(`<div class="kv-row"><span class="dot ${errs.length ? "" : "on"}"></span>
    <span class="kv-name"><b>Device errors</b><i>${errs.length ? esc(errs.join(", ")) : "No devices in error state"}</i></span>
    <span class="badge ${errs.length ? "" : "good"}">${errs.length}</span></div>`);
  $("#winHealth").innerHTML = rows.join("");
  const bad = errs.length || s.pendingReboot;
  const badge = $("#winBadge");
  badge.textContent = bad ? "Needs attention" : "Healthy";
  badge.className = "badge" + (bad ? "" : " good");
}

async function runSpeedTest() {
  const out = $("#speedResult");
  out.textContent = "Downloading 8 MB…";
  const started = performance.now();
  try {
    const r = await fetch("/api/speedtest?kb=8192", { cache: "no-store" });
    const buf = await r.arrayBuffer();
    const secs = (performance.now() - started) / 1000;
    const mbps = (buf.byteLength * 8 / 1e6) / secs;
    out.textContent = `${mbps.toFixed(0)} Mbps · 8 MB in ${secs.toFixed(1)} s`;
  } catch (e) {
    out.textContent = "Speed test failed: " + e.message;
  }
}

/* ---------------------------------------------------------------- install */
function drawQrInto(sel, url) {
  const box = $(sel);
  if (!box) return;
  if (typeof qrcode !== "function") {
    box.innerHTML = `<p class="fine">QR unavailable — open <code>${esc(url)}</code></p>`;
    return;
  }
  const qr = qrcode(0, "M");
  qr.addData(url);
  qr.make();
  box.innerHTML = qr.createSvgTag({ cellSize: 5, margin: 3, scalable: true });
}

function initInstall(st) {
  const host = (["localhost", "127.0.0.1", "[::1]"].includes(location.hostname) && st && st.ip)
    ? st.ip : location.hostname;
  const url = `${location.protocol}//${host}${location.port ? ":" + location.port : ""}/`;
  const u = $("#installUrl");
  if (u) u.textContent = url;
  drawQrInto("#installQr", url);
  if (!$("#autoBadge").dataset.loaded) loadAutostart();
  checkUpdate();
}

const UPDATE_HIDE = "hn.update.hide";

function updateBusy(d) {
  const a = (d && d.auto) || {};
  return ["downloading", "extracting", "restarting"].indexOf(a.phase) >= 0;
}

function scheduleUpdateRecheck() {
  if (state._updateTimer || (state._updateTries || 0) >= 40) return;
  state._updateTries = (state._updateTries || 0) + 1;
  state._updateTimer = setTimeout(() => { state._updateTimer = null; checkUpdate(false); }, 3000);
}

async function checkUpdate(force = false) {
  let d;
  try {
    d = await api("/api/update" + (force ? "?force=1" : ""));
  } catch (e) {
    scheduleUpdateRecheck();
    return;
  }
  state.update = d;
  const ver = "v" + d.current;
  const git = d.git || {};
  const auto = d.auto || {};
  const busy = updateBusy(d);
  if (busy) scheduleUpdateRecheck();
  else state._updateTries = 0;
  if ($("#brandVer")) $("#brandVer").textContent = ver;
  if ($("#verBadge")) $("#verBadge").textContent = ver;
  if ($("#verLine")) $("#verLine").textContent = `This PC runs HomeNAS ${ver}.`;
  const chkAuto = $("#autoUpdateChk");
  if (chkAuto) chkAuto.checked = auto.enabled !== false;
  const banner = $("#updateBanner");
  const canGit = !!(d.update && git.available);
  if ($("#updateNowBtn")) {
    $("#updateNowBtn").hidden = !canGit;
    $("#updateNowBtn").disabled = busy;
    $("#updateNowBtn").textContent = busy ? "Updating…" : "Update now";
  }
  if ($("#getUpdateBtn")) {
    $("#getUpdateBtn").hidden = !d.update || !d.zip || canGit;
    if (d.zip) $("#getUpdateBtn").href = d.zip;
  }
  const buildLabel = git.available
    ? `GitHub main ${git.short || ""}${git.message ? " (“" + git.message + "”)" : ""}`
    : "";
  if ($("#verHint")) {
    let hint;
    if (busy) {
      hint = `${auto.message || "Updating…"} The hub restarts itself in a moment; this page reloads when the new version is up.`;
    } else if (canGit) {
      hint = (git.version && git.version !== d.current)
        ? `Newer build v${git.version} is on ${buildLabel}. Click Update now — HomeNAS downloads it, swaps the code (config, data, Shares and devices.ini stay) and restarts itself.`
        : `A newer build is on ${buildLabel} (still version ${ver}). Click Update now — HomeNAS downloads it, swaps the code and restarts itself.`;
    } else if (d.update) {
      hint = `Newer build v${d.latest} found on ${d.source}. Download the ZIP, extract it over this folder (keep config and data), then restart HomeNAS.`;
    } else if (auto.lastResult === "error" || auto.lastResult === "rolled-back") {
      hint = `Auto-update problem: ${auto.error || "the update did not finish"}. This PC keeps running ${ver}; the next check will try again.`;
    } else if (auto.lastResult === "applied" && auto.short) {
      hint = `Up to date — this PC runs ${ver}, updated automatically from GitHub main (${auto.short}).`;
    } else {
      hint = `Up to date — this PC runs ${ver}${git.short ? " (GitHub main " + git.short + ")" : ""}. Auto-update checks GitHub every 6 hours.`;
    }
    $("#verHint").textContent = hint;
  }
  if (!banner) return;
  if (busy) banner.dataset.updating = "1";
  else delete banner.dataset.updating;
  const muteKey = d.key || d.latest;
  const muted = localStorage.getItem(UPDATE_HIDE) === muteKey;
  if (d.update && !muted) {
    const title = (git.version && git.version !== d.current) ? `HomeNAS v${git.version}` : "A newer HomeNAS build";
    $("#updateText").textContent = canGit
      ? `${title} is on GitHub main (${git.short || "main"}) — this copy runs ${ver}. Update now downloads it and restarts HomeNAS; config, data and Shares stay.`
      : `HomeNAS v${d.latest} is available from ${d.source} — this copy runs ${ver}. Download the ZIP, extract it over this folder (keep config and data), then restart.`;
    const link = $("#updateGet");
    if (link) {
      if (canGit) {
        link.innerHTML = `<svg class="i"><use href="#i-refresh"/></svg> Update now`;
        link.href = "#";
        link.dataset.mode = "auto";
        link.removeAttribute("target");
      } else {
        link.innerHTML = `<svg class="i"><use href="#i-download"/></svg> Download update`;
        link.href = d.zip || (d.url || "#");
        link.dataset.mode = "";
        link.setAttribute("target", "_blank");
        link.setAttribute("rel", "noopener");
      }
    }
    banner.hidden = false;
  } else if (busy) {
    $("#updateText").textContent = `${auto.message || "Updating…"} — this page reloads when the new version is up.`;
    banner.hidden = false;
  } else {
    banner.hidden = true;
  }
}

function watchHubRestart(startPid) {
  let sawDown = false;
  const t0 = Date.now();
  const timer = setInterval(async () => {
    if (Date.now() - t0 > 8 * 60 * 1000) { clearInterval(timer); return; }
    try {
      const r = await fetch("/api/status", { cache: "no-store" });
      const st = await r.json();
      if (st && st.ok && (sawDown || (startPid && st.hubPid && st.hubPid !== startPid))) {
        clearInterval(timer);
        location.reload();
      }
    } catch (e) {
      sawDown = true;
    }
  }, 2000);
}

async function updateNow() {
  if (state.updateBusy) return;
  state.updateBusy = true;
  const btn = $("#updateNowBtn");
  if (btn) { btn.disabled = true; btn.textContent = "Updating…"; }
  toast("Updating from GitHub — the hub restarts in a moment…");
  try {
    const r = await api("/api/update/apply", {});
    if (r.upToDate) {
      state.updateBusy = false;
      toast(r.message || "Already on the live version");
      checkUpdate(true);
      return;
    }
    const banner = $("#updateBanner");
    if (banner) {
      banner.hidden = false;
      $("#updateText").textContent = "Updating from GitHub — downloading the new build. The hub restarts in a moment; this page reloads when the new version is up.";
    }
    const cur = state.status || {};
    watchHubRestart(cur.hubPid || 0);
    setTimeout(() => { state.updateBusy = false; checkUpdate(true); }, 10000);
  } catch (e) {
    state.updateBusy = false;
    if (btn) { btn.disabled = false; btn.textContent = "Update now"; }
    toast(e.message || "Update failed", true);
  }
}

async function loadAutostart() {
  const badge = $("#autoBadge");
  try {
    const a = await api("/api/autostart");
    state.autostart = a;
    badge.dataset.loaded = "1";
    badge.textContent = a.enabled ? "On" : "Off";
    badge.className = "badge" + (a.enabled ? " good" : "");
    $("#autoHint").textContent = a.method + (a.enabled
      ? " — the hub starts automatically at sign-in / boot."
      : " — turn it on so the hub is reachable after a reboot (Wake-on-LAN friendly).");
    $("#autoPath").textContent = a.path || "";
    $("#autoStartBtn").textContent = a.enabled ? "Disable auto-start" : "Enable auto-start";
  } catch (e) {
    badge.textContent = "?";
  }
}

async function toggleAutostart() {
  const on = !!(state.autostart && state.autostart.enabled);
  try {
    const r = await api("/api/autostart", { enabled: !on });
    state.autostart = r;
    $("#autoBadge").textContent = r.enabled ? "On" : "Off";
    $("#autoBadge").className = "badge" + (r.enabled ? " good" : "");
    $("#autoStartBtn").textContent = r.enabled ? "Disable auto-start" : "Enable auto-start";
    $("#autoHint").textContent = r.method + (r.enabled ? " — starts automatically." : " — disabled.");
    $("#autoPath").textContent = r.path || "";
    toast(r.enabled ? "Auto-start enabled" : "Auto-start disabled");
  } catch (e) { toast(e.message, true); }
}

/* ---------------------------------------------------------------- drives */
function renderPhoneRail(st) {
  const card = $("#phoneRailCard");
  if (!card) return;
  const phones = (st.phones || []).filter(p => (p.roots || []).length);
  card.hidden = !phones.length;
  if (!phones.length) return;
  $("#phoneRailList").innerHTML = phones.flatMap(p =>
    p.roots.map((rootName, i) =>
      `<button class="drive" data-phoneopen="phone://${esc(p.ip)}/${i}"${p.online ? "" : ' style="opacity:.55"'} title="${p.online ? "Open this phone folder (read-only except uploads)" : "Open the HomeNAS app on the phone to reconnect"}">
        <span class="d-icon">${svg("phone")}</span>
        <span class="d-text"><b>${esc(p.name)}</b><i>${esc(rootName)} · ${p.online ? "shared · read-only" : "off — open the app"}</i></span>
      </button>`)).join("");
}

function renderDrivesView(st) {
  if (state.rail.sel !== "local") {
    renderPeerDrives(st);
    return;
  }
  const sources = st.sources || [];
  const cards = (st.disks || []).map(d => {
    const root = /^[A-Za-z]:$/.test(d.name) ? d.name + "\\" : d.name;
    const src = sources.find(s => norm(s.path) === norm(root.replace(/\\$/, "")));
    const used = d.total ? 100 - Math.round(100 * d.free / d.total) : 0;
    const kind = (d.type || "disk").toLowerCase();
    const empty = !d.total;
    const fallback = kind === "dvd" ? "DVD drive" : kind === "usb" ? "USB drive" : "Local Disk";
    const label = d.label || fallback;
    return `<article class="d-card ${src ? "" : "unshared"}" ${src && !empty ? `data-card-open="${esc(src.path)}"` : ""}>
      <div class="dc-top">
        <span class="dc-name">${svg("hdd")}<b>${esc(label)} (${esc(d.name)})</b></span>
        <span class="dc-fs">${esc(kind.toUpperCase())}</span>
      </div>
      <span class="dc-path">${esc(root)}</span>
      <div class="dc-bar"><i class="${used >= 90 ? "hot" : ""}" style="width:${used}%"></i></div>
      <div class="dc-fine">${empty
        ? `<span>No disc inserted</span><span>Insert media, then rescan</span>`
        : `<span>${fmtBytes(d.free)} free</span><span>${fmtBytes(d.total)} total · ${used}% used</span>`}</div>
      <div class="dc-actions">
        ${empty
          ? `<button class="btn small" disabled>No disc</button>`
          : src
            ? `<button class="btn small btn-primary" data-browse="${esc(src.path)}">Browse</button>`
            : `<button class="btn small" data-addsource="${esc(root)}" data-addname="${esc(label + " (" + d.name + ")")}">${svg("plus")} Share this drive</button>`}
      </div>
    </article>`;
  });
  $("#driveCards").innerHTML = cards.join("") ||
    `<p class="fine">No physical drives were detected. Use “Add folder” to share any directory.</p>`;

  const driveRows = sources.map(s =>
    `<div class="source-row${s.exists ? "" : " off"}">
      <span class="d-icon">${svg("folder")}</span>
      <span class="sr-text"><b>${esc(srcLabel(s))}</b><i>${s.exists ? esc(s.path) + " · " + fmtBytes(s.free) + " free" : esc(s.path) + " · not connected"}</i></span>
      <span style="display:flex;gap:4px">
        <button class="icon-btn small" data-browse="${esc(s.path)}" title="${s.exists ? "Open" : "Not connected"}">${svg("chev-r")}</button>
        <button class="icon-btn small danger" data-removesource="${esc(s.path)}" title="Remove">${svg("x")}</button>
      </span>
    </div>`).join("");
  const phoneRows = (st.phones || []).flatMap(p =>
    (p.roots || []).map((rootName, i) =>
      `<div class="source-row${p.online ? "" : " off"}" data-phoneopen="phone://${esc(p.ip)}/${i}" title="${p.online ? "Open this phone folder (read-only except uploads)" : "Open the HomeNAS app on the phone to reconnect"}">
        <span class="d-icon">${svg("phone")}</span>
        <span class="sr-text"><b>Phone: ${esc(p.name)}</b><i>${esc(rootName)} · ${p.online ? "shared · read-only" : "off — open the app"}</i></span>
        <span style="display:flex;gap:4px">
          <button class="icon-btn small" title="Open">${svg("chev-r")}</button>
        </span>
      </div>`)).join("");
  $("#sourceList").innerHTML = driveRows + phoneRows ||
    `<p class="fine">No shared folders yet. Add one above.</p>`;

  if (state.cloudProviders) renderCloud(st);
  else loadCloud(st);
}

function renderPeerDrives(st) {
  const r = state.rail;
  if (r.busy) {
    $("#driveCards").innerHTML = `<p class="fine">Reading shared folders from ${esc(r.name || r.host)}…</p>`;
    $("#sourceList").innerHTML = "";
    return;
  }
  if (r.error) {
    $("#driveCards").innerHTML = `<p class="fine error">${esc(r.name || r.host)}: ${esc(r.error)}</p>`;
    $("#sourceList").innerHTML = "";
    return;
  }
  const roots = r.roots || [];
  $("#driveCards").innerHTML = roots.map(s => {
    const used = s.total ? 100 - Math.round(100 * s.free / s.total) : 0;
    return `<article class="d-card" data-peeropen="${esc(r.host)}|${esc(s.path)}">
      <div class="dc-top">
        <span class="dc-name">${svg("folder")}<b>${esc(s.name)}</b></span>
        <span class="dc-fs">${esc(r.name || r.host)}</span>
      </div>
      <span class="dc-path">${esc(s.path)}</span>
      ${s.total ? `<div class="dc-bar"><i class="${used >= 90 ? "hot" : ""}" style="width:${used}%"></i></div>
      <div class="dc-fine"><span>${fmtBytes(s.free)} free</span><span>${fmtBytes(s.total)} total · ${used}% used</span></div>`
        : `<div class="dc-fine"><span>${esc(s.path)}</span><span>on ${esc(r.name || r.host)}</span></div>`}
      <div class="dc-actions">
        <button class="btn small btn-primary" data-peeropen="${esc(r.host)}|${esc(s.path)}">Browse</button>
        <button class="btn small" data-peermedia="${esc(r.host)}|${esc(s.path)}|${esc(s.name)}">Media</button>
      </div>
    </article>`;
  }).join("") || `<p class="fine">${esc(r.name || r.host)} shares no folders yet. Add them on that PC's Drives tab.</p>`;

  $("#sourceList").innerHTML = roots.map(s =>
    `<div class="source-row">
      <span class="d-icon">${svg("folder")}</span>
      <span class="sr-text"><b>${esc(s.name)}</b><i>${esc(s.path)} · on ${esc(r.name || r.host)}</i></span>
      <span style="display:flex;gap:4px">
        <button class="icon-btn small" data-peeropen="${esc(r.host)}|${esc(s.path)}" title="Open">${svg("chev-r")}</button>
      </span>
    </div>`).join("") || `<p class="fine">No folders on ${esc(r.name || r.host)}.</p>`;
}

async function loadCloud(st) {
  if (state.cloudLoading) return;
  state.cloudLoading = true;
  try {
    const data = await api("/api/cloud");
    state.cloudProviders = data.providers || [];
    renderCloud(st || state.status);
  } catch (e) {
    $("#cloudList").innerHTML = `<p class="fine">Could not check for cloud apps. Is the hub restarted after upgrading?</p>`;
  } finally {
    state.cloudLoading = false;
  }
}

function renderCloud(st) {
  const provs = state.cloudProviders || [];
  if (!provs.length) return;
  const sources = st?.sources || [];
  const srcFor = p => {
    const np = norm(p.path);
    return sources.find(s => {
      const ns = norm(s.path);
      return np === ns || np.startsWith(ns + "\\") || np.startsWith(ns + "/");
    });
  };
  $("#cloudList").innerHTML = provs.map(p => {
    const reachable = srcFor(p);
    return `<article class="cloud-tile ${p.exists ? "" : "muted"}">
      <span class="ct-name">${svg("cloud")}<b>${esc(p.name)}</b></span>
      <span class="ct-path">${p.exists ? esc(p.path) : "Desktop app not detected"}</span>
      <span class="ct-actions">${p.exists
        ? (reachable
          ? `<button class="btn small btn-primary" data-browse="${esc(p.path)}">Open</button>`
          : `<button class="btn small" data-cloudshare="${esc(p.path)}" data-cloudname="${esc(p.name)}">${svg("plus")} Share folder</button>`)
        : `<a class="btn small" href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">Get app</a>`}</span>
    </article>`;
  }).join("");
}

/* ---------------------------------------------------------------- devices */
function renderDevices(st) {
  const sel = state.rail.sel;
  const selfMac = ((st.devices || []).find(x => x.name === st.host) || {}).mac || "";
  const selfIp = primaryIp(st);
  const selfPort = st.hubPort || 8090;
  const cards = [];
  cards.push(`<article class="dev-card${sel === "local" ? " is-sel" : ""}" data-machine="local" title="Show this PC's shared drives">
    <div class="dev-top">
      <span class="dev-name">${svg("desktop")}<b>${esc(st.host)}</b></span>
      <span class="state on">Online</span>
    </div>
    <span class="dev-meta">This PC · ${esc(selfIp)}${selfMac ? " · <span>" + esc(selfMac) + "</span>" : ""} · ${esc(st.os)}</span>
    <div class="dev-actions">
      ${selfMac
        ? `<button class="btn small" data-wake-mac="${esc(selfMac)}" title="Wake packet for this PC — useful if it sleeps again while the phone keeps trying">${svg("power")} Wake</button>`
        : `<button class="btn small" disabled title="No MAC address known for this PC">${svg("power")} Wake</button>`}
      <button class="btn small btn-primary" data-browse-first title="Open this PC's shared folders">${svg("folder")} Files</button>
      <a class="btn small" href="http://${esc(selfIp)}:${selfPort}/#home" target="_blank" rel="noopener" title="Open this PC's dashboard">${svg("home")} Dashboard</a>
      <button class="btn small btn-danger" data-power="shutdown" data-host="${esc(st.host)}" title="Shut down this PC — the dashboard goes offline until you power it on">Shut down</button>
    </div>
  </article>`);

  (otherDevices(st)).forEach(d => {
    const dashUrl = d.ip ? `http://${esc(d.ip)}:8090/` : "";
    cards.push(`<article class="dev-card${sel === d.name ? " is-sel" : ""}" data-machine="${esc(d.name)}" title="Show ${esc(d.name)}'s shared drives">
      <div class="dev-top">
        <span class="dev-name">${svg("desktop")}<b>${esc(d.name)}</b></span>
        <span class="state ${d.online ? "on" : "off"}">${d.online ? "Online" : "Asleep"}</span>
      </div>
      <span class="dev-meta"><span>${esc(d.mac)}</span>${d.ip ? " · " + esc(d.ip) : ""}</span>
      <div class="dev-actions">
        ${d.online ? `
          <button class="btn small btn-primary" data-wake="${esc(d.name)}" title="Send a magic packet to ${esc(d.name)}">${svg("power")} Wake</button>
          <button class="btn small" data-remote-files="${esc(d.name)}" title="Open ${esc(d.name)}'s files in a new tab">${svg("folder")} Files</button>
          ${dashUrl
            ? `<a class="btn small" href="${dashUrl}" target="_blank" rel="noopener" title="Open ${esc(d.name)}'s dashboard">${svg("home")} Dashboard</a>`
            : `<button class="btn small" disabled title="No IP known for ${esc(d.name)}">${svg("home")} Dashboard</button>`}
          <button class="btn small btn-danger" data-power="shutdown" data-host="${esc(d.name)}" title="Shut down ${esc(d.name)} — this PC is not affected">Shut down</button>`
        : `
          <button class="btn small btn-primary" data-wake="${esc(d.name)}" title="Send a magic packet to ${esc(d.name)}">${svg("power")} Wake</button>`}
      </div>
    </article>`);
  });

  const pairedIps = new Set((st.devices || []).map(d => d.ip).filter(Boolean));
  const macKey = m => String(m || "").replace(/[^0-9A-Fa-f]/g, "").toUpperCase();
  const pairedMacs = new Set((st.devices || []).map(d => macKey(d.mac)).filter(Boolean));
  ((state.printers && state.printers.printers) || []).forEach(p => {
    if (!p.ip) return;
    const pmac = macKey(p.mac);
    if (pairedIps.has(p.ip) || (pmac && pairedMacs.has(pmac))) return;
    const awake = !p.asleep && (p.state === "idle" || p.state === "ready");
    const pstate = p.asleep ? "Asleep" : (p.state || "awake");
    cards.push(`<article class="dev-card" title="Network printer found on this LAN">
      <div class="dev-top">
        <span class="dev-name">${svg("printer")}<b>${esc(p.model || p.name)}</b></span>
        <span class="state ${awake ? "on" : "off"}">${esc(pstate)}</span>
      </div>
      <span class="dev-meta">Printer · ${esc(p.ip)}${p.mac ? " · <span>" + esc(p.mac) + "</span>" : ""}${p.ipp ? " · IPP" : ""}${p.raw ? " · RAW 9100" : ""}</span>
      <div class="dev-actions">
        ${p.mac
          ? `<button class="btn small btn-primary" data-wake-mac="${esc(p.mac)}" title="Send a magic packet to this printer">${svg("power")} Wake</button>`
          : `<button class="btn small" disabled title="No MAC address known for this printer">${svg("power")} Wake</button>`}
        <a class="btn small" href="${esc(p.web || ("http://" + p.ip + "/"))}" target="_blank" rel="noopener" title="Open the printer's web admin page">${svg("home")} Web admin</a>
        <button class="btn small" data-copyip="${esc(p.ip)}">Copy IP</button>
      </div>
    </article>`);
  });

  ((state.lan && state.lan.hosts) || []).filter(h => h.kind === "camera" && h.ip && !h.this).forEach(h => {
    const brand = (h.camera && h.camera.brand) || h.vendor || "IP camera";
    const via = (h.camera && h.camera.via) || "";
    cards.push(`<article class="dev-card dev-card-cam" title="CCTV camera / DVR found on this LAN">
      <div class="dev-top">
        <span class="dev-name">${svg("camera")}<b>${esc(brand)}</b></span>
        <span class="state on">Online</span>
      </div>
      <span class="dev-meta"><span>${esc(h.ip)}</span> · CCTV camera${h.vendor && h.vendor.toLowerCase() !== brand.toLowerCase() ? " · " + esc(h.vendor) : ""}${via ? " · " + esc(via) : ""}</span>
      <div class="dev-actions">
        <button class="btn small btn-primary" data-cam-add-host="${esc(h.ip)}" title="Add this camera in the Cameras tab">${svg("camera")} Cameras</button>
        <a class="btn small" href="http://${esc(h.ip)}/" target="_blank" rel="noopener" title="Open the camera's own web page">${svg("home")} Web admin</a>
        <button class="btn small" data-copyip="${esc(h.ip)}">Copy IP</button>
      </div>
    </article>`);
  });

  lanComputers(st).forEach(h => {
    const label = h.hostname || h.ip;
    const hubOpen = (h.ports || []).includes(8090);
    cards.push(`<article class="dev-card" title="Found on this LAN — these actions run on ${esc(h.ip)}">
      <div class="dev-top">
        <span class="dev-name">${svg("desktop")}<b>${esc(label)}</b></span>
        <span class="state on">Online</span>
      </div>
      <span class="dev-meta"><span>${esc(h.ip)}</span> · found on LAN${h.vendor ? " · " + esc(h.vendor) : ""}</span>
      <div class="dev-actions">
        ${h.mac
          ? `<button class="btn small" data-wake-mac="${esc(h.mac)}" title="Send a magic packet to ${esc(label)}">${svg("power")} Wake</button>`
          : `<button class="btn small" disabled title="No MAC address known for ${esc(label)}">${svg("power")} Wake</button>`}
        ${hubOpen
          ? `<button class="btn small" data-lan-files="${esc(h.ip)}" title="Open HomeNAS on ${esc(label)}">${svg("folder")} Files</button>`
          : `<button class="btn small" disabled title="${esc(label)} does not run HomeNAS on 8090">${svg("folder")} Files</button>`}
        ${hubOpen
          ? `<a class="btn small" href="http://${esc(h.ip)}:8090/" target="_blank" rel="noopener" title="Open ${esc(label)}'s dashboard">${svg("home")} Dashboard</a>`
          : `<button class="btn small" disabled title="${esc(label)} does not run HomeNAS on 8090">${svg("home")} Dashboard</button>`}
        <button class="btn small btn-danger" data-power="shutdown" data-host="${esc(h.ip)}" title="Shut down ${esc(h.ip)} — this PC is not affected">Shut down</button>
      </div>
    </article>`);
  });
  $("#deviceCards").innerHTML = cards.join("");
  renderPeer(st);
}

/* ---------------------------------------------------------------- wake */
async function wakeDevice(name) {
  try {
    const r = await api("/api/wake", { name });
    toast("Magic packet sent to " + ((r.woken || []).join(", ") || name));
  } catch (e) { toast(e.message, true); }
}

async function wakeMac(mac) {
  try {
    await api("/api/wake", { mac });
    toast("Magic packet sent to " + mac);
  } catch (e) { toast(e.message, true); }
}

async function restartHub() {
  try {
    await api("/api/server/restart", {});
    toast("File engine restarted");
    await loadStatus(false);
  } catch (e) { toast(e.message, true); }
}

function powerDevice(host, action) {
  const verb = action === "shutdown" ? "Shut down" : "Restart";
  const st = state.status || {};
  const selfHosts = [String(st.host || "").toLowerCase(), ...(st.ips || []).map(x => String(x).toLowerCase())];
  const isSelf = selfHosts.includes(String(host || "").toLowerCase());
  askConfirm({
    title: `${verb} ${host}?`,
    text: isSelf
      ? `This shuts down the PC that runs HomeNAS (${host}) in 10 seconds. The dashboard, Files and the phone app go offline until you power it on again.`
      : `${host} will ${action === "shutdown" ? "power off" : "restart"} in 10 seconds. Save your work on that PC first. ` +
        `This uses Windows Remote Shutdown — the hub PC needs an administrator account on ${host}.`,
    ok: verb, danger: action === "shutdown",
  }).then(ok => {
    if (!ok) return;
    toast(`Asking ${host} to ${action}…`);
    api("/api/remote/power", { host, action })
      .then(r => toast(r.message || `${verb} scheduled`))
      .catch(e => toast(e.message, true));
  });
}

function openRemoteFiles(name) {
  const d = (state.status?.devices || []).find(x => x.name === name);
  const lan = state.lan && state.lan.hosts;
  const h = lan && d && (lan.find(x => sameMac(x.mac, d.mac)) || lan.find(x => x.hostname === name));
  const ip = (h && h.ip) || (d && d.ip) || name;
  window.open(`http://${ip}:8090/#files`, "_blank", "noopener");
}

/* ---------------------------------------------------------------- phone storage */
async function loadPhone() {
  const box = $("#phoneList");
  const btn = $("#phoneScanBtn");
  if (btn) btn.disabled = true;
  box.innerHTML = `<p class="fine">Looking for a USB phone…</p>`;
  try {
    const r = await api("/api/phone");
    const list = r.devices || [];
    $("#phoneStatus").textContent = "";
    box.innerHTML = list.length
      ? list.map(d => `<div class="kv-row"><span class="dot on"></span>
          <span class="kv-name"><b>${esc(d.name)}</b><i>${esc(d.type || "portable device")}</i></span>
          <span class="badge good">Ready</span></div>`).join("")
      : `<p class="fine">No phone seen yet. Plug in the USB cable, unlock the phone, and choose “File transfer / MTP” on its notification.</p>`;
  } catch (e) {
    box.innerHTML = `<p class="fine error">${esc(e.message)}</p>`;
  } finally {
    if (btn) btn.disabled = false;
  }
}

function importPhone() {
  askConfirm({
    title: "Copy phone files into HomeNAS?",
    text: "DCIM, Pictures, Download, Movies and Music are copied into “Phone import” inside your first shared folder. " +
          "A large gallery can take several minutes; keep the cable connected.",
    ok: "Copy files", danger: false,
  }).then(async ok => {
    if (!ok) return;
    const st = $("#phoneStatus");
    const btn = $("#phoneImportBtn");
    st.textContent = "Copying… you can keep this page open.";
    btn.disabled = true;
    try {
      const r = await api("/api/phone/import", {});
      st.textContent = `Copied ${ (r.folders || []).join(", ") } → ${r.dest}`;
      toast("Phone files copied into HomeNAS");
    } catch (e) {
      st.textContent = "";
      toast(e.message, true);
    } finally {
      btn.disabled = false;
    }
  });
}

/* ---------------------------------------------------------------- peer copy */
function peerMachines() {
  const st = state.status || {};
  const me = st.ip || location.hostname;
  const out = [{ value: me, label: `${st.host || "This PC"} · this PC` }];
  (st.devices || []).forEach(d => {
    if (!d.ip || !d.online) return;
    if (d.ip === me || d.name === st.host) return;
    out.push({ value: d.ip, label: d.name });
  });
  ((state.lan && state.lan.hosts) || []).forEach(h => {
    if (!(h.ports || []).includes(8090)) return;
    if (h.ip === me || out.some(o => o.value === h.ip)) return;
    out.push({ value: h.ip, label: `${h.hostname || h.ip} · LAN` });
  });
  return out;
}

function renderPeer(st) {
  const fromSel = $("#peerFromSel");
  const toSel = $("#peerToSel");
  if (!fromSel || !toSel) return;
  const machines = peerMachines();
  const fromHtml = machines.map(m => `<option value="${esc(m.value)}">${esc(m.label)}</option>`).join("");
  if (fromSel.dataset.opts !== fromHtml) { fromSel.dataset.opts = fromHtml; fromSel.innerHTML = fromHtml; }
  if (!machines.some(m => m.value === fromSel.value)) fromSel.value = machines[0].value;
  const toOpts = machines.filter(m => m.value !== fromSel.value);
  const toHtml = (toOpts.length ? toOpts : machines).map(m => `<option value="${esc(m.value)}">${esc(m.label)}</option>`).join("");
  if (toSel.dataset.opts !== toHtml) { toSel.dataset.opts = toHtml; toSel.innerHTML = toHtml; }
  if (!Array.from(toSel.options).some(o => o.value === toSel.value)) {
    toSel.value = toSel.options[0] ? toSel.options[0].value : "";
    state.peer.toPath = "";
  }
  state.peer.from = fromSel.value;
  state.peer.to = toSel.value;
  updatePeerUi();
}

function updatePeerUi() {
  const p = state.peer;
  const fromPath = $("#peerFromPath");
  const toPath = $("#peerToPath");
  const info = $("#peerFromInfo");
  const btn = $("#peerCopyBtn");
  if (!btn) return;
  if (fromPath) {
    fromPath.textContent = p.fromPath || "Choose a folder…";
    fromPath.title = p.fromPath || "";
  }
  if (toPath) {
    toPath.textContent = p.toPath || "Choose destination…";
    toPath.title = p.toPath || "";
  }
  if (info) info.textContent = p.items.length ? `${p.items.length} item(s) selected` : "Nothing selected yet";
  btn.disabled = !(p.items.length && p.toPath && !p.busy);
  btn.innerHTML = p.busy
    ? `${svg("refresh")} Copying…`
    : `${svg("copy")} Copy selected`;
}

function peerRow(e) {
  const d = state.peer.dlg;
  const isDir = !!e.dir;
  const canCheck = d.side === "from" && !e.root;
  const checked = state.peer.sel.has(e.path);
  const k = kindOf(e);
  return `<div class="peer-row${isDir ? "" : " file"}">
    ${canCheck
      ? `<input type="checkbox" data-peer-check="${esc(e.path)}" ${checked ? "checked" : ""} aria-label="Select ${esc(e.name)}">`
      : `<span class="peer-gap"></span>`}
    <button class="peer-enter" ${isDir ? `data-peer-enter="${esc(e.path)}"` : "disabled"}>
      ${svg(ICON[k] || "file")}
      <span class="peer-nm">${esc(e.name)}</span>
      ${e.sub ? `<span class="fine peer-sub">${esc(e.sub)}</span>` : ""}
    </button>
    <span class="fine peer-size">${isDir ? "" : fmtBytes(e.size)}</span>
  </div>`;
}

async function loadPeerView() {
  const d = state.peer.dlg;
  const list = $("#peerList");
  list.innerHTML = `<p class="fine" style="padding:14px">Loading…</p>`;
  try {
    if (d.atRoots) {
      const data = await api(`/api/peer/roots?host=${enc(d.host)}`);
      const srcs = (data.sources || []).filter(s => s.exists)
        .map(s => ({ name: s.name || s.path, path: s.path, dir: true, root: true, sub: s.path }));
      d.entries = srcs;
      $("#peerDlgPath").textContent = (data.host || d.host) + " · shared folders";
      list.innerHTML = srcs.length ? srcs.map(peerRow).join("")
        : `<p class="fine" style="padding:14px">No shared folders on this PC yet. Add them on its Drives tab first.</p>`;
    } else {
      const data = await api(`/api/peer/browse?host=${enc(d.host)}&path=${enc(d.path)}`);
      const es = data.entries || [];
      d.entries = es;
      d.parent = data.parent || null;
      $("#peerDlgPath").textContent = data.path || d.path;
      list.innerHTML = es.length ? es.map(peerRow).join("")
        : `<p class="fine" style="padding:14px">This folder is empty.</p>`;
    }
    $("#peerUp").disabled = d.atRoots;
    if (d.side === "from") {
      $("#peerDlgOk").disabled = !state.peer.items.length;
      $("#peerSelInfo").textContent = `${state.peer.items.length} selected`;
    } else {
      $("#peerDlgOk").disabled = d.atRoots;
      $("#peerSelInfo").textContent = d.atRoots ? "Open a shared folder first" : "Copies go into this folder";
    }
  } catch (e) {
    $("#peerList").innerHTML = `<p class="fine error" style="padding:14px">${esc(e.message)}</p>`;
    toast(e.message, true);
  }
}

function openPeerDialog(side, path = "") {
  const host = side === "from" ? state.peer.from : state.peer.to;
  if (!host) { toast("Pick a machine first", true); return; }
  state.peer.dlg = { side, host, path: path || "", atRoots: !path, parent: null, entries: [] };
  $("#peerDlgTitle").textContent = side === "from" ? "Choose files and folders" : "Choose a destination folder";
  $("#peerDlgOk").textContent = side === "from" ? "Use selection" : "Use this folder";
  $("#peerDlgOk").disabled = true;
  $("#peerSelInfo").textContent = "";
  $("#peerDialog").showModal();
  loadPeerView();
}

async function peerCopy() {
  const p = state.peer;
  if (!p.items.length || !p.toPath || p.busy) return;
  const fromLabel = ($("#peerFromSel").selectedOptions[0] || {}).textContent || p.from;
  const toLabel = ($("#peerToSel").selectedOptions[0] || {}).textContent || p.to;
  const ok = await askConfirm({
    title: `Copy ${p.items.length} item(s)?`,
    text: `From ${fromLabel} → ${toLabel}\nDestination: ${p.toPath}\n\nThe hub streams the files directly between the two PCs. Large folders can take minutes — keep this tab open.`,
    ok: "Start copy", danger: false,
  });
  if (!ok) return;
  p.busy = true;
  $("#peerStatus").textContent = "Copying… keep this tab open.";
  updatePeerUi();
  try {
    const r = await api("/api/peer/copy", {
      from_host: p.from, to_host: p.to, items: p.items, dest_dir: p.toPath,
    });
    const skipped = (r.errors || []).length;
    $("#peerStatus").textContent = `Copied ${r.files} file(s)` + (skipped ? ` · ${skipped} skipped` : "") +
      (r.dest ? ` → ${r.dest}` : "");
    toast(`Copied ${r.files} file(s)` + (skipped ? `, ${skipped} skipped` : ""));
    if (skipped) console.warn("peer copy skipped:", r.errors);
  } catch (e) {
    $("#peerStatus").textContent = e.message;
    toast(e.message, true);
  } finally {
    p.busy = false;
    updatePeerUi();
  }
}

/* ---------------------------------------------------------------- twin panel */
function twinSide(host = "") {
  return { host, label: "", path: "", atRoots: true, entries: [], roots: [], sel: new Map(),
           anchor: -1, treeOn: false, treeOpen: new Set(), treeKids: new Map(),
           busy: false, error: "", token: 0 };
}

function twinLabelFor(host) {
  const m = peerMachines().find(x => x.value === host);
  return m ? m.label : (host || "machine");
}

function twinFillHosts() {
  const machines = peerMachines();
  if (!machines.length) return;
  const html = machines.map(m => `<option value="${esc(m.value)}">${esc(m.label)}</option>`).join("");
  [["l", "L"], ["r", "R"]].forEach(([key, K]) => {
    const sel = $("#cmdHost" + K);
    if (!sel) return;
    const s = state.twin[key];
    const opts = s.host && !machines.some(m => m.value === s.host)
      ? html + `<option value="${esc(s.host)}">${esc(s.label || s.host)} · offline</option>`
      : html;
    if (sel.dataset.opts !== opts) { sel.dataset.opts = opts; sel.innerHTML = opts; }
    if (machines.some(m => m.value === s.host) || s.host) sel.value = s.host;
    else { s.host = machines[0].value; sel.value = s.host; }
  });
}

function twinInit() {
  const t = state.twin;
  if (!t.ready) {
    const selfIp = (state.status || {}).ip || location.hostname;
    const machines = peerMachines();
    const left = machines.some(m => m.value === selfIp) ? selfIp : (machines[0] || { value: selfIp }).value;
    const other = machines.find(m => m.value !== left);
    t.l = twinSide(left);
    t.r = twinSide(other ? other.value : left);
    t.ready = true;
    twinFillHosts();
    twinLoad("l");
    twinLoad("r");
    return;
  }
  twinFillHosts();
}

function cmdStatus(text) {
  const el = $("#cmdStatus");
  if (el) el.textContent = text || "";
}

async function twinLoad(key) {
  const s = state.twin[key];
  const K = key.toUpperCase();
  const token = ++s.token;
  s.busy = true;
  if (!s.entries.length) $("#cmdList" + K).innerHTML = `<p class="fine" style="padding:14px">Loading…</p>`;
  try {
    if (s.atRoots) {
      const data = await api(`/api/peer/roots?host=${enc(s.host)}`);
      if (token !== s.token) return;
      s.roots = (data.sources || []).filter(x => x.exists);
      s.entries = s.roots.map(x => ({ name: x.name, path: x.path, dir: true, root: true, total: x.total, free: x.free }));
      if (data.host) s.label = data.host;
      s.error = "";
    } else {
      const data = await api(`/api/peer/browse?host=${enc(s.host)}&path=${enc(s.path)}`);
      if (token !== s.token) return;
      s.entries = data.entries || [];
      s.path = data.path || s.path;
      s.parent = data.parent || null;
      s.error = "";
    }
  } catch (e) {
    if (token !== s.token) return;
    s.entries = [];
    s.error = e.message;
  } finally {
    if (token === s.token) {
      s.busy = false;
      twinRender(key);
    }
  }
}

function twinNavigate(key, path) {
  const s = state.twin[key];
  s.path = path || "";
  s.atRoots = !path;
  s.sel.clear();
  s.anchor = -1;
  twinLoad(key);
  if (path) twinTreeReveal(key, path);
  else if (s.treeOn) twinTreeRender(key);
}

function twinSetActive(key) {
  const t = state.twin;
  if (t.active === key) return;
  t.active = key;
  $$(".cmd-pane").forEach(p => p.classList.toggle("is-active", p.dataset.pane === key));
  const n = $("#cmdActiveName");
  if (n) n.textContent = key === "l" ? "left" : "right";
}

function twinCrumbParts(s) {
  const parts = [{ label: s.label || twinLabelFor(s.host), path: "" }];
  if (!s.atRoots && s.path) {
    const sep = s.path.includes("\\") ? "\\" : "/";
    const segs = s.path.split(/[\\/]+/).filter(Boolean);
    let acc = s.path.startsWith("/") ? "/" : "";
    segs.forEach((seg, i) => {
      if (i === 0 && /^[A-Za-z]:$/.test(seg)) acc = seg;
      else if (acc === "") acc = seg;
      else if (acc.endsWith(":")) acc += "\\" + seg;
      else if (acc.endsWith("/")) acc += seg;
      else acc += sep + seg;
      parts.push({ label: seg, path: acc });
    });
  }
  return parts;
}

function twinRender(key) {
  const s = state.twin[key];
  const K = key.toUpperCase();
  const crumbs = $("#cmdCrumbs" + K);
  const list = $("#cmdList" + K);
  const info = $("#cmdInfo" + K);
  if (!crumbs || !list) return;
  const hostSel = $("#cmdHost" + K);
  if (hostSel && hostSel.value !== s.host) hostSel.value = s.host;

  const parts = twinCrumbParts(s);
  crumbs.innerHTML = parts.map((p, i) =>
    `<button data-twin-crumb="${esc(p.path)}" title="${esc(p.path || "shared folders")}">${esc(p.label)}</button>` +
    (i < parts.length - 1 ? `<span class="sep">${svg("chev-r")}</span>` : "")
  ).join("");

  if (s.error) {
    list.innerHTML = `<p class="fine error" style="padding:14px">${esc(s.error)}</p>
      <div class="mini-actions" style="padding:0 10px 10px"><button class="btn small" data-twin-retry="${key}">Retry</button></div>`;
  } else if (!s.entries.length) {
    list.innerHTML = s.busy
      ? `<p class="fine" style="padding:14px">Loading…</p>`
      : `<p class="fine" style="padding:14px">${s.atRoots
          ? "This machine shares no folders yet. Add them on its Drives tab."
          : "This folder is empty."}</p>`;
  } else {
    list.innerHTML = s.entries.map(e => {
      const k = e.dir ? "dir" : kindOf(e);
      const on = s.sel.has(e.path);
      return `<div class="cmd-row${e.dir ? " cmd-dir" : ""}${on ? " is-sel" : ""}" data-twin-row="${esc(e.path)}" data-twin-name="${esc(e.name)}">
        <span class="cmd-ico">${svg(ICON[k] || "file")}</span>
        <span class="cmd-nm">${esc(e.name)}</span>
        <span class="cmd-sz">${e.dir ? "folder" : fmtBytes(e.size)}</span>
        <span class="cmd-dt">${e.root ? "shared" : fmtDate(e.mtime)}</span>
      </div>`;
    }).join("");
  }
  if (info) {
    const where = s.atRoots ? "shared folders" : s.path;
    info.textContent = `${s.entries.length} item(s) · ${s.sel.size} selected · ${where}`;
    info.title = where;
  }
  if (s.treeOn) twinTreeRender(key);
}

function twinSelect(key, path, ev) {
  const s = state.twin[key];
  const idx = s.entries.findIndex(e => e.path === path);
  if (idx < 0) return;
  if (ev.ctrlKey || ev.metaKey) {
    if (s.sel.has(path)) s.sel.delete(path);
    else s.sel.set(path, { path, name: s.entries[idx].name, dir: !!s.entries[idx].dir });
  } else if (ev.shiftKey && s.anchor >= 0) {
    s.sel.clear();
    const [a, b] = [Math.min(s.anchor, idx), Math.max(s.anchor, idx)];
    for (let i = a; i <= b; i++) s.sel.set(s.entries[i].path, { path: s.entries[i].path, name: s.entries[i].name, dir: !!s.entries[i].dir });
  } else {
    s.sel.clear();
    s.sel.set(path, { path, name: s.entries[idx].name, dir: !!s.entries[idx].dir });
    s.anchor = idx;
  }
  twinRender(key);
}

function twinOpen(key, path) {
  const s = state.twin[key];
  const e = s.entries.find(x => x.path === path);
  if (!e) return;
  if (e.dir) twinNavigate(key, e.path);
  else preview(e, s.host);
}

function joinSeg(parent, seg) {
  if (parent.endsWith("\\") || parent.endsWith("/")) return parent + seg;
  return parent + (parent.includes("\\") ? "\\" : "/") + seg;
}

function twinAncestors(s, path) {
  const root = (s.roots || []).map(r => r.path)
    .filter(p => norm(path) === norm(p) || norm(path).startsWith(norm(p) + "\\") || norm(path).startsWith(norm(p) + "/"))
    .sort((a, b) => b.length - a.length)[0];
  if (!root) return [];
  const out = [root];
  const rel = path.slice(root.length).replace(/^[\\/]+/, "");
  if (!rel) return out;
  let acc = root;
  rel.split(/[\\/]+/).filter(Boolean).forEach(seg => {
    acc = joinSeg(acc, seg);
    out.push(acc);
  });
  return out;
}

async function twinTreeKids(key, path) {
  const s = state.twin[key];
  if (s.treeKids.has(path)) return;
  s.treeKids.set(path, []);
  try {
    const data = await api(`/api/peer/browse?host=${enc(s.host)}&path=${enc(path)}`);
    s.treeKids.set(path, (data.entries || []).filter(e => e.dir).map(e => ({ path: e.path, name: e.name })));
  } catch (e) {
    s.treeKids.set(path, []);
  }
}

async function twinTreeReveal(key, path) {
  const s = state.twin[key];
  if (!s.treeOn) return;
  const chain = twinAncestors(s, path);
  for (const p of chain) {
    s.treeOpen.add(p);
    await twinTreeKids(key, p);
  }
  twinTreeRender(key);
}

async function twinTreeToggle(key, path) {
  const s = state.twin[key];
  if (s.treeOpen.has(path)) {
    s.treeOpen.delete(path);
    twinTreeRender(key);
    return;
  }
  s.treeOpen.add(path);
  twinRender(key);
  await twinTreeKids(key, path);
  twinTreeRender(key);
}

function twinNodeHtml(key, path, name) {
  const s = state.twin[key];
  const open = s.treeOpen.has(path);
  const kids = s.treeKids.get(path);
  const cur = !s.atRoots && norm(s.path) === norm(path);
  let kidsHtml = "";
  if (open) {
    kidsHtml = kids && kids.length
      ? kids.map(k => twinNodeHtml(key, k.path, k.name)).join("")
      : `<p class="fine" style="padding:2px 6px 2px 22px">empty</p>`;
  }
  return `<div class="cmd-node">
    <button class="cmd-exp${open ? " is-open" : ""}" data-twin-exp="${esc(path)}" aria-label="Expand">${svg("chev-r")}</button>
    <button class="cmd-node-btn${cur ? " is-cur" : ""}" data-twin-goto="${esc(path)}" title="${esc(path)}">${svg("folder")}<span>${esc(name)}</span></button>
  </div>
  <div class="cmd-kids">${kidsHtml}</div>`;
}

function twinTreeRender(key) {
  const s = state.twin[key];
  const K = key.toUpperCase();
  const box = $("#cmdTree" + K);
  if (!box) return;
  box.hidden = !s.treeOn;
  if (!s.treeOn) return;
  const roots = s.roots || [];
  box.innerHTML = roots.length
    ? roots.map(r => twinNodeHtml(key, r.path, r.name)).join("")
    : `<p class="fine" style="padding:6px">Open a shared folder first.</p>`;
}

async function twinTransfer(dir, move) {
  const t = state.twin;
  if (t.busy) return;
  const dst = t[dir];
  const srcKey = dir === "l" ? "r" : "l";
  const src = t[srcKey];
  const srcName = srcKey === "l" ? "left" : "right";
  const dstName = dir === "l" ? "left" : "right";
  if (!src.sel.size) return toast("Tick or select files in the " + srcName + " panel first", true);
  if (dst.atRoots) return toast("Open a folder in the " + dstName + " panel first", true);
  if (src.host === dst.host && !src.atRoots && norm(src.path) === norm(dst.path)) return toast("Both panels are in the same folder");
  const items = [...src.sel.values()].map(x => ({ path: x.path, name: x.name, dir: !!x.dir }));
  if (move) {
    const ok = await askConfirm({
      title: `Move ${items.length} item(s) to the ${dstName} panel?`,
      text: `${twinLabelFor(src.host)} → ${twinLabelFor(dst.host)}\nDestination: ${dst.path}\n\nEach source is removed only after its copy finishes.`,
      ok: "Move",
    });
    if (!ok) return;
  }
  t.busy = true;
  cmdStatus(`${move ? "Moving" : "Copying"} ${items.length} item(s)…`);
  try {
    const r = await api("/api/peer/copy", {
      from_host: src.host, to_host: dst.host, items, dest_dir: dst.path, move,
    });
    const skipped = (r.errors || []).length;
    const verb = move ? "Moved" : "Copied";
    cmdStatus(`${verb} ${r.files} file(s)${skipped ? ` · ${skipped} skipped` : ""}`);
    toast(`${verb} ${r.files} file(s)` + (skipped ? `, ${skipped} skipped` : ""), skipped > 0);
    if (skipped) console.warn("twin transfer skipped:", r.errors);
    src.sel.clear();
    twinLoad(dir);
    if (move) twinLoad(srcKey);
  } catch (e) {
    cmdStatus(e.message);
    toast(e.message, true);
  } finally {
    t.busy = false;
  }
}

async function twinMkdir() {
  const key = state.twin.active;
  const s = state.twin[key];
  if (s.atRoots) return toast("Open a shared folder first", true);
  const name = await askText({ title: "New folder", hint: "Folder name", ok: "Create" });
  if (!name) return;
  try {
    await api("/api/peer/fs", { host: s.host, op: "mkdir", path: s.path, name });
    toast("Folder created");
    twinLoad(key);
  } catch (e) { toast(e.message, true); }
}

async function twinRename(key, entry) {
  const s = state.twin[key];
  const name = await askText({ title: "Rename", hint: entry.name, value: entry.name, ok: "Rename" });
  if (!name || name === entry.name) return;
  try {
    await api("/api/peer/fs", { host: s.host, op: "rename", path: entry.path, name });
    toast("Renamed to " + name);
    twinLoad(key);
  } catch (e) { toast(e.message, true); }
}

async function twinDelete() {
  const key = state.twin.active;
  const s = state.twin[key];
  const items = [...s.sel.values()];
  if (!items.length) return toast("Select something to delete first", true);
  const ok = await askConfirm({
    title: `Delete ${items.length} item(s)?`,
    text: `From ${twinLabelFor(s.host)} · ${s.path}\n\nThis cannot be undone. Shared roots are protected.`,
    ok: "Delete",
  });
  if (!ok) return;
  let done = 0;
  const fails = [];
  for (const it of items) {
    try { await api("/api/peer/fs", { host: s.host, op: "delete", path: it.path }); done++; }
    catch (e) { fails.push(e.message); }
  }
  s.sel.clear();
  toast(fails.length ? `Deleted ${done}, ${fails.length} failed: ${fails[0]}` : `Deleted ${done} item(s)`, fails.length > 0);
  twinLoad(key);
}

async function twinUpload(files) {
  const key = state.twin.active;
  const s = state.twin[key];
  if (s.atRoots) return toast("Open a folder in a panel first", true);
  const arr = [...(files || [])];
  if (!arr.length) return;
  cmdStatus(`Uploading ${arr.length} file(s)…`);
  let done = 0;
  const fails = [];
  for (const f of arr) {
    try {
      const qs = `host=${enc(s.host)}&dir=${enc(s.path)}&name=${enc(f.name)}`;
      const r = await fetch("/api/peer/upload?" + qs, { method: "POST", headers: { "X-HomeNAS": "1" }, body: f });
      const data = await r.json().catch(() => ({}));
      if (!r.ok || data.ok === false) throw new Error(data.error || ("HTTP " + r.status));
      done++;
    } catch (e) { fails.push(f.name + ": " + e.message); }
  }
  cmdStatus(`Uploaded ${done} file(s)` + (fails.length ? ` · ${fails.length} failed` : ""));
  toast(fails.length ? `Uploaded ${done}, ${fails.length} failed` : `Uploaded ${done} file(s)`, fails.length > 0);
  twinLoad(key);
}

function closeCmdCtx() {
  const m = $("#cmdMenu");
  if (m) m.hidden = true;
}

function twinCtxMenu(x, y, key, entry) {
  const menu = $("#cmdMenu");
  const otherName = key === "l" ? "right" : "left";
  const items = [];
  if (entry) {
    items.push(`<button class="ctx-item" data-tctx="open">${svg(entry.dir ? "folder" : "file")} ${entry.dir ? "Open folder" : "Preview"}</button>`);
    if (!entry.dir) {
      items.push(`<a class="ctx-item" href="${twinFileUrl(state.twin[key].host, entry.path, true)}" target="_blank" rel="noopener">${svg("file")} Open full page</a>`);
      items.push(`<a class="ctx-item" href="${twinFileUrl(state.twin[key].host, entry.path, false)}" download>${svg("download")} Download</a>`);
    }
    items.push(`<div class="ctx-sep"></div>`);
    items.push(`<button class="ctx-item" data-tctx="copy">${svg("copy")} Copy to ${otherName} panel</button>`);
    items.push(`<button class="ctx-item" data-tctx="move">${svg("move")} Move to ${otherName} panel</button>`);
    items.push(`<div class="ctx-sep"></div>`);
    items.push(`<button class="ctx-item" data-tctx="rename">${svg("pencil")} Rename</button>`);
    items.push(`<button class="ctx-item danger" data-tctx="delete">${svg("trash")} Delete</button>`);
  } else {
    items.push(`<button class="ctx-item" data-tctx="newfolder">${svg("plus")} New folder</button>`);
    items.push(`<label class="ctx-item">${svg("upload")} Upload files…<input type="file" id="tctxUpload" multiple hidden></label>`);
    items.push(`<button class="ctx-item" data-tctx="selectall">${svg("list")} Select all</button>`);
    items.push(`<button class="ctx-item" data-tctx="refresh">${svg("refresh")} Refresh</button>`);
  }
  menu.innerHTML = items.join("");
  menu.dataset.side = key;
  menu.dataset.path = entry ? entry.path : "";
  menu.hidden = false;
  const r = menu.getBoundingClientRect();
  menu.style.left = Math.max(6, Math.min(x, innerWidth - r.width - 8)) + "px";
  menu.style.top = Math.max(6, Math.min(y, innerHeight - r.height - 8)) + "px";
}

function bindTwinEvents() {
  $$("[data-cmd]").forEach(b => b.addEventListener("click", () => {
    const c = b.dataset.cmd;
    if (c === "r") return twinTransfer("r", false);
    if (c === "l") return twinTransfer("l", false);
    if (c === "mr") return twinTransfer("r", true);
    if (c === "ml") return twinTransfer("l", true);
    if (c === "mkdir") return twinMkdir();
    if (c === "delete") return twinDelete();
  }));
  $("#cmdUpload").addEventListener("change", e => {
    twinUpload(e.target.files);
    e.target.value = "";
  });
  $("#cmdRefresh").addEventListener("click", () => {
    twinLoad("l");
    twinLoad("r");
  });

  $$(".cmd-pane").forEach(p => p.addEventListener("pointerdown", () => twinSetActive(p.dataset.pane)));

  [["l", "L"], ["r", "R"]].forEach(([key, K]) => {
    $("#cmdHost" + K).addEventListener("change", () => {
      const s = state.twin[key];
      s.host = $("#cmdHost" + K).value;
      s.path = "";
      s.atRoots = true;
      s.entries = [];
      s.roots = [];
      s.sel.clear();
      s.error = "";
      s.treeOpen.clear();
      s.treeKids.clear();
      twinSetActive(key);
      twinLoad(key);
    });
    $("#cmdTreeChk" + K).addEventListener("change", e => {
      const s = state.twin[key];
      s.treeOn = e.target.checked;
      const box = $("#cmdTree" + K);
      if (box) box.hidden = !s.treeOn;
      if (s.treeOn) {
        twinTreeRender(key);
        if (!s.atRoots) twinTreeReveal(key, s.path);
      }
    });
    $("#cmdTree" + K).addEventListener("click", e => {
      const exp = e.target.closest("[data-twin-exp]");
      if (exp) return twinTreeToggle(key, exp.dataset.twinExp);
      const go = e.target.closest("[data-twin-goto]");
      if (go) {
        twinSetActive(key);
        twinNavigate(key, go.dataset.twinGoto);
      }
    });
    $("#cmdCrumbs" + K).addEventListener("click", e => {
      const b = e.target.closest("[data-twin-crumb]");
      if (!b) return;
      twinSetActive(key);
      twinNavigate(key, b.dataset.twinCrumb);
    });
    const list = $("#cmdList" + K);
    list.addEventListener("click", e => {
      const retry = e.target.closest("[data-twin-retry]");
      if (retry) return twinLoad(retry.dataset.twinRetry);
      twinSetActive(key);
      const row = e.target.closest("[data-twin-row]");
      if (row) twinSelect(key, row.dataset.twinRow, e);
    });
    list.addEventListener("dblclick", e => {
      const row = e.target.closest("[data-twin-row]");
      if (row) twinOpen(key, row.dataset.twinRow);
    });
    list.addEventListener("contextmenu", e => {
      e.preventDefault();
      const row = e.target.closest("[data-twin-row]");
      const s = state.twin[key];
      let entry = null;
      if (row) {
        const path = row.dataset.twinRow;
        if (!s.sel.has(path)) {
          s.sel.clear();
          const en = s.entries.find(x => x.path === path);
          if (en) s.sel.set(path, { path, name: en.name, dir: !!en.dir });
          twinRender(key);
        }
        entry = { path, name: row.dataset.twinName, dir: row.classList.contains("cmd-dir") };
      }
      twinCtxMenu(e.clientX, e.clientY, key, entry);
    });
  });

  $("#cmdMenu").addEventListener("click", e => {
    const b = e.target.closest("[data-tctx]");
    if (!b) return;
    const menu = $("#cmdMenu");
    const key = menu.dataset.side || state.twin.active;
    const path = menu.dataset.path;
    const act = b.dataset.tctx;
    const s = state.twin[key];
    const other = key === "l" ? "r" : "l";
    const entry = s.entries.find(x => x.path === path);
    closeCmdCtx();
    twinSetActive(key);
    if (act === "open" && entry) return twinOpen(key, path);
    if ((act === "copy" || act === "move") && entry) {
      s.sel.clear();
      s.sel.set(path, { path, name: entry.name, dir: !!entry.dir });
      return twinTransfer(other, act === "move");
    }
    if (act === "rename" && entry) return twinRename(key, entry);
    if (act === "delete" && entry) {
      s.sel.clear();
      s.sel.set(path, { path, name: entry.name, dir: !!entry.dir });
      return twinDelete();
    }
    if (act === "newfolder") return twinMkdir();
    if (act === "selectall") {
      s.sel.clear();
      s.entries.forEach(x => s.sel.set(x.path, { path: x.path, name: x.name, dir: !!x.dir }));
      return twinRender(key);
    }
    if (act === "refresh") return twinLoad(key);
  });
  $("#cmdMenu").addEventListener("change", e => {
    if (e.target.id === "tctxUpload") {
      twinUpload(e.target.files);
      closeCmdCtx();
    }
  });
  document.addEventListener("pointerdown", e => {
    if (!e.target.closest("#cmdMenu")) closeCmdCtx();
  });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") closeCmdCtx();
  });
}

/* ---------------------------------------------------------------- pairing */
function defaultSource(st) {
  const list = (st.sources || []).filter(s => s.exists);
  const isDrive = s => /^[A-Za-z]:[\\/]?$/.test(String(s.path || "").trim());
  return list.find(s => isDrive(s) && /^[Cc]:/i.test(s.path.trim())) ||
         list.find(isDrive) || list[0];
}
function drawPairQr(url) {
  const box = $("#pairQr");
  if (typeof qrcode !== "function") {
    box.innerHTML = `<p class="fine">QR unavailable — open <code>${esc(url)}</code></p>`;
    return;
  }
  const qr = qrcode(0, "M");
  qr.addData(url);
  qr.make();
  box.innerHTML = qr.createSvgTag({ cellSize: 5, margin: 3, scalable: true });
}

function renderPairDevices(devices) {
  const box = $("#pairDevices");
  const count = devices.length;
  $("#pairCount").textContent = count === 1 ? "1 phone" : count + " phones";
  if (!count) {
    box.innerHTML = `<p class="fine">No phones paired yet. Scan the QR code to add one.</p>`;
    return;
  }
  box.innerHTML = devices.map(d => `
    <div class="pair-row">
      <svg class="i"><use href="#i-phone"/></svg>
      <div class="pair-row-meta">
        <b>${esc(d.name)}</b>
        <span class="fine">${esc(d.ip || "same network")} · paired ${esc(fmtDate(d.paired))} · last seen ${esc(fmtDate(d.last))}</span>
      </div>
      <button class="btn small" data-pair-rename="${esc(d.id)}">Rename</button>
      <button class="btn small danger" data-pair-forget="${esc(d.id)}">Forget</button>
    </div>`).join("");
}

async function renamePair(id) {
  const d = ((state.pair && state.pair.devices) || []).find(x => x.id === id);
  const name = await askText({
    title: "Name this phone",
    hint: "Shown in the paired list, LAN machines and the IP scanner — useful when two phones are on the LAN.",
    value: (d && d.name) || "", ok: "Save name",
  });
  if (!name) return;
  try {
    const r = await api("/api/pair/rename", { id, name });
    state.pair = { ...(state.pair || {}), devices: r.devices || [] };
    renderPairDevices(r.devices || []);
    if (state.status) renderMachines(state.status);
    if (state.lan && state.lan.hosts) {
      state.lan.hosts.forEach(h => {
        if (h.paired && (h.paired === (d && d.name) || (d && sameMac(h.mac, d.mac)))) {
          h.paired = name;
          if (h.name === (d && d.name) || h.hostname === (d && d.name)) h.name = h.hostname = name;
        }
      });
      renderLan();
    }
    toast("Phone renamed to " + name);
  } catch (e) { toast(e.message, true); }
}

let _pairSig = "";
async function loadPair() {
  try {
    const d = await api("/api/pair");
    state.pair = d;
    const sig = JSON.stringify(d.devices || []) + "|" + d.code;
    if (sig === _pairSig) return;
    _pairSig = sig;
    $("#pairCode").textContent = d.code;
    $("#pairUrl").textContent = d.url;
    drawPairQr(d.url);
    renderPairDevices(d.devices || []);
    if (state.status) renderMachines(state.status);
  } catch (e) {
    $("#pairUrl").textContent = "Pairing unavailable — restart HomeNAS";
  }
}

function explainPhoneFiles() {
  const url = ($("#phoneUrl") && $("#phoneUrl").textContent) || "";
  askConfirm({
    title: "Files between phone and PC",
    text: "On the phone, open " + (url || "the hub address") + " (or the HomeNAS Phone app) and go to Files — everything shared here can be browsed and downloaded there. "
      + "To bring phone photos or folders onto this PC, open any shared folder on the phone and upload there, "
      + "or plug the phone in by USB and use Tools → Phone import.",
    ok: "Copy phone link", danger: false,
  }).then(ok => { if (ok && url) copyText(url); });
}

async function forgetPair(id) {
  try {
    const r = await api("/api/pair/forget", { id });
    renderPairDevices(r.devices || []);
    toast("Phone removed from the paired list");
  } catch (e) { toast(e.message, true); }
}

/* ---------------------------------------------------------------- cameras */
function findCam(id) {
  return (state.cameras || []).find(c => c.id === id);
}
function camStreamUrl(c) {
  return "/api/cameras/stream?id=" + enc(c.id) + "&t=" + Date.now();
}
function camSnapshotUrl(c) {
  return "/api/cameras/snapshot?id=" + enc(c.id) + "&t=" + Date.now();
}
function camHdUrl(c) {
  return "/api/cameras/hd?id=" + enc(c.id) + "&t=" + Date.now();
}

async function loadCameras() {
  try {
    const r = await api("/api/cameras");
    state.cameras = r.cameras || [];
    renderCameras();
  } catch (e) { toast(e.message, true); }
}

/* ---- DVR recordings playback ---- */
function camPlayDefaults() {
  const t = new Date(Date.now() - 5 * 60000);
  const p = n => String(n).padStart(2, "0");
  return {
    date: t.getFullYear() + "-" + p(t.getMonth() + 1) + "-" + p(t.getDate()),
    time: p(t.getHours()) + ":" + p(t.getMinutes()),
  };
}

function openCamPlay(c) {
  if (!c) return;
  state.camPlay = c;
  camPlayStop();
  const d = camPlayDefaults();
  $("#cpName").textContent = c.name + " — saved recordings";
  $("#cpDate").value = d.date;
  $("#cpTime").value = d.time;
  $("#cpStatus").textContent = "";
  $("#cpList").innerHTML = "";
  $("#cpActivity").hidden = true;
  $("#cpActInfo").textContent = "";
  $("#cpActChips").innerHTML = "";
  const dlg = $("#camPlayDialog");
  if (!dlg.open) dlg.showModal();
  loadCamRecords();
}

function camPlayStop() {
  const v = $("#cpVideo");
  if (!v) return;
  v.onloadeddata = null;
  v.onerror = null;
  v.onended = null;
  if (v.getAttribute("src")) {
    v.pause();
    v.removeAttribute("src");
    v.load();
  }
  v.hidden = true;
}

/* Activity windows the hub recorded from the DVR's motion events. */
async function loadCamActivity(c, day) {
  const box = $("#cpActivity");
  const info = $("#cpActInfo");
  const chips = $("#cpActChips");
  box.hidden = false;
  info.textContent = "Reading motion events…";
  info.title = "";
  chips.innerHTML = "";
  let r;
  try {
    r = await api("/api/cameras/events?id=" + enc(c.id) + "&date=" + enc(day));
  } catch (e) {
    if (state.camPlay === c) info.textContent = "Motion events unavailable: " + e.message;
    return;
  }
  if (state.camPlay !== c || $("#cpDate").value !== day) return;
  const evs = r.events || [];
  const live = r.live || {};
  const parts = [];
  if (evs.length) {
    const total = evs.reduce((a, e) => a + (e.n || 1), 0);
    parts.push(`${evs.length} activity window${evs.length === 1 ? "" : "s"} · ${total} motion event${total === 1 ? "" : "s"} — click one to watch`);
  } else {
    parts.push("No motion recorded for " + day);
  }
  if (day === r.today) {
    if (live.connected) parts.push("motion sensor live");
    else if (live.error) parts.push("motion sensor not connected");
    else parts.push("motion sensor starting…");
  } else if (evs.length) {
    parts.push("kept " + (r.keepDays || 30) + " days");
  }
  info.textContent = parts.join(" · ");
  info.title = live.error || "";
  chips.innerHTML = evs.map(ev => {
    const single = (ev.end - ev.start) < 60;
    const label = single ? ev.from : ev.from.slice(0, 5) + "–" + ev.to.slice(0, 5);
    const n = ev.n || 1;
    const title = (ev.kind === "person" ? "People / vehicle motion" : "Motion") + " " + ev.from + " – " + ev.to
      + " (" + n + " event" + (n === 1 ? "" : "s") + ") — click to play from " + ev.at.slice(0, 5);
    return `<button type="button" class="camplay-chip${ev.kind === "person" ? " is-person" : ""}" data-cp-at="${esc(ev.at)}" title="${esc(title)}">
      <span>${esc(label)}</span>${n > 1 ? `<span class="camplay-chip-n">×${n}</span>` : ""}</button>`;
  }).join("");
}

function playCamActivity(at) {
  if (!at) return;
  playCamRecording(null, at);
}

async function loadCamRecords() {
  const c = state.camPlay;
  if (!c) return;
  const box = $("#cpList");
  const st = $("#cpStatus");
  const day = $("#cpDate").value || camPlayDefaults().date;
  st.textContent = "Reading the DVR's recording list…";
  box.innerHTML = "";
  loadCamActivity(c, day);
  try {
    const r = await api("/api/cameras/recordings?id=" + enc(c.id) + "&date=" + enc(day));
    if (state.camPlay !== c) return;
    if (!r.has_ffmpeg) st.textContent = "Playback needs ffmpeg in the hub's bin folder.";
    else if (r.error) st.textContent = r.error;
    else st.textContent = "";
    const files = r.files || [];
    if (!files.length) {
      box.innerHTML = `<p class="fine">No recordings for ${esc(day)}.</p>`;
      return;
    }
    box.innerHTML = `<p class="fine">${files.length} recorded hour${files.length === 1 ? "" : "s"} — click one to start at its beginning, or pick a time above.</p>`
      + files.map(f => `<button type="button" class="camplay-row" data-cp-start="${esc(f.start)}">
        <span>${esc(f.start.slice(11, 16))} – ${esc(f.end.slice(11, 16))}</span>
        <span class="fine">${fmtBytes(f.bytes)}</span></button>`).join("");
  } catch (e) {
    st.textContent = e.message;
  }
}

function playCamRecording(atStart, atTime) {
  const c = state.camPlay;
  if (!c) return;
  let day = $("#cpDate").value;
  let time = $("#cpTime").value || "00:00";
  if (atStart) {
    day = atStart.slice(0, 10);
    time = atStart.slice(11, 16);
    $("#cpDate").value = day;
    $("#cpTime").value = time;
  } else if (atTime) {
    time = atTime.length === 5 ? atTime + ":00" : atTime;
    $("#cpTime").value = time.slice(0, 5);
  }
  if (!day) { toast("Pick a day first", true); return; }
  const start = day + " " + (time.length === 5 ? time + ":00" : time);
  const minutes = $("#cpLen").value || "10";
  const v = $("#cpVideo");
  camPlayStop();
  $("#cpStatus").textContent = "Connecting to the DVR — it sends the file index first, so the first frame usually takes 10–20 seconds…";
  v.hidden = false;
  v.onloadeddata = () => {
    if (state.camPlay === c) {
      $("#cpStatus").textContent = "Playing from " + start + " · " + minutes + " minutes";
    }
  };
  v.onerror = () => {
    if (state.camPlay === c) {
      $("#cpStatus").textContent = "The DVR did not deliver that recording — try another time or reload the day.";
    }
  };
  v.onended = () => {
    if (state.camPlay === c) $("#cpStatus").textContent = "Playback finished.";
  };
  v.src = "/api/cameras/playback?id=" + enc(c.id) + "&start=" + enc(start)
    + "&minutes=" + enc(minutes);
  v.play().catch(() => {});
}

function stopCamTimers() {
  (state.camTimers || []).forEach(t => clearTimeout(t));
  state.camTimers = [];
}

function openCamStage(cam, img) {
  if (state.camStage) closeCamStage();
  state.camStage = { cam, img, home: img.parentElement, hdFail: false, onErr: null };
  $("#camStageTitle").textContent = cam.name + " — " + cam.host + " · channel " + cam.channel;
  $("#camStageBody").appendChild(img);
  $("#camStage").hidden = false;
  document.body.classList.add("cam-stage-open");
  const onErr = () => {
    const s = state.camStage;
    if (!s || s.img !== img || s.hdFail) return;
    s.hdFail = true;
    setCamStageQuality("snap");
    toast("HD view unavailable on this hub — showing standard quality");
  };
  state.camStage.onErr = onErr;
  img.addEventListener("error", onErr);
  setCamStageQuality("hd");
  if (document.fullscreenEnabled && !document.fullscreenElement &&
      document.documentElement.requestFullscreen) {
    document.documentElement.requestFullscreen().catch(() => {});
  }
}

function setCamStageQuality(mode) {
  const s = state.camStage;
  if (!s) return;
  if (mode === "hd" && s.hdFail) mode = "snap";
  s.img.dataset.mode = mode;
  if (mode === "hd") s.img.src = camHdUrl(s.cam);
  else if (mode === "mjpeg") s.img.src = camStreamUrl(s.cam);
  else if (mode === "pause") s.img.src = s.hdFail ? camSnapshotUrl(s.cam) : camHdUrl(s.cam);
  else s.img.src = camSnapshotUrl(s.cam);
  const live = mode === "snap" || mode === "pause";
  $("#camStageHd").classList.toggle("btn-primary", mode === "hd");
  $("#camStageLive").classList.toggle("btn-primary", live);
}

function closeCamStage(discard) {
  const stage = state.camStage;
  if (!stage) return;
  state.camStage = null;
  if (stage.onErr) stage.img.removeEventListener("error", stage.onErr);
  if (!discard && stage.home && stage.home.isConnected) {
    stage.img.dataset.mode = "snap";
    stage.img.src = camSnapshotUrl(stage.cam);
    stage.home.appendChild(stage.img);
  } else {
    stage.img.remove();
  }
  $("#camStage").hidden = true;
  document.body.classList.remove("cam-stage-open");
  if (document.fullscreenElement && document.exitFullscreen) {
    document.exitFullscreen().catch(() => {});
  }
}

function startCamLoop(cam, img) {
  const step = () => {
    if (!img.isConnected) return;
    if (state.view !== "cameras" || document.hidden) {
      state.camTimers.push(setTimeout(step, 1000));
      return;
    }
    const mode = img.dataset.mode;
    if (mode === "snap") {
      img.src = camSnapshotUrl(cam);
    } else if (mode === "hd") {
      img.src = camHdUrl(cam);
    } else {
      state.camTimers.push(setTimeout(step, 400));
      return;
    }
    /* the next frame is scheduled by the load / error handlers below */
  };
  img.addEventListener("load", () => state.camTimers.push(
    setTimeout(step, img.dataset.mode === "hd" ? 350 : 200)));
  img.addEventListener("error", () => state.camTimers.push(setTimeout(step, 1200)));
  step();
}

function foundLanCameras() {
  const hosts = (state.lan && state.lan.hosts) || [];
  const have = new Set((state.cameras || []).map(c => String(c.host || "")));
  return hosts.filter(h => h.kind === "camera" && h.ip && !h.this && !have.has(String(h.ip)));
}

function openCameraForHost(ip) {
  if (state.view !== "cameras") setView("cameras");
  openCameraForm(null);
  $("#camHost").value = ip || "";
  $("#camPort").value = 80;
  $("#camName").value = "Camera";
  const st = $("#camFormStatus");
  if (st) st.textContent = "Enter the camera / DVR login, then press Find all channels.";
  const u = $("#camUser");
  if (u) u.focus();
}

function renderFoundCameras() {
  const box = $("#camFound");
  if (!box) return;
  const found = foundLanCameras();
  if (!found.length) { box.innerHTML = ""; return; }
  box.innerHTML = `<article class="card cam-found">
    <div class="card-head">
      <h2>${svg("camera")} Found on the LAN</h2>
      <button class="btn small" id="camFoundRescan">${svg("refresh")} Scan again</button>
    </div>
    <p class="fine">Cameras and DVRs answering on this network that are not in your list yet. Press <b>Add</b>, enter the login once, then <b>Find all channels</b>.</p>
    <div class="lan-list">
    ${found.map(h => {
      const c = h.camera || {};
      const brand = c.brand || h.vendor || "IP camera";
      const sub = [h.ip, h.vendor && h.vendor.toLowerCase() !== brand.toLowerCase() ? h.vendor : ""].filter(Boolean).join(" · ");
      return `<div class="lan-row">
        <span class="dot on"></span>
        <span class="lan-name"><b>${esc(brand)}</b><i>${esc(sub)}</i></span>
        <span class="lan-kind" title="${esc((c.via || "camera") + " · CCTV camera")}">${svg("camera")}<span class="lan-make">${esc(c.via || "camera")}</span></span>
        <span class="lan-ports">${(h.ports || []).join(" · ") || "—"}</span>
        <span class="lan-act">
          <button class="btn btn-primary small" data-cam-add-host="${esc(h.ip)}">${svg("plus")} Add</button>
          <a class="btn small" href="http://${esc(h.ip)}/" target="_blank" rel="noopener">Web UI</a>
        </span>
      </div>`;
    }).join("")}
    </div>
  </article>`;
  const rs = $("#camFoundRescan");
  if (rs) rs.addEventListener("click", () => scanLan(true));
}

function renderCameras() {
  const box = $("#cameraCards");
  if (!box) return;
  renderFoundCameras();
  if (state.camStage) closeCamStage(true);
  stopCamTimers();
  const cams = state.cameras || [];
  if (!cams.length) {
    box.innerHTML = `<article class="card">
      <p class="fine">No cameras yet. Press <b>Add camera</b> and enter the address of an IP camera on your LAN.
      HomeNAS signs in, pulls a JPEG snapshot about once a second and shows the view here — no plugin, no cloud.</p>
    </article>`;
    return;
  }
  box.innerHTML = cams.map(c => `
    <article class="cam-card" data-cam="${esc(c.id)}">
      <div class="cam-head">
        <span class="cam-name">${svg("camera")}<b>${esc(c.name)}</b></span>
        <span class="fine">${esc(c.host)}${c.port && c.port !== 80 ? ":" + c.port : ""} · ch ${c.channel}</span>
      </div>
      <div class="cam-view">
        <img class="cam-live" data-mode="snap" alt="${esc(c.name)} live view" src="${camSnapshotUrl(c)}">
        <span class="cam-offline">Camera offline — check the address and login</span>
      </div>
      <div class="cam-actions">
        <button class="btn small" data-cam-live="${esc(c.id)}" title="Resume the auto-refreshing view">${svg("play")} Live</button>
        <button class="btn small" data-cam-mjpeg="${esc(c.id)}" title="Try the camera's MJPEG stream — only works if the camera encodes MJPEG">${svg("video")} MJPEG</button>
        <button class="btn small" data-cam-snap="${esc(c.id)}" title="Freeze one still frame">${svg("camera")} Snapshot</button>
        <button class="btn small" data-cam-full="${esc(c.id)}" title="Maximize — full-quality HD">${svg("scan")} Maximize</button>
        <button class="btn small" data-cam-playback="${esc(c.id)}" title="Play the recordings saved on the DVR">${svg("hdd")} Playback</button>
        <button class="btn small" data-cam-edit="${esc(c.id)}">${svg("pencil")} Edit</button>
        <button class="btn small btn-danger" data-cam-del="${esc(c.id)}">${svg("trash")} Remove</button>
      </div>
    </article>`).join("");
  $$("#cameraCards img.cam-live").forEach(img => {
    const view = img.closest(".cam-view");
    img.addEventListener("error", () => {
      img._errs = (img._errs || 0) + 1;
      if (img.dataset.mode === "mjpeg") img.dataset.mode = "snap";
      if (view && img._errs >= 3) view.classList.add("is-offline");
    });
    img.addEventListener("load", () => {
      img._errs = 0;
      if (view) view.classList.remove("is-offline");
    });
  });
  cams.forEach(c => {
    const card = document.querySelector(`.cam-card[data-cam="${c.id}"]`);
    const img = card && card.querySelector("img.cam-live");
    if (img) startCamLoop(c, img);
  });
}

function openCameraForm(c) {
  const card = $("#cameraFormCard");
  card.hidden = false;
  $("#camId").value = c ? c.id : "";
  $("#camName").value = c ? c.name : "Camera";
  $("#camHost").value = c ? c.host : "";
  $("#camPort").value = c ? c.port : 80;
  $("#camUser").value = c ? c.user : "";
  $("#camPass").value = "";
  $("#camPass").placeholder = c && c.has_password ? "stored — leave blank to keep" : "camera password";
  $("#camChannel").value = c ? c.channel : 1;
  $("#camSubtype").value = c ? String(c.subtype) : "1";
  $("#camFormStatus").textContent = "";
  const scan = $("#camScanResults");
  if (scan) { scan.hidden = true; scan.innerHTML = ""; }
  card.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

async function scanCameraChannels() {
  const status = $("#camFormStatus");
  const body = {
    id: $("#camId").value || "",
    host: $("#camHost").value.trim(),
    port: Number($("#camPort").value) || 80,
    user: $("#camUser").value.trim(),
    password: $("#camPass").value,
  };
  if (!body.host) { status.textContent = "Enter the DVR address first"; return; }
  status.textContent = "Scanning channels…";
  try {
    const r = await api("/api/cameras/discover", body);
    status.textContent = r.hd ? "" : "HD view needs ffmpeg on the hub";
    renderCamScan(r.channels || []);
  } catch (e) {
    status.textContent = e.message;
  }
}

function renderCamScan(channels) {
  const box = $("#camScanResults");
  if (!box) return;
  box.hidden = false;
  if (!channels.length) {
    box.innerHTML = `<p class="fine">No channels answered — check the address, login and that the device is switched on.</p>`;
    return;
  }
  const host = $("#camHost").value.trim();
  const port = Number($("#camPort").value) || 80;
  const have = new Set((state.cameras || [])
    .filter(c => c.host === host && Number(c.port) === port)
    .map(c => Number(c.channel)));
  box.innerHTML = `<div class="cam-scan-head"><b>${channels.length} channel${channels.length === 1 ? "" : "s"} found</b>
      <span class="fine">Name each camera, untick what you don't want, then add them all.</span></div>`
    + channels.map(ch => {
      const added = have.has(Number(ch.channel));
      return `<label class="cam-scan-row">
        <input type="checkbox" data-scan-ch="${ch.channel}" ${added ? "disabled" : "checked"}>
        <input class="input" data-scan-name="${ch.channel}" value="${esc(ch.name)}" ${added ? "disabled" : ""}>
        <span class="fine">${added ? "already added" : "channel " + ch.channel}</span>
      </label>`;
    }).join("")
    + `<div class="mini-actions"><button class="btn btn-primary small" type="button" id="camScanAdd">Add selected cameras</button></div>`;
  const add = $("#camScanAdd");
  if (add) add.addEventListener("click", addScannedCameras);
}

async function addScannedCameras() {
  const host = $("#camHost").value.trim();
  const port = Number($("#camPort").value) || 80;
  const user = $("#camUser").value.trim();
  const password = $("#camPass").value;
  const picks = Array.from($$("#camScanResults [data-scan-ch]"))
    .filter(cb => cb.checked && !cb.disabled);
  if (!picks.length) { toast("Select at least one camera", true); return; }
  const btn = $("#camScanAdd");
  if (btn) btn.disabled = true;
  let added = 0;
  try {
    for (const cb of picks) {
      const ch = Number(cb.dataset.scanCh);
      const nameEl = document.querySelector('[data-scan-name="' + ch + '"]');
      const name = (nameEl && nameEl.value.trim()) || ("Channel " + ch);
      const r = await api("/api/cameras/save", { camera: {
        name, host, port, user, password, channel: ch, subtype: 1,
      }});
      if (r.cameras) state.cameras = r.cameras;
      added++;
    }
    $("#cameraFormCard").hidden = true;
    $("#cameraCards").innerHTML = "";
    renderCameras();
    toast(added + " camera" + (added === 1 ? "" : "s") + " added");
  } catch (e) {
    toast(e.message, true);
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* ---------------------------------------------------------------- events */
function bindEvents() {
  let installPrompt = null;
  window.addEventListener("beforeinstallprompt", e => {
    e.preventDefault();
    installPrompt = e;
    const btn = $("#installPwaBtn");
    if (btn) btn.hidden = false;
  });
  const installBtn = $("#installPwaBtn");
  if (installBtn) installBtn.addEventListener("click", async () => {
    if (!installPrompt) {
      toast("Use the browser menu → Add to Home screen", false);
      return;
    }
    installPrompt.prompt();
    try { await installPrompt.userChoice; } catch (e) { /* ignored */ }
    installPrompt = null;
    installBtn.hidden = true;
  });
  $("#tabs").addEventListener("click", e => {
    const t = e.target.closest(".tab");
    if (t) setView(t.dataset.view);
  });
  $("#glanceReload").addEventListener("click", () => {
    if (GLANCE.url) {
      $("#glanceFrame").src = GLANCE.url + "/?r=" + Date.now();
      $("#glanceStatus").textContent = "Served from " + glanceHost(GLANCE.url);
      $("#glanceEmpty").hidden = true;
    } else {
      glanceEnsure(true);
    }
  });
  $("#glanceRetry").addEventListener("click", () => {
    GLANCE.url = null;
    glanceEnsure(true);
  });
  $$("[data-go]").forEach(b => b.addEventListener("click", () => setView(b.dataset.go)));

  $("#cameraAddBtn").addEventListener("click", () => openCameraForm(null));
  $("#cameraScanBtn").addEventListener("click", scanCameraChannels);
  $("#cameraFormClose").addEventListener("click", () => { $("#cameraFormCard").hidden = true; });
  $("#cameraCancelBtn").addEventListener("click", () => { $("#cameraFormCard").hidden = true; });
  $("#cameraForm").addEventListener("submit", async e => {
    e.preventDefault();
    try {
      const r = await api("/api/cameras/save", {
        camera: {
          id: $("#camId").value || "",
          name: $("#camName").value.trim() || "Camera",
          host: $("#camHost").value.trim(),
          port: Number($("#camPort").value) || 80,
          user: $("#camUser").value.trim(),
          password: $("#camPass").value,
          channel: Number($("#camChannel").value) || 1,
          subtype: Number($("#camSubtype").value),
        },
      });
      state.cameras = r.cameras || [];
      $("#cameraFormCard").hidden = true;
      $("#cameraCards").innerHTML = "";
      renderCameras();
      toast("Camera saved");
    } catch (err) { $("#camFormStatus").textContent = err.message; }
  });
  $("#camStageExit").addEventListener("click", () => closeCamStage());
  $("#camStageHd").addEventListener("click", () => setCamStageQuality("hd"));
  $("#camStageLive").addEventListener("click", () => setCamStageQuality("snap"));
  $("#camStageMjpeg").addEventListener("click", () => setCamStageQuality("mjpeg"));
  $("#camStageSnap").addEventListener("click", () => setCamStageQuality("pause"));
  $("#cpReload").addEventListener("click", loadCamRecords);
  $("#cpDate").addEventListener("change", loadCamRecords);
  $("#cpPlay").addEventListener("click", () => playCamRecording(""));
  $("#cpList").addEventListener("click", e => {
    const row = e.target.closest("[data-cp-start]");
    if (row) playCamRecording(row.dataset.cpStart);
  });
  $("#cpActChips").addEventListener("click", e => {
    const chip = e.target.closest("[data-cp-at]");
    if (chip) playCamActivity(chip.dataset.cpAt);
  });
  $("#camPlayDialog").addEventListener("close", () => {
    state.camPlay = null;
    camPlayStop();
  });
  $("#cameraCards").addEventListener("dblclick", e => {
    const view = e.target.closest(".cam-view");
    if (!view) return;
    const card = view.closest(".cam-card");
    const c = findCam(card && card.dataset.cam);
    const img = view.querySelector("img.cam-live");
    if (c && img) openCamStage(c, img);
  });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && state.camStage) closeCamStage();
  });
  document.addEventListener("fullscreenchange", () => {
    if (!document.fullscreenElement && state.camStage) closeCamStage();
  });
  $("#cameraCards").addEventListener("click", async e => {
    const live = e.target.closest("[data-cam-live]");
    if (live) {
      const c = findCam(live.dataset.camLive);
      const img = live.closest(".cam-card").querySelector("img");
      if (c && img) { img.dataset.mode = "snap"; img.src = camSnapshotUrl(c); }
      return;
    }
    const mjpeg = e.target.closest("[data-cam-mjpeg]");
    if (mjpeg) {
      const c = findCam(mjpeg.dataset.camMjpeg);
      const img = mjpeg.closest(".cam-card").querySelector("img");
      if (c && img) { img.dataset.mode = "mjpeg"; img.src = camStreamUrl(c); }
      return;
    }
    const snap = e.target.closest("[data-cam-snap]");
    if (snap) {
      const c = findCam(snap.dataset.camSnap);
      const img = snap.closest(".cam-card").querySelector("img");
      if (c && img) { img.dataset.mode = "pause"; img.src = camSnapshotUrl(c); }
      return;
    }
    const full = e.target.closest("[data-cam-full]");
    if (full) {
      const c = findCam(full.dataset.camFull);
      const img = full.closest(".cam-card").querySelector("img");
      if (c && img) openCamStage(c, img);
      return;
    }
    const pb = e.target.closest("[data-cam-playback]");
    if (pb) { openCamPlay(findCam(pb.dataset.camPlayback)); return; }
    const edit = e.target.closest("[data-cam-edit]");
    if (edit) { openCameraForm(findCam(edit.dataset.camEdit)); return; }
    const del = e.target.closest("[data-cam-del]");
    if (del) {
      const c = findCam(del.dataset.camDel);
      if (!c || !confirm("Remove camera " + c.name + "?")) return;
      try {
        const r = await api("/api/cameras/delete", { id: c.id });
        state.cameras = r.cameras || [];
        renderCameras();
        toast("Camera removed");
      } catch (err) { toast(err.message, true); }
    }
  });

  $("#themeBtn").addEventListener("click", () => {
    applyTheme(document.documentElement.dataset.theme === "light" ? "dark" : "light");
  });
  $("#guideBtn").addEventListener("click", () => window.open("/guide", "_blank"));

  $("#railRefresh").addEventListener("click", () => {
    loadStatus(false);
    scanLan(true).then(() => { if (state.view === "twin") twinRefreshHosts(); });
  });
  $("#railDrives").addEventListener("click", () => {
    if (state.rail.sel !== "local") return loadRailRoots();
    loadStatus(false);
  });
  $("#rescanBtn").addEventListener("click", async () => {
    await loadStatus(false);
    toast("Drive list refreshed");
  });
  $("#exposeAll").addEventListener("change", async e => {
    const on = e.target.checked;
    try {
      await api("/api/expose", { on });
      toast(on ? "Every drive on this PC is now visible on the LAN"
               : "Back to shared folders only");
      await loadStatus(false);
    } catch (err) {
      e.target.checked = !on;
      toast(err.message, true);
    }
  });

  $("#phoneCard").addEventListener("click", () => copyText($("#phoneUrl").textContent));
  $("#phoneCopy2").addEventListener("click", () => copyText($("#phoneUrl2").textContent));
  $("#copyLinkBtn").addEventListener("click", () => copyText($("#phoneUrl").textContent));
  $("#pairCopy").addEventListener("click", () => copyText($("#pairUrl").textContent));
  $("#pairDevices").addEventListener("click", e => {
    const rn = e.target.closest("[data-pair-rename]");
    if (rn) return renamePair(rn.dataset.pairRename);
    const b = e.target.closest("[data-pair-forget]");
    if (b) forgetPair(b.dataset.pairForget);
  });

  $("#machineList").addEventListener("click", e => {
    const camBtn = e.target.closest("[data-cam-add-host]");
    if (camBtn) return openCameraForHost(camBtn.dataset.camAddHost);
    const ph = e.target.closest("[data-phone-pair]");
    if (ph) return explainPhoneFiles();
    const m = e.target.closest("[data-machine]");
    if (!m) return;
    if (m.dataset.offline) return toast(m.dataset.machine + " is offline — turn it on (or wake it) first", true);
    selectMachine(m.dataset.machine);
  });
  $("#phoneRailList").addEventListener("click", e => {
    const ph = e.target.closest("[data-phoneopen]");
    if (ph) openPath(ph.dataset.phoneopen);
  });
  $("#driveList").addEventListener("click", e => {
    const rw = e.target.closest("[data-railwake]");
    if (rw) return wakeDevice(rw.dataset.railwake);
    if (e.target.closest("[data-railretry]")) return loadRailRoots();
    const rd = e.target.closest("[data-rpath]");
    if (rd) {
      const host = rd.dataset.rhost;
      const path = rd.dataset.rpath;
      const nm = rd.dataset.rname || path;
      if (state.view === "media") {
        const sel = $("#mediaRootSel");
        if (sel && [...sel.options].some(o => o.value === path)) {
          sel.value = path;
          sel.dataset.user = "1";
        }
        return scanPeerMedia(host, path, nm);
      }
      return openPeerPath(host, path, nm);
    }
    const d = e.target.closest("[data-drive]");
    if (!d) return;
    const st = state.status;
    const root = d.dataset.drive + "\\";
    const src = (st?.sources || []).find(s => norm(s.path) === norm(root) || norm(s.path).startsWith(norm(root)));
    if (src) openSource(src); else setView("drives");
  });
  $("#quickSources").addEventListener("click", e => {
    const s = e.target.closest("[data-source]");
    if (s) openPath(s.dataset.source);
  });


  $("#fileRootSel").addEventListener("change", e => {
    if (e.target.value) openPath(e.target.value);
  });
  $("#searchInput").addEventListener("input", e => {
    state.search = e.target.value;
    renderFiles();
  });
  $("#sortSelect").addEventListener("change", e => {
    state.sort = e.target.value;
    localStorage.setItem("hn.sort", state.sort);
    renderFiles();
  });
  const paintSortDir = () => {
    const btn = $("#sortDirBtn");
    btn.title = state.dir < 0 ? "Descending" : "Ascending";
    btn.firstElementChild.style.transform = state.dir < 0 ? "rotate(90deg)" : "rotate(-90deg)";
  };
  paintSortDir();
  $("#sortDirBtn").addEventListener("click", () => {
    state.dir *= -1;
    paintSortDir();
    renderFiles();
  });
  $("#listBtn").addEventListener("click", () => {
    state.layout = "list"; localStorage.setItem("hn.layout", "list"); renderFiles();
  });
  $("#gridBtn").addEventListener("click", () => {
    state.layout = "grid"; localStorage.setItem("hn.layout", "grid"); renderFiles();
  });

  $("#crumbs").addEventListener("click", e => {
    const c = e.target.closest("[data-crumb]");
    if (c) navTo(c.dataset.crumb);
  });
  const onFm = (sel, ev, fn) => { const el = $(sel); if (el) el.addEventListener(ev, fn); };
  onFm("#navBackBtn", "click", () => openHistory(-1));
  onFm("#navFwdBtn", "click", () => openHistory(1));
  onFm("#navUpBtn", "click", goUp);
  onFm("#navRefreshBtn", "click", () => refreshFiles(true));
  onFm("#pathEditBtn", "click", openPathEditor);
  onFm("#pathCancelBtn", "click", closePathEditor);
  onFm("#pathForm", "submit", async e => {
    e.preventDefault();
    const val = $("#pathInput").value;
    closePathEditor();
    await goToTypedPath(val);
  });
  onFm("#pathInput", "keydown", e => {
    if (e.key === "Escape") { e.preventDefault(); closePathEditor(); }
  });
  onFm("#selectAllBtn", "click", () => {
    const vis = visibleEntries();
    const allOn = vis.length > 0 && vis.every(e => state.selected.has(e.path));
    selectAllVisible(!allOn);
  });
  onFm("#selZipBtn", "click", zipSelected);

  ["#fileList", "#fileGrid"].forEach(sel => {
    $(sel).addEventListener("click", async e => {
      if (e.target.closest(".ft-check")) return;
      const del = e.target.closest("[data-act='delete']");
      if (del) { const row = del.closest("[data-path]"); return deleteEntry({ name: row.dataset.name, path: row.dataset.path, dir: row.dataset.dir === "1" }); }
      const ren = e.target.closest("[data-act='rename']");
      if (ren) { const row = ren.closest("[data-path]"); return renameEntry({ name: row.dataset.name, path: row.dataset.path, dir: row.dataset.dir === "1" }); }
      const dl = e.target.closest("a[href]");
      if (dl) return;
      const open = e.target.closest("[data-open]");
      if (open) {
        if (open.dataset.kind === "dir") return navTo(open.dataset.open);
        const row = open.closest("[data-path]");
        const entry = state.entries.find(x => x.path === row.dataset.path);
        if (entry) return preview(entry, state.remote ? state.remote.host : "");
      }
      const row = e.target.closest("[data-path]");
      if (row && e.detail >= 2) {
        if (row.dataset.dir === "1") navTo(row.dataset.path);
        else {
          const entry = state.entries.find(x => x.path === row.dataset.path);
          if (entry) preview(entry, state.remote ? state.remote.host : "");
        }
      }
    });
    $(sel).addEventListener("change", e => {
      if (e.target.id === "selAll") return selectAllVisible(e.target.checked);
      const box = e.target.closest("[data-select]");
      if (!box) return;
      if (box.checked) state.selected.add(box.dataset.select);
      else state.selected.delete(box.dataset.select);
      const row = box.closest("[data-path]");
      if (row) row.classList.toggle("is-selected", box.checked);
      updateSelBar();
      syncSelAll();
    });
  });

  $("#selViewBtn").addEventListener("click", viewSelected);
  $("#selRenameBtn").addEventListener("click", renameSelected);
  $("#selAllBtn").addEventListener("click", () => {
    const vis = visibleEntries();
    const allOn = vis.length > 0 && vis.every(e => state.selected.has(e.path));
    selectAllVisible(!allOn);
  });
  $("#selClearBtn").addEventListener("click", () => { state.selected.clear(); paintSelection(); });
  $("#selDeleteBtn").addEventListener("click", deleteSelected);
  $("#selCopyBtn").addEventListener("click", () => openDest("copy"));
  $("#selMoveBtn").addEventListener("click", () => openDest("move"));
  $("#destList").addEventListener("click", e => {
    const b = e.target.closest("[data-dest]");
    if (b) loadDest(b.dataset.dest);
  });
  $("#destRootSel").addEventListener("change", e => loadDest(e.target.value));
  $("#destUp").addEventListener("click", () => {
    const d = state.dest;
    if (!d) return;
    const p = d.path.replace(/[\\/]+$/, "");
    const idx = Math.max(p.lastIndexOf("\\"), p.lastIndexOf("/"));
    let parent = idx > 0 ? p.slice(0, idx) : "/";
    if (/^[A-Za-z]:$/.test(parent)) parent += "\\";
    if (norm(parent).startsWith(norm(d.root)) && norm(parent) !== norm(d.path)) loadDest(parent);
  });
  $("#destGoBtn").addEventListener("click", runTransfer);
  $("#destDialog").addEventListener("close", () => { state.dest = null; });

  ["#fileList", "#fileGrid"].forEach(sel => {
    $(sel).addEventListener("contextmenu", e => {
      e.preventDefault();
      const row = e.target.closest("[data-path]");
      if (row) {
        if (!state.selected.has(row.dataset.path)) {
          state.selected.clear();
          state.selected.add(row.dataset.path);
          paintSelection();
        }
      } else {
        state.selected.clear();
        paintSelection();
      }
      openCtx(e.clientX, e.clientY);
    });
  });
  $("#ctxMenu").addEventListener("click", e => {
    const b = e.target.closest("[data-ctx]");
    if (!b) { closeCtx(); return; }
    const act = b.dataset.ctx;
    closeCtx();
    const sel = selectedEntries();
    if (act === "view") return viewSelected();
    if (act === "rename") return renameSelected();
    if (act === "zip") return zipSelected();
    if (act === "copy") return openDest("copy");
    if (act === "move") return openDest("move");
    if (act === "delete") return sel.length === 1 ? deleteEntry(sel[0]) : deleteSelected();
    if (act === "newfolder") return $("#newFolderBtn").click();
    if (act === "selectall") return selectAllVisible(true);
  });
  document.addEventListener("pointerdown", e => {
    if (!e.target.closest("#ctxMenu")) closeCtx();
  });
  window.addEventListener("scroll", closeCtx, true);
  document.addEventListener("keydown", e => { if (e.key === "Escape") closeCtx(); });

  document.addEventListener("keydown", e => {
    if (state.view !== "files" || e.defaultPrevented) return;
    const pf = $("#pathForm");
    if (e.key === "Escape" && pf && !pf.hidden) { e.preventDefault(); closePathEditor(); return; }
    const t = e.target;
    if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
    if (document.querySelector("dialog[open]")) return;
    if (e.altKey && e.key === "ArrowLeft") { e.preventDefault(); openHistory(-1); return; }
    if (e.altKey && e.key === "ArrowRight") { e.preventDefault(); openHistory(1); return; }
    if (e.altKey && e.key === "ArrowUp") { e.preventDefault(); goUp(); return; }
    if (!e.altKey && !e.ctrlKey && !e.metaKey && e.key === "Backspace") { e.preventDefault(); goUp(); return; }
    if (!e.altKey && !e.ctrlKey && !e.metaKey && e.key === "F5") { e.preventDefault(); refreshFiles(true); return; }
    if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "l") { e.preventDefault(); openPathEditor(); return; }
    if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "a") { e.preventDefault(); selectAllVisible(true); return; }
  });

  $("#newFolderBtn").addEventListener("click", async () => {
    if (phoneReadonly()) return;
    const name = await askText({ title: "New folder", hint: state.path, value: "", ok: "Create" });
    if (!name) return;
    try {
      await api("/api/fs/mkdir", { path: state.path, name });
      toast("Folder created");
      await openPath(state.path);
    } catch (e) { toast(e.message, true); }
  });
  $("#uploadInput").addEventListener("change", e => {
    uploadFiles(e.target.files, false);
    e.target.value = "";
  });
  $("#uploadDir").addEventListener("change", e => {
    uploadFiles(e.target.files, true);
    e.target.value = "";
  });
  // Inside the HomeNAS Phone app the WebView cannot hand back a directory, so
  // "Upload folder" delegates to the app: tap a folder, it uploads the whole tree.
  if (window.HN && typeof window.HN.hasFolderPicker === "function") {
    $("#uploadDir").closest("label").addEventListener("click", e => {
      e.preventDefault();
      e.stopPropagation();
      if (!state.path) { toast("Open a folder first", true); return; }
      window.HN.pickFolder(state.path);
    }, true);
    window.hnFolderUploaded = msg => {
      toast(msg || "Folder uploaded", String(msg).indexOf("failed") !== -1);
      if (state.view === "files") openPath(state.path);
    };
  }

  if (window.HN && typeof window.HN.hasPhoneShare === "function" && window.HN.hasPhoneShare()) {
    $("#phoneShareRow").hidden = false;
    $("#shareStorageBtn").addEventListener("click", () => window.HN.shareStorage());
    window.hnPhoneShared = msg => {
      toast(msg || "Phone storage shared");
      loadStatus(true);
    };
  }

  $("#scanBtn").addEventListener("click", () => scanMedia());
  $("#mediaRootSel").addEventListener("change", e => { e.target.dataset.user = "1"; switchMediaRoot(); });
  $("#mediaFilter").addEventListener("click", e => {
    const chip = e.target.closest("[data-kind]");
    if (!chip) return;
    state.media.kind = chip.dataset.kind;
    $$("#mediaFilter .chip").forEach(c => c.classList.toggle("is-active", c === chip));
    renderMedia();
  });
  $("#mediaGrid").addEventListener("click", e => {
    if (e.target.closest(".m-check")) return;
    const tile = e.target.closest("[data-media]");
    if (tile) openPlayer(tile.dataset.media);
  });
  $("#mediaGrid").addEventListener("change", e => {
    const cb = e.target.closest("input[data-mselect]");
    if (cb) mediaTogglePick(cb);
  });
  $("#mediaSelAll").addEventListener("change", e => mediaSelectAll(e.target.checked));
  $("#mediaClearBtn").addEventListener("click", () => mediaSelectAll(false));
  $("#mediaDownloadBtn").addEventListener("click", mediaDownloadSelected);
  $("#mediaDeleteBtn").addEventListener("click", mediaDeleteSelected);
  $("#mediaAddFolderBtn").addEventListener("click", () => {
    state.media.addScan = true;
    openAddDialog();
  });
  const scanAllBtn = $("#scanAllBtn");
  if (scanAllBtn) scanAllBtn.addEventListener("click", scanAllMedia);
  const deepBtn = $("#deepScanBtn");
  if (deepBtn) deepBtn.addEventListener("click", deepScanMedia);

  const dlg = $("#playerDialog");
  if (dlg) {
    const resetPlayer = () => {
      stopSlideshow();
      const stage = $("#mpStage");
      if (stage) stage.innerHTML = "";
      state.player.items = [];
      state.player.idx = -1;
    };
    dlg.addEventListener("close", resetPlayer);
    dlg.addEventListener("cancel", resetPlayer);
    const closeBtn = dlg.querySelector("[data-close]");
    if (closeBtn) closeBtn.addEventListener("click", resetPlayer);
    $("#mpPrev").addEventListener("click", () => playerStep(-1));
    $("#mpNext").addEventListener("click", () => playerStep(1));
    $("#mpPlay").addEventListener("click", toggleSlideshow);
    $("#mpArtSearch").addEventListener("click", e => { e.preventDefault(); openArtSearch(); });
    const coverDlg = $("#coverDialog");
    if (coverDlg) {
      $("#coverSearchBtn").addEventListener("click", coverSearch);
      $("#coverQuery").addEventListener("keydown", e => {
        if (e.key === "Enter") { e.preventDefault(); coverSearch(); }
      });
      $("#coverResults").addEventListener("click", e => {
        const b = e.target.closest("[data-cover-url]");
        if (b) saveCover(b.dataset.coverUrl);
      });
      $("#coverUrlBtn").addEventListener("click", () => saveCover(($("#coverUrl").value || "").trim()));
    }
    dlg.addEventListener("keydown", e => {
      if (e.key === "ArrowLeft") playerStep(-1);
      if (e.key === "ArrowRight") playerStep(1);
    });
  }

  const dlnaToggle = $("#dlnaToggle");
  if (dlnaToggle) dlnaToggle.addEventListener("click", toggleDlna);
  const dlnaCopy = $("#dlnaCopy");
  if (dlnaCopy) dlnaCopy.addEventListener("click", () => {
    const d = (state.status && state.status.dlna) || {};
    copyText(`http://${d.host || location.hostname}:${d.port || location.port}/dlna/description.xml`);
  });

  const lanBtn = $("#lanScanBtn");
  if (lanBtn) lanBtn.addEventListener("click", () => scanLan(true));
  const lanList = $("#lanList");
  if (lanList) lanList.addEventListener("click", e => {
    const cam = e.target.closest("[data-cam-add-host]");
    if (cam) return openCameraForHost(cam.dataset.camAddHost);
    const w = e.target.closest("[data-wake]");
    if (w) return wakeDevice(w.dataset.wake);
    const c = e.target.closest("[data-copyip]");
    if (c) copyText(c.dataset.copyip);
  });

  const camFound = $("#camFound");
  if (camFound) camFound.addEventListener("click", e => {
    const cam = e.target.closest("[data-cam-add-host]");
    if (cam) openCameraForHost(cam.dataset.camAddHost);
  });

  const pBtn = $("#printerScanBtn");
  if (pBtn) pBtn.addEventListener("click", () => loadPrinters(true));
  const pCards = $("#printerCards");
  if (pCards) pCards.addEventListener("click", e => {
    const wm = e.target.closest("[data-wake-mac]");
    if (wm) return wakeMac(wm.dataset.wakeMac);
    const t = e.target.closest("[data-print]");
    if (t) return testPrint(t.dataset.print);
    const c = e.target.closest("[data-copyip]");
    if (c) copyText(c.dataset.copyip);
  });
  const sBtn = $("#scanPageBtn");
  if (sBtn) sBtn.addEventListener("click", scanPage);

  const tsBtn = $("#tsRefreshBtn");
  if (tsBtn) tsBtn.addEventListener("click", () => loadTailscale(true));
  const tsBox = $("#tailscaleBox");
  if (tsBox) tsBox.addEventListener("click", e => {
    if (e.target.closest("[data-ts-refresh]")) return loadTailscale(true);
    if (e.target.closest("[data-ts-copy]") && state.tailscale && state.tailscale.url) {
      return copyText(state.tailscale.url);
    }
  });

  const sysBtn = $("#sysinfoBtn");
  if (sysBtn) sysBtn.addEventListener("click", () => loadSysinfo(true));
  const chips = $("#toolChips");
  if (chips) chips.addEventListener("click", async e => {
    const b = e.target.closest("[data-tool]");
    if (!b) return;
    const ok = await askConfirm({
      title: "Open this Windows tool?",
      text: `“${b.textContent.trim()}” opens on the hub PC screen. It is read-only: HomeNAS never formats, deletes or changes boot settings.`,
      ok: "Open it",
    });
    if (!ok) return;
    try {
      const r = await api("/api/tool/open", { tool: b.dataset.tool });
      toast(r.message || "Opened on the hub PC");
    } catch (err) { toast(err.message, true); }
  });
  const repair = $("#repairCmds");
  if (repair) repair.addEventListener("click", e => {
    const c = e.target.closest("[data-copycmd]");
    if (c) copyText(c.dataset.copycmd);
  });
  const speedBtn = $("#speedBtn");
  if (speedBtn) speedBtn.addEventListener("click", runSpeedTest);

  const autoBtn = $("#autoStartBtn");
  if (autoBtn) autoBtn.addEventListener("click", toggleAutostart);
  const instCopy = $("#installCopy");
  if (instCopy) instCopy.addEventListener("click", () => copyText($("#installUrl").textContent));
  const chkUpd = $("#checkUpdateBtn");
  if (chkUpd) chkUpd.addEventListener("click", async () => {
    chkUpd.disabled = true;
    await checkUpdate(true);
    chkUpd.disabled = false;
    toast(state.update && state.update.update
      ? ((state.update.git || {}).available
          ? "GitHub main has a newer build (" + ((state.update.git || {}).short || "main") + ")"
          : "Newer build v" + state.update.latest + " found on " + state.update.source)
      : "You are running the newest build");
  });
  const updLater = $("#updateLater");
  if (updLater) updLater.addEventListener("click", () => {
    if (state.update) localStorage.setItem(UPDATE_HIDE, state.update.key || state.update.latest);
    $("#updateBanner").hidden = true;
  });
  const updNow = $("#updateNowBtn");
  if (updNow) updNow.addEventListener("click", updateNow);
  const updGet = $("#updateGet");
  if (updGet) updGet.addEventListener("click", e => {
    if (e.currentTarget.dataset.mode === "auto") { e.preventDefault(); updateNow(); }
  });
  const autoChk = $("#autoUpdateChk");
  if (autoChk) autoChk.addEventListener("change", async e => {
    const on = e.target.checked;
    try {
      await api("/api/update/auto", { enabled: on });
      toast(on ? "Auto-update is on — this hub updates itself from GitHub" : "Auto-update is off — updates are manual now");
      checkUpdate(false);
    } catch (err) {
      e.target.checked = !on;
      toast(err.message || "Could not change auto-update", true);
    }
  });

  $("#driveCards").addEventListener("click", async e => {
    const po = e.target.closest("[data-peeropen]");
    if (po) { const [h, p] = po.dataset.peeropen.split("|"); return openPeerPath(h, p); }
    const pm = e.target.closest("[data-peermedia]");
    if (pm) { const [h, p, n] = pm.dataset.peermedia.split("|"); return scanPeerMedia(h, p, n); }
    const b = e.target.closest("[data-browse]");
    if (b) return openPath(b.dataset.browse);
    const a = e.target.closest("[data-addsource]");
    if (a) return addSource(a.dataset.addsource, a.dataset.addname);
    const c = e.target.closest("[data-card-open]");
    if (c) return openPath(c.dataset.cardOpen);
  });
  $("#sourceList").addEventListener("click", async e => {
    const po = e.target.closest("[data-peeropen]");
    if (po) { const [h, p] = po.dataset.peeropen.split("|"); return openPeerPath(h, p); }
    const b = e.target.closest("[data-browse]");
    if (b) return openPath(b.dataset.browse);
    const r = e.target.closest("[data-removesource]");
    if (r) {
      const ok = await askConfirm({
        title: "Stop sharing this folder?",
        text: "It disappears from Files and the phone. No files are deleted.",
        ok: "Remove",
      });
      if (!ok) return;
      try {
        await api("/api/sources/remove", { path: r.dataset.removesource });
        toast("Folder removed from sharing");
        await loadStatus(false);
      } catch (err) { toast(err.message, true); }
    }
  });

  $("#addStorageBtn").addEventListener("click", () => openAddDialog());
  $("#cloudFolderBtn").addEventListener("click", () => openAddDialog());
  $("#cloudList").addEventListener("click", async e => {
    const b = e.target.closest("[data-browse]");
    if (b) return openPath(b.dataset.browse);
    const s = e.target.closest("[data-cloudshare]");
    if (s) {
      const ok = await addSource(s.dataset.cloudshare, s.dataset.cloudname);
      if (ok) { state.cloudProviders = null; loadCloud(state.status); }
    }
  });
  $("#addDialog").addEventListener("close", () => { $("#addError").textContent = ""; });
  $("#addForm").addEventListener("submit", async e => {
    e.preventDefault();
    if (e.submitter && e.submitter.value === "cancel") { $("#addDialog").close(); return; }
    const path = $("#addPath").value.trim();
    const name = $("#addName").value.trim();
    if (!path) return;
    try {
      await addSource(path, name || "", true);
      $("#addDialog").close();
      if (state.media.addScan) {
        state.media.addScan = false;
        setView("media", false);
        fillMediaRoots(state.status);
        const sel = $("#mediaRootSel");
        const key = s => norm(s).replace(/\//g, "\\");
        const opt = [...sel.options].find(o => key(o.value) === key(path));
        if (opt) sel.value = opt.value;
        state.media.sel.clear();
        switchMediaRoot();
        toast("Folder shared — scanning it for media");
      }
    } catch (err) { $("#addError").textContent = err.message; }
  });

  $("#mountForm").addEventListener("submit", async e => {
    e.preventDefault();
    $("#mountResult").textContent = "Mounting…";
    try {
      const r = await api("/api/mount", {
        unc: $("#mountUnc").value.trim(),
        letter: $("#mountLetter").value.trim(),
        user: $("#mountUser").value.trim(),
        password: $("#mountPass").value,
      });
      $("#mountResult").textContent = r.message || "Mounted";
      toast(r.ok ? "Share mounted" : r.message, !r.ok);
      if (r.ok) loadStatus(false);
    } catch (err) {
      $("#mountResult").textContent = err.message;
      toast(err.message, true);
    }
  });

  $("#wakeAllBtn").addEventListener("click", async () => {
    try {
      const r = await api("/api/wake", { all: true });
      toast("Magic packets sent: " + ((r.woken || []).join(", ") || "none"));
    } catch (e) { toast(e.message, true); }
  });
  $("#heroWakeBtn").addEventListener("click", () => {
    const dev = otherDevices(state.status || {})[0] || (state.status?.devices || [])[0];
    if (dev) wakeDevice(dev.name);
    else toast("No other devices configured yet", true);
  });
  $("#deviceCards").addEventListener("click", async e => {
    const cam = e.target.closest("[data-cam-add-host]");
    if (cam) return openCameraForHost(cam.dataset.camAddHost);
    const w = e.target.closest("[data-wake]");
    if (w) return wakeDevice(w.dataset.wake);
    const wm = e.target.closest("[data-wake-mac]");
    if (wm) return wakeMac(wm.dataset.wakeMac);
    const lf = e.target.closest("[data-lan-files]");
    if (lf) { window.open(`http://${lf.dataset.lanFiles}:8090/#files`, "_blank", "noopener"); return; }
    const cp = e.target.closest("[data-copyip]");
    if (cp) return copyText(cp.dataset.copyip);
    const b = e.target.closest("[data-browse-first]");
    if (b) {
      const first = (state.status?.sources || []).find(s => s.exists);
      if (first) openSource(first); else setView("drives");
      return;
    }
    const d = e.target.closest("[data-browse-device]");
    if (d) {
      const first = (state.status?.sources || []).find(s => s.exists);
      if (first) openSource(first); else setView("files");
      return;
    }
    const rf = e.target.closest("[data-remote-files]");
    if (rf) return openRemoteFiles(rf.dataset.remoteFiles);
    if (e.target.closest("[data-hub-restart]")) return restartHub();
    const pw = e.target.closest("[data-power]");
    if (pw) return powerDevice(pw.dataset.host, pw.dataset.power);
    const card = e.target.closest(".dev-card[data-machine]");
    if (card) selectMachine(card.dataset.machine);
  });
  const phoneScan = $("#phoneScanBtn");
  if (phoneScan) phoneScan.addEventListener("click", loadPhone);
  const phoneImp = $("#phoneImportBtn");
  if (phoneImp) phoneImp.addEventListener("click", importPhone);

  const peerFrom = $("#peerFromSel");
  if (peerFrom) {
    peerFrom.addEventListener("change", () => {
      state.peer.from = peerFrom.value;
      state.peer.items = [];
      state.peer.sel.clear();
      state.peer.fromPath = "";
      const before = state.peer.to;
      renderPeer(state.status);
      if (state.peer.to !== before) state.peer.toPath = "";
      updatePeerUi();
    });
    $("#peerToSel").addEventListener("change", () => {
      const before = state.peer.to;
      state.peer.to = $("#peerToSel").value;
      if (state.peer.to !== before) state.peer.toPath = "";
      updatePeerUi();
    });
    $("#peerFromBrowse").addEventListener("click", () => openPeerDialog("from"));
    $("#peerToBrowse").addEventListener("click", () => openPeerDialog("to"));
    $("#peerCopyBtn").addEventListener("click", peerCopy);
    $("#peerDlgCancel").addEventListener("click", () => $("#peerDialog").close());
    $("#peerUp").addEventListener("click", () => {
      const d = state.peer.dlg;
      if (d.atRoots) return;
      if (d.parent) { d.path = d.parent; loadPeerView(); }
      else { d.atRoots = true; d.path = ""; loadPeerView(); }
    });
    $("#peerDlgOk").addEventListener("click", () => {
      const d = state.peer.dlg;
      if (d.side === "from") {
        state.peer.items = [...state.peer.sel.values()];
        state.peer.fromPath = d.path || "Selected items";
      } else {
        if (d.atRoots) return;
        state.peer.toPath = d.path;
      }
      $("#peerDialog").close();
      updatePeerUi();
    });
    const peerList = $("#peerList");
    peerList.addEventListener("change", e => {
      const chk = e.target.closest("[data-peer-check]");
      if (!chk) return;
      const path = chk.dataset.peerCheck;
      const entry = (state.peer.dlg.entries || []).find(x => x.path === path);
      if (chk.checked && entry) state.peer.sel.set(path, { path, name: entry.name, dir: !!entry.dir });
      else state.peer.sel.delete(path);
      if (state.peer.dlg.side === "from") {
        $("#peerDlgOk").disabled = !state.peer.sel.size;
        $("#peerSelInfo").textContent = `${state.peer.sel.size} selected`;
      }
    });
    peerList.addEventListener("click", e => {
      const go = e.target.closest("[data-peer-enter]");
      if (!go || !go.dataset.peerEnter) return;
      state.peer.dlg.path = go.dataset.peerEnter;
      state.peer.dlg.atRoots = false;
      loadPeerView();
    });
  }
  $("#addDeviceBtn").addEventListener("click", () => {
    $("#devName").value = ""; $("#devMac").value = ""; $("#devError").textContent = "";
    $("#deviceDialog").showModal();
  });
  $("#deviceForm").addEventListener("submit", async e => {
    e.preventDefault();
    if (e.submitter && e.submitter.value === "cancel") { $("#deviceDialog").close(); return; }
    try {
      await api("/api/devices/add", { name: $("#devName").value.trim(), mac: $("#devMac").value.trim() });
      $("#deviceDialog").close();
      toast("Device added");
      await loadStatus(false);
    } catch (err) { $("#devError").textContent = err.message; }
  });

  $("#restartBtn").addEventListener("click", restartHub);

  $$("[data-close]").forEach(b => b.addEventListener("click", () => b.closest("dialog").close()));
  $("#previewDialog").addEventListener("click", e => {
    if (e.target === $("#previewDialog")) $("#previewDialog").close();
  });

  bindTwinEvents();

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) { loadStatus(false); loadPair(); }
  });
}

async function addSource(path, name = "", fromDialog = false) {
  try {
    const r = await api("/api/sources/add", { path, name });
    toast("Folder shared" + (r.restarted ? " · engine restarted" : ""));
    await loadStatus(false);
    if (fromDialog) $("#addDialog").close();
    return true;
  } catch (e) {
    if (fromDialog) { $("#addError").textContent = e.message; return false; }
    toast(e.message, true);
    return false;
  }
}

function openAddDialog() {
  $("#addName").value = "";
  $("#addPath").value = "";
  $("#addError").textContent = "";
  const disks = state.status?.disks || [];
  $("#diskChips").innerHTML = disks.filter(d => d.total || d.type !== "dvd").map(d => {
    const root = /^[A-Za-z]:$/.test(d.name) ? d.name + "\\" : d.name;
    const fallback = d.type === "dvd" ? "DVD drive" : d.type === "usb" ? "USB drive" : d.name;
    return `<button type="button" class="chip" data-chip="${esc(root)}">${svg("hdd")} ${esc(d.label || fallback)} (${esc(d.name)})</button>`;
  }).join("");
  const chips = $("#diskChips");
  chips.onclick = e => {
    const c = e.target.closest("[data-chip]");
    if (!c) return;
    $("#addPath").value = c.dataset.chip;
    if (!$("#addName").value) $("#addName").value = (c.textContent || "").trim();
  };
  $("#addDialog").showModal();
}

/* ---------------------------------------------------------------- boot */
function startClock() {
  const el = $("#hudClock");
  if (!el) return;
  const paint = () => {
    const d = new Date();
    el.textContent = d.toLocaleDateString(undefined, { weekday: "short", day: "2-digit", month: "short" }).toUpperCase()
      + " · " + d.toLocaleTimeString(undefined, { hour12: false });
  };
  paint();
  setInterval(paint, 1000);
}

async function boot() {
  initTheme();
  bindEvents();
  startClock();
  if (state.sort) $("#sortSelect").value = state.sort;
  if (state.layout === "grid") $("#gridBtn").classList.add("is-active"), $("#listBtn").classList.remove("is-active");


  const st = await loadStatus(false);
  if (!st) return;
  // LAN machines show up in the sidebar on every view, not just Devices.
  ensureLan().then(() => { if (state.view === "twin") twinRefreshHosts(); });

  try {
    const me = JSON.parse(localStorage.getItem("hn.pair") || "null");
    if (me && me.token) await api("/api/pair/touch", { token: me.token });
  } catch (e) { /* pairing optional */ }
  loadPair();

  const hash = (location.hash || "").replace("#", "");
  let view = VIEWS.includes(hash) ? hash : (localStorage.getItem("hn.view") || "home");
  if (!VIEWS.includes(view)) view = "home";

  if (view === "files") {
    const saved = state.path || localStorage.getItem("hn.path");
    const savedRoot = localStorage.getItem("hn.root");
    const savedName = localStorage.getItem("hn.rootName");
    state.root = savedRoot || "";
    state.rootName = savedName || "";
    if (saved) await openPath(saved);
    else {
      const first = defaultSource(st);
      if (first) openSource(first); else setView("files");
    }
  } else {
    setView(view);
  }

  setInterval(() => {
    if (document.hidden) return;
    loadStatus(true);
    ensureLan();
    if (state.view === "home") loadPair();
  }, 4000);

  checkUpdate();
  setInterval(() => { if (!document.hidden) checkUpdate(); }, 30 * 60 * 1000);

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => { /* plain http LAN: PWA needs https */ });
  }

  const shareQ = new URLSearchParams(location.search);
  if (shareQ.has("shared")) {
    const n = parseInt(shareQ.get("shared"), 10) || 0;
    history.replaceState(null, "", location.pathname + "#files");
    setView("files", false);
    setTimeout(() => toast(`${n} file${n === 1 ? "" : "s"} received from the phone`), 500);
  } else if (shareQ.has("sharerr")) {
    const why = shareQ.get("sharerr");
    history.replaceState(null, "", location.pathname + (location.hash || "#home"));
    setTimeout(() => toast(
      why === "nosource"
        ? "Share failed: no shared folder to receive the file"
        : why === "nofiles"
          ? "Nothing to upload — pick photos or files when sharing"
          : "Share failed — try again from the phone", true), 500);
  }
}

boot();
