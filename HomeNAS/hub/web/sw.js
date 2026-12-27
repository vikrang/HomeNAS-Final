/* HomeNAS service worker: offline shell + Android share-sheet uploads. */
const CACHE = "hn-shell-v13";
const SHELL = [
  "/", "/index.html", "/app.js", "/style.css", "/favicon.svg",
  "/manifest.webmanifest", "/icon-192.png", "/icon-512.png",
];

self.addEventListener("install", event => {
  event.waitUntil(
    caches.open(CACHE)
      .then(cache => cache.addAll(SHELL))
      .then(() => self.skipWaiting())
      .catch(() => self.skipWaiting())
  );
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

async function handleShare(request) {
  try {
    const form = await request.formData();
    const files = form.getAll("files").filter(f => f && f.name);
    if (!files.length) {
      return Response.redirect(new URL("/?sharerr=nofiles", self.location.origin), 303);
    }
    const st = await (await fetch("/api/status", { cache: "no-store" })).json();
    const source = (st.sources || []).find(s => s.exists);
    if (!source) {
      return Response.redirect(new URL("/?sharerr=nosource", self.location.origin), 303);
    }
    let done = 0;
    for (const file of files) {
      const q = new URLSearchParams({ dir: source.path, name: file.name || "shared-file" });
      const res = await fetch("/api/fs/upload?" + q.toString(), {
        method: "POST",
        headers: { "X-HomeNAS": "1", "Content-Type": "application/octet-stream" },
        body: file,
      });
      if (res.ok) done++;
    }
    const target = new URL("/?shared=" + done, self.location.origin);
    target.searchParams.set("dir", source.path);
    return Response.redirect(target.toString(), 303);
  } catch (e) {
    return Response.redirect(new URL("/?sharerr=failed", self.location.origin), 303);
  }
}

self.addEventListener("fetch", event => {
  const url = new URL(event.request.url);
  if (event.request.method === "POST" && url.pathname === "/share") {
    event.respondWith(handleShare(event.request));
    return;
  }
  if (event.request.method !== "GET" || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/") || url.pathname === "/app.apk" || url.pathname.startsWith("/download/")) {
    return; // always live
  }
  if (event.request.mode === "navigate") {
    event.respondWith(
      fetch(event.request)
        .then(res => {
          const copy = res.clone();
          caches.open(CACHE).then(c => c.put("/", copy)).catch(() => {});
          return res;
        })
        .catch(() => caches.match("/"))
    );
    return;
  }
  event.respondWith(
    caches.match(event.request).then(hit => {
      if (hit) return hit;
      return fetch(event.request).then(res => {
        if (res.ok) {
          const copy = res.clone();
          caches.open(CACHE).then(c => c.put(event.request, copy)).catch(() => {});
        }
        return res;
      });
    })
  );
});
