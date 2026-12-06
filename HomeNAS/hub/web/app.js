/* ============================================================ HomeNAS v2.1 */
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
  media: { items: [], kind: "all", root: "", name: "", busy: false },
  cloudProviders: null,
  cloudLoading: false,
  pair: null,
};

const ICON = {
  dir: "folder", img: "image", vid: "video", aud: "audio", pdf: "pdf",
  arc: "archive", txt: "text", code: "code", file: "file",
};
const KIND = {
  img: new Set(["jpg", "jpeg", "png", "gif", "webp", "bmp", "heic", "avif", "svg"]),
  vid: new Set(["mp4", "webm", "mkv", "mov", "avi", "m4v"]),
  aud: new Set(["mp3", "m4a", "aac", "wav", "flac", "ogg", "opus"]),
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
function fileUrl(path, inline = true) {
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

function renderStatus(st) {
  $("#cpuChip").textContent = st.cpu + "%";
  $("#ramChip").textContent = st.memPct + "%";
  const ip = primaryIp(st);
  const phoneUrl = `http://${ip}:${st.hubPort}/`;
  $("#phoneUrl").textContent = phoneUrl;
  $("#phoneUrl2").textContent = phoneUrl;

  renderMachines(st);
  renderRailDrives(st);
  renderHome(st, phoneUrl);
  renderDrivesView(st);
  renderDevices(st);
  updateWakeLabel(st);
  fillMediaRoots(st);
  fillFileRoots(st);
}

function fillFileRoots(st) {
  const sel = $("#fileRootSel");
  if (!sel) return;
  const roots = (st.sources || []).filter(s => s.exists);
  const sig = roots.map(s => s.path + "|" + s.name).join("~");
  if (sel.dataset.sig !== sig) {
    sel.innerHTML = roots.map(s => `<option value="${esc(s.path)}">${esc(s.name)}</option>`).join("");
    sel.dataset.sig = sig;
  }
  if (state.root && roots.some(s => norm(s.path) === norm(state.root))) sel.value = state.root;
  sel.hidden = !roots.length;
}

function fillMediaRoots(st) {
  const sel = $("#mediaRootSel");
  if (!sel) return;
  const isDrive = s => /^[A-Za-z]:\\?$/.test(s.path) || /^\/(media|mnt|run\/media)\//.test(s.path);
  const isSystem = s => /^c:\\?$/i.test(s.path);
  const roots = (st.sources || []).filter(s => s.exists)
    .sort((a, b) => (isSystem(b) - isSystem(a)) || (isDrive(b) - isDrive(a)) || ((b.total || 0) - (a.total || 0)));
  const sig = roots.map(s => s.path + "|" + s.name).join("~");
  if (sel.dataset.sig !== sig) {
    const prev = sel.dataset.user ? sel.value : (state.media.root || state.root || "");
    sel.innerHTML = roots.map(s => `<option value="${esc(s.path)}">${esc(s.name)}</option>`).join("");
    sel.dataset.sig = sig;
    sel.value = roots.some(s => s.path === prev) ? prev : (roots[0]?.path || "");
  }
}

function updateWakeLabel(st) {
  const dev = otherDevices(st)[0] || (st.devices || [])[0];
  const label = dev ? "Wake " + dev.name : "Wake";
  $("#heroWakeLabel").textContent = label;
  $("#heroWakeBtn").disabled = !dev;
}

function renderMachines(st) {
  const rows = [];
  rows.push(`<button class="machine" data-machine="local" title="Open files">
    <span class="dot on"></span>
    <span class="m-text"><b>${esc(st.host)} (This PC)</b><i>${esc(st.platform === "linux" ? "Linux" : "Windows")} · ${esc(primaryIp(st))}</i></span>
  </button>`);
  otherDevices(st).forEach(d => {
    rows.push(`<button class="machine" data-machine="${esc(d.name)}" title="Wake and open device">
      <span class="dot ${d.online ? "on" : ""}"></span>
      <span class="m-text"><b>${esc(d.name)}</b><i>${d.online ? "Online" : "Asleep"} · ${esc(d.mac)}</i></span>
    </button>`);
  });
  $("#machineList").innerHTML = rows.join("");
}

function renderRailDrives(st) {
  const items = (st.disks || []).map(d => {
    const shared = (st.sources || []).some(s => norm(s.path) === norm(d.name + "\\") || norm(s.path).startsWith(norm(d.name + "\\")));
    return `<button class="drive" data-drive="${esc(d.name)}" title="${shared ? "Browse" : "Echo in Drives tab"}">
      <span class="d-icon">${svg("hdd")}</span>
      <span class="d-text"><b>${esc(d.label || "Local Disk")} (${esc(d.name)})</b><i>${fmtBytes(d.free)} free of ${fmtBytes(d.total)}</i></span>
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
    `<button class="chip" data-source="${esc(s.path)}">${svg("folder")} ${esc(s.name)}</button>`).join("");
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

/* ---------------------------------------------------------------- views */
const VIEWS = ["home", "files", "media", "drives", "devices"];
function setView(name, push = true) {
  if (!VIEWS.includes(name)) name = "home";
  state.view = name;
  document.body.dataset.view = name;
  $$(".tab").forEach(t => t.classList.toggle("is-active", t.dataset.view === name));
  VIEWS.forEach(v => $("#view-" + v).classList.toggle("is-active", v === name));
  if (push) history.replaceState(null, "", "#" + name);
  localStorage.setItem("hn.view", name);
  if (name === "files" && !state.path) {
    const first = (state.status?.sources || []).find(s => s.exists);
    if (first) openSource(first);
  } else if (name === "files" && !state.entries.length && !state.loading) {
    openPath(state.path, state.rootName);
  }
  if (name === "media") {
    $("#mediaWhere").textContent = state.media.items.length
      ? `${state.media.items.length} items from ${state.media.name}`
      : "Scan a drive to collect photos, videos and audio in one wall.";
  }
  if (name === "drives" && state.status) renderDrivesView(state.status);
  if (name === "devices" && state.status) renderDevices(state.status);
}

/* ---------------------------------------------------------------- files */
function openSource(src) {
  openPath(src.path, src.name);
}

async function openPath(path, name = "") {
  state.loading = true;
  try {
    const data = await api("/api/fs/list?path=" + enc(path));
    state.path = data.path;
    state.root = data.root;
    state.rootName = data.rootName || name || data.root;
    state.entries = data.entries || [];
    state.search = "";
    $("#searchInput").value = "";
    localStorage.setItem("hn.path", state.path);
    localStorage.setItem("hn.root", state.root);
    localStorage.setItem("hn.rootName", state.rootName);
    if ($("#fileRootSel")) $("#fileRootSel").value = state.root;
    setView("files", false);
    history.replaceState(null, "", "#files");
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
  const totalSize = rows.reduce((a, e) => a + (e.size || 0), 0);
  $("#fileMeta").textContent = `${rows.length} item${rows.length === 1 ? "" : "s"} · ${fmtBytes(totalSize)}`;
  $("#fileEmpty").hidden = rows.length > 0;
  $("#fileList").hidden = state.layout !== "list" || rows.length === 0;
  $("#fileGrid").hidden = state.layout !== "grid" || rows.length === 0;
  $("#listBtn").classList.toggle("is-active", state.layout === "list");
  $("#gridBtn").classList.toggle("is-active", state.layout === "grid");
  if (!rows.length) return;

  if (state.layout === "list") {
    $("#fileList").innerHTML = `
      <div class="ft-head"><span>Name</span><span>Size</span><span>Modified</span><span></span></div>` +
      rows.map(e => {
        const k = kindOf(e);
        return `<div class="ft-row" data-path="${esc(e.path)}" data-dir="${e.dir ? 1 : 0}" data-name="${esc(e.name)}">
          <div class="ft-name">
            <span class="f-ico ${k}">${svg(ICON[k])}</span>
            <button data-open="${esc(e.path)}" data-kind="${e.dir ? "dir" : "file"}">${esc(e.name)}</button>
          </div>
          <span class="ft-size">${e.dir ? "—" : fmtBytes(e.size)}</span>
          <span class="ft-date">${fmtDate(e.mtime)}</span>
          <div class="ft-actions">
            ${e.dir ? "" : `<a class="icon-btn" href="${fileUrl(e.path, false)}" title="Download">${svg("download")}</a>`}
            <button class="icon-btn" data-act="rename" title="Rename">${svg("pencil")}</button>
            <button class="icon-btn danger" data-act="delete" title="Delete">${svg("trash")}</button>
          </div>
        </div>`;
      }).join("");
  } else {
    $("#fileGrid").innerHTML = rows.map(e => {
      const k = kindOf(e);
      const thumb = k === "img"
        ? `<img src="${fileUrl(e.path)}" alt="" loading="lazy">`
        : svg(ICON[k]);
      return `<div class="f-tile" data-path="${esc(e.path)}" data-dir="${e.dir ? 1 : 0}" data-name="${esc(e.name)}">
        <div class="thumb${k === "img" ? "" : " f-ico " + k}">${thumb}</div>
        <button class="t-name" data-open="${esc(e.path)}" data-kind="${e.dir ? "dir" : "file"}">${esc(e.name)}</button>
        <span class="t-meta">${e.dir ? "Folder" : fmtBytes(e.size)} · ${fmtDate(e.mtime)}</span>
        <div class="t-actions">
          ${e.dir ? "" : `<a class="icon-btn" href="${fileUrl(e.path, false)}" title="Download">${svg("download")}</a>`}
          <button class="icon-btn" data-act="rename" title="Rename">${svg("pencil")}</button>
          <button class="icon-btn danger" data-act="delete" title="Delete">${svg("trash")}</button>
        </div>
      </div>`;
    }).join("");
  }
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

async function renameEntry(entry) {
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
async function preview(entry) {
  const k = kindOf(entry);
  $("#pvName").textContent = entry.name;
  $("#pvMeta").textContent = `${entry.dir ? "Folder" : fmtBytes(entry.size)} · ${fmtDate(entry.mtime)}`;
  $("#pvDownload").href = fileUrl(entry.path, false);
  $("#pvDownload").style.display = entry.dir ? "none" : "";
  const body = $("#pvBody");
  const url = fileUrl(entry.path, true);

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
      const t = await api("/api/fs/text?path=" + enc(entry.path));
      body.innerHTML = `<pre>${esc(t.text)}${t.truncated ? "\n\n… truncated preview" : ""}</pre>`;
    } catch (e) {
      body.innerHTML = `<div class="pv-none">${svg("file")}<b>No preview</b><a href="${url}">Open file</a></div>`;
    }
  } else {
    body.innerHTML = `<div class="pv-none">${svg(ICON[k] || "file")}<b>No inline preview</b>
      <span>${esc(entry.name)}</span><a href="${fileUrl(entry.path, false)}">Download instead</a></div>`;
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
  const files = Array.from(fileList);
  if (!files.length) return;
  const made = new Set();
  const total = files.reduce((a, f) => a + f.size, 0);
  let done = 0;
  $("#uploadStatus").hidden = false;
  $("#uploadBar").style.width = "0%";

  for (let i = 0; i < files.length; i++) {
    const f = files[i];
    try {
      let dir = state.path;
      if (keepTree && f.webkitRelativePath) {
        const segs = f.webkitRelativePath.split("/").slice(0, -1);
        dir = await ensureRemoteDir(state.path, segs, made);
      }
      await uploadOne(f, dir, (loaded) => {
        const pct = total ? Math.round(100 * (done + loaded) / total) : 0;
        $("#uploadBar").style.width = pct + "%";
        $("#uploadText").textContent = `Uploading ${i + 1}/${files.length} · ${f.name}`;
      });
      done += f.size;
    } catch (e) {
      toast(`Upload failed: ${f.name} — ${e.message}`, true);
    }
  }
  $("#uploadStatus").hidden = true;
  toast(`Uploaded ${files.length} file${files.length === 1 ? "" : "s"}`);
  await openPath(state.path);
}

function uploadOne(file, dir, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const url = `/api/fs/upload?dir=${enc(dir)}&name=${enc(file.name)}`;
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

async function scanMedia() {
  if (state.media.busy) return;
  const sel = $("#mediaRootSel");
  const root = (sel && sel.value) || state.root ||
    (state.status?.sources || []).find(s => s.exists)?.path;
  if (!root) { toast("Add a shared drive first", true); return; }
  state.media.busy = true;
  const btn = $("#scanBtn");
  btn.disabled = true;
  const name = sel && sel.selectedIndex >= 0 ? sel.options[sel.selectedIndex].text
    : (state.root ? state.rootName : root);
  state.media.root = root;
  state.media.name = name;
  $("#mediaWhere").textContent = `Scanning ${name}…`;
  $("#mediaGrid").classList.add("scanning");
  try {
    const data = await api("/api/media?root=" + enc(root) + "&kind=all");
    state.media.items = data.items || [];
    $("#mediaWhere").textContent = state.media.items.length
      ? `${state.media.items.length} media items found in ${name}`
      : `No photos, videos or audio found in ${name} — try another drive`;
    renderMedia();
  } catch (e) {
    toast(e.message, true);
    $("#mediaWhere").textContent = "Scan failed. Pick a shared drive above.";
  } finally {
    state.media.busy = false;
    btn.disabled = false;
    $("#mediaGrid").classList.remove("scanning");
  }
}

function renderMedia() {
  const items = state.media.items.filter(it =>
    state.media.kind === "all" || mediaKindOf((it.ext || "").toLowerCase()) === state.media.kind);
  $("#mediaEmpty").hidden = items.length > 0;
  if (items.length) {
    $("#mediaWhere").textContent = items.length > 240
      ? `${items.length} media items in ${state.media.name} · showing first 240`
      : `${items.length} media items in ${state.media.name}`;
  }
  if (!items.length) {
    const label = { all: "photos, videos or audio", photo: "photos", video: "videos", audio: "audio" }[state.media.kind];
    if (state.media.name) {
      $("#mediaEmptyTitle").textContent = "No " + label + " in this scan";
      $("#mediaEmptyText").textContent = `${state.media.name} returned no ${label}. Pick another drive above and scan again.`;
    }
  }
  $("#mediaGrid").innerHTML = items.slice(0, 240).map(it => {
    const ext = (it.ext || "").toLowerCase();
    const kind = MEDIA_ICON(ext);
    const body = kind === "photo"
      ? `<img src="${fileUrl(it.path)}" alt="" loading="lazy">`
      : `<div class="m-fallback">${svg(kind === "video" ? "video" : "audio", "i big")}</div>`;
    return `<div class="m-tile" data-media="${esc(it.path)}" data-name="${esc(it.name)}" data-size="${it.size}" data-mtime="${it.mtime}" data-ext="${esc(ext)}">
      ${body}<span class="m-kind">${kind === "photo" ? "Photo" : kind === "video" ? "Video" : "Audio"}</span>
      <span class="m-cap">${esc(it.name)}</span>
    </div>`;
  }).join("");
}
function MEDIA_ICON(ext) {
  if (KIND.img.has(ext)) return "photo";
  if (KIND.vid.has(ext)) return "video";
  return "audio";
}

/* ---------------------------------------------------------------- drives */
function renderDrivesView(st) {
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

  $("#sourceList").innerHTML = sources.map(s =>
    `<div class="source-row">
      <span class="d-icon">${svg("folder")}</span>
      <span class="sr-text"><b>${esc(s.name)}</b><i>${esc(s.path)} · ${fmtBytes(s.free)} free</i></span>
      <span style="display:flex;gap:4px">
        <button class="icon-btn small" data-browse="${esc(s.path)}" title="Open">${svg("chev-r")}</button>
        <button class="icon-btn small danger" data-removesource="${esc(s.path)}" title="Remove">${svg("x")}</button>
      </span>
    </div>`).join("") || `<p class="fine">No shared folders yet. Add one above.</p>`;

  if (state.cloudProviders) renderCloud(st);
  else loadCloud(st);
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
  const cards = [];
  cards.push(`<article class="dev-card">
    <div class="dev-top">
      <span class="dev-name">${svg("desktop")}<b>${esc(st.host)}</b></span>
      <span class="state on">Online</span>
    </div>
    <span class="dev-meta">This PC · ${esc(primaryIp(st))} · ${esc(st.os)}</span>
    <div class="dev-actions">
      <button class="btn small" data-browse-first>Browse drives</button>
    </div>
  </article>`);

  (otherDevices(st)).forEach(d => {
    cards.push(`<article class="dev-card">
      <div class="dev-top">
        <span class="dev-name">${svg("desktop")}<b>${esc(d.name)}</b></span>
        <span class="state ${d.online ? "on" : "off"}">${d.online ? "Online" : "Asleep"}</span>
      </div>
      <span class="dev-meta">${esc(d.mac)}</span>
      <div class="dev-actions">
        <button class="btn small btn-primary" data-wake="${esc(d.name)}">${svg("power")} Wake</button>
        <button class="btn small" data-browse-device="${esc(d.name)}">Browse files</button>
      </div>
    </article>`);
  });
  $("#deviceCards").innerHTML = cards.join("");
}

/* ---------------------------------------------------------------- wake */
async function wakeDevice(name) {
  try {
    const r = await api("/api/wake", { name });
    toast("Magic packet sent to " + ((r.woken || []).join(", ") || name));
  } catch (e) { toast(e.message, true); }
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
      <button class="btn small danger" data-pair-forget="${esc(d.id)}">Forget</button>
    </div>`).join("");
}

async function loadPair() {
  try {
    const d = await api("/api/pair");
    state.pair = d;
    $("#pairCode").textContent = d.code;
    $("#pairUrl").textContent = d.url;
    drawPairQr(d.url);
    renderPairDevices(d.devices || []);
  } catch (e) {
    $("#pairUrl").textContent = "Pairing unavailable — restart HomeNAS";
  }
}

async function forgetPair(id) {
  try {
    const r = await api("/api/pair/forget", { id });
    renderPairDevices(r.devices || []);
    toast("Phone removed from the paired list");
  } catch (e) { toast(e.message, true); }
}

/* ---------------------------------------------------------------- events */
function bindEvents() {
  $("#tabs").addEventListener("click", e => {
    const t = e.target.closest(".tab");
    if (t) setView(t.dataset.view);
  });
  $$("[data-go]").forEach(b => b.addEventListener("click", () => setView(b.dataset.go)));

  $("#themeBtn").addEventListener("click", () => {
    applyTheme(document.documentElement.dataset.theme === "light" ? "dark" : "light");
  });
  $("#guideBtn").addEventListener("click", () => window.open("/guide", "_blank"));

  $("#railRefresh").addEventListener("click", () => loadStatus(false));
  $("#railDrives").addEventListener("click", () => loadStatus(false));
  $("#rescanBtn").addEventListener("click", async () => {
    await loadStatus(false);
    toast("Drive list refreshed");
  });

  $("#phoneCard").addEventListener("click", () => copyText($("#phoneUrl").textContent));
  $("#phoneCopy2").addEventListener("click", () => copyText($("#phoneUrl2").textContent));
  $("#copyLinkBtn").addEventListener("click", () => copyText($("#phoneUrl").textContent));
  $("#pairCopy").addEventListener("click", () => copyText($("#pairUrl").textContent));
  $("#pairDevices").addEventListener("click", e => {
    const b = e.target.closest("[data-pair-forget]");
    if (b) forgetPair(b.dataset.pairForget);
  });

  $("#machineList").addEventListener("click", e => {
    const m = e.target.closest("[data-machine]");
    if (!m) return;
    if (m.dataset.machine === "local") {
      const first = (state.status?.sources || []).find(s => s.exists);
      if (first) openSource(first); else setView("files");
    } else setView("devices");
  });
  $("#driveList").addEventListener("click", e => {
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
    if (c) openPath(c.dataset.crumb);
  });

  ["#fileList", "#fileGrid"].forEach(sel => {
    $(sel).addEventListener("click", async e => {
      const del = e.target.closest("[data-act='delete']");
      if (del) { const row = del.closest("[data-path]"); return deleteEntry({ name: row.dataset.name, path: row.dataset.path, dir: row.dataset.dir === "1" }); }
      const ren = e.target.closest("[data-act='rename']");
      if (ren) { const row = ren.closest("[data-path]"); return renameEntry({ name: row.dataset.name, path: row.dataset.path, dir: row.dataset.dir === "1" }); }
      const dl = e.target.closest("a[href]");
      if (dl) return;
      const open = e.target.closest("[data-open]");
      if (open) {
        if (open.dataset.kind === "dir") return openPath(open.dataset.open);
        const row = open.closest("[data-path]");
        const entry = state.entries.find(x => x.path === row.dataset.path);
        if (entry) return preview(entry);
      }
      const row = e.target.closest("[data-path]");
      if (row && e.detail >= 2) {
        if (row.dataset.dir === "1") openPath(row.dataset.path);
        else {
          const entry = state.entries.find(x => x.path === row.dataset.path);
          if (entry) preview(entry);
        }
      }
    });
  });

  $("#newFolderBtn").addEventListener("click", async () => {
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

  $("#scanBtn").addEventListener("click", scanMedia);
  $("#mediaRootSel").addEventListener("change", e => { e.target.dataset.user = "1"; });
  $("#mediaFilter").addEventListener("click", e => {
    const chip = e.target.closest("[data-kind]");
    if (!chip) return;
    state.media.kind = chip.dataset.kind;
    $$("#mediaFilter .chip").forEach(c => c.classList.toggle("is-active", c === chip));
    renderMedia();
  });
  $("#mediaGrid").addEventListener("click", e => {
    const tile = e.target.closest("[data-media]");
    if (!tile) return;
    preview({
      name: tile.dataset.name, path: tile.dataset.media, dir: false,
      size: Number(tile.dataset.size), mtime: Number(tile.dataset.mtime), ext: tile.dataset.ext,
    });
  });

  $("#driveCards").addEventListener("click", async e => {
    const b = e.target.closest("[data-browse]");
    if (b) return openPath(b.dataset.browse);
    const a = e.target.closest("[data-addsource]");
    if (a) return addSource(a.dataset.addsource, a.dataset.addname);
    const c = e.target.closest("[data-card-open]");
    if (c) return openPath(c.dataset.cardOpen);
  });
  $("#sourceList").addEventListener("click", async e => {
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
    const w = e.target.closest("[data-wake]");
    if (w) return wakeDevice(w.dataset.wake);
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
    }
  });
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

  $("#restartBtn").addEventListener("click", async () => {
    try {
      await api("/api/server/restart", {});
      toast("File engine restarted");
      await loadStatus(false);
    } catch (e) { toast(e.message, true); }
  });

  $$("[data-close]").forEach(b => b.addEventListener("click", () => b.closest("dialog").close()));
  $("#previewDialog").addEventListener("click", e => {
    if (e.target === $("#previewDialog")) $("#previewDialog").close();
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) loadStatus(false);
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
async function boot() {
  initTheme();
  bindEvents();
  if (state.sort) $("#sortSelect").value = state.sort;
  if (state.layout === "grid") $("#gridBtn").classList.add("is-active"), $("#listBtn").classList.remove("is-active");


  const st = await loadStatus(false);
  if (!st) return;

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

  setInterval(() => { if (!document.hidden) loadStatus(true); }, 4000);
}

boot();
