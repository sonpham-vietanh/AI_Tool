/* ==========================================================================
   Sách Nói — Tôi Luyện | PWA Service Worker
   Shell caching + Offline Audio Cache with RFC 7233 HTTP 206 Range Support
   ========================================================================== */

const SHELL_CACHE = "bth-shell-v1";
const AUDIO_CACHE = "bth-offline-audio-v1";

const SHELL_ASSETS = [
  "/listen",
  "/manifest.webmanifest",
  "/assets/listen.css",
  "/assets/listen.js",
  "/assets/offline_audio.js",
  "/assets/icon-audiobook.svg",
];

// --------------------------------------------------------------------------
// Install: pre-cache shell assets resiliently (individual failures tolerated)
// --------------------------------------------------------------------------
self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(SHELL_CACHE);
      await Promise.allSettled(
        SHELL_ASSETS.map(async (assetUrl) => {
          try {
            const req = new Request(assetUrl, { cache: "reload" });
            const res = await fetch(req);
            if (res && res.ok) {
              await cache.put(assetUrl, res);
            }
          } catch (_) {
            // Tolerate individual asset fetch failure so SW install never breaks
          }
        })
      );
      await self.skipWaiting();
    })()
  );
});

// --------------------------------------------------------------------------
// Activate: prune older shell caches while ALWAYS preserving offline audio
// --------------------------------------------------------------------------
self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      await Promise.all(
        keys.map((key) => {
          if (key === AUDIO_CACHE) return Promise.resolve();
          if (key.startsWith("bth-shell-") && key !== SHELL_CACHE) {
            return caches.delete(key);
          }
          return Promise.resolve();
        })
      );
      await self.clients.claim();
    })()
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") {
    self.skipWaiting();
  }
});

// --------------------------------------------------------------------------
// Helpers: route matching & HTTP Range parsing for cached audio scrubbing
// --------------------------------------------------------------------------
function isOfflineMediaRequest(pathname) {
  if (pathname.startsWith("/api/audio/")) return true;
  if (/^\/api\/books\/[^/]+\/cover\/?$/.test(pathname)) return true;
  if (/^\/api\/books\/.+\/(sync|stream)\/?$/.test(pathname)) return true;
  return false;
}

function isListenNavigation(request, pathname) {
  return (
    request.mode === "navigate" &&
    (pathname === "/listen" || pathname.startsWith("/listen/"))
  );
}

function isListenStaticAsset(pathname) {
  if (pathname === "/manifest.webmanifest") return true;
  if (pathname === "/assets/offline_audio.js") return true;
  if (pathname === "/assets/icon-audiobook.svg") return true;
  if (pathname.startsWith("/assets/listen.")) return true;
  return false;
}

function parseRangeHeader(rangeHeader, totalSize) {
  if (!rangeHeader || !rangeHeader.toLowerCase().startsWith("bytes=")) {
    return null;
  }

  const firstSpec = rangeHeader.slice(6).split(",")[0].trim();
  const dashIdx = firstSpec.indexOf("-");
  if (dashIdx === -1) return null;

  if (totalSize <= 0) {
    return { unsatisfiable: true };
  }

  const startStr = firstSpec.slice(0, dashIdx).trim();
  const endStr = firstSpec.slice(dashIdx + 1).trim();

  let start;
  let end;

  if (startStr === "") {
    // Suffix range: bytes=-<length>
    const suffix = Number.parseInt(endStr, 10);
    if (!Number.isFinite(suffix) || suffix <= 0) {
      return { unsatisfiable: true };
    }
    start = Math.max(0, totalSize - suffix);
    end = totalSize - 1;
  } else {
    start = Number.parseInt(startStr, 10);
    if (!Number.isFinite(start) || start < 0 || start >= totalSize) {
      return { unsatisfiable: true };
    }
    if (endStr === "") {
      end = totalSize - 1;
    } else {
      end = Number.parseInt(endStr, 10);
      if (!Number.isFinite(end) || end < start) {
        return { unsatisfiable: true };
      }
      end = Math.min(end, totalSize - 1);
    }
  }

  return { start, end, unsatisfiable: false };
}

async function buildRangeResponse(cachedResponse, rangeHeader, pathname) {
  const fullBuffer = await cachedResponse.arrayBuffer();
  const totalSize = fullBuffer.byteLength;
  const parsed = parseRangeHeader(rangeHeader, totalSize);

  if (!parsed) {
    // Unrecognized range format -> return full cached response
    const fallbackHeaders = new Headers(cachedResponse.headers);
    fallbackHeaders.set("Accept-Ranges", "bytes");
    fallbackHeaders.set("Content-Length", String(totalSize));
    return new Response(fullBuffer, {
      status: 200,
      statusText: "OK",
      headers: fallbackHeaders,
    });
  }

  if (parsed.unsatisfiable) {
    return new Response(null, {
      status: 416,
      statusText: "Range Not Satisfiable",
      headers: {
        "Content-Range": `bytes */${totalSize}`,
        "Accept-Ranges": "bytes",
      },
    });
  }

  const chunk = fullBuffer.slice(parsed.start, parsed.end + 1);
  const headers = new Headers();
  const contentType =
    cachedResponse.headers.get("Content-Type") ||
    (pathname.startsWith("/api/audio/")
      ? "audio/mpeg"
      : "application/octet-stream");

  headers.set("Content-Type", contentType);
  headers.set("Content-Range", `bytes ${parsed.start}-${parsed.end}/${totalSize}`);
  headers.set("Content-Length", String(chunk.byteLength));
  headers.set("Accept-Ranges", "bytes");

  const etag = cachedResponse.headers.get("ETag");
  if (etag) headers.set("ETag", etag);
  const lastMod = cachedResponse.headers.get("Last-Modified");
  if (lastMod) headers.set("Last-Modified", lastMod);

  return new Response(chunk, {
    status: 206,
    statusText: "Partial Content",
    headers,
  });
}

async function handleOfflineMedia(request, pathname) {
  const cache = await caches.open(AUDIO_CACHE);
  const cached = await cache.match(request.url, { ignoreVary: true });

  if (cached) {
    const rangeHeader = request.headers.get("range");
    if (rangeHeader) {
      return buildRangeResponse(cached, rangeHeader, pathname);
    }
    return cached;
  }

  return fetch(request);
}

async function handleListenNavigation(request) {
  const cache = await caches.open(SHELL_CACHE);
  try {
    const networkRes = await fetch(request);
    if (networkRes && networkRes.ok) {
      cache.put("/listen", networkRes.clone()).catch(() => {});
    }
    return networkRes;
  } catch (_) {
    const cachedExact = await cache.match(request.url, { ignoreVary: true });
    if (cachedExact) return cachedExact;
    const cachedShell = await cache.match("/listen", { ignoreVary: true });
    if (cachedShell) return cachedShell;

    return new Response(
      "<!doctype html><html lang=\"vi\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>Sách Nói — Offline</title><style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#111215;color:#f3efe6;font-family:system-ui,sans-serif;text-align:center;padding:24px}h1{color:#d99b38;font-size:1.25rem;margin-bottom:8px}p{opacity:.8;max-width:360px;line-height:1.5}</style></head><body><main><h1>Không có kết nối mạng</h1><p>Vui lòng kết nối lại internet ít nhất một lần để tải giao diện Sách Nói về máy.</p></main></body></html>",
      {
        status: 503,
        statusText: "Service Unavailable",
        headers: { "Content-Type": "text/html; charset=utf-8" },
      }
    );
  }
}

async function handleStaleWhileRevalidate(event, request) {
  const cache = await caches.open(SHELL_CACHE);
  const cached = await cache.match(request, { ignoreVary: true });

  const revalidate = fetch(request)
    .then((networkRes) => {
      if (networkRes && networkRes.ok) {
        cache.put(request, networkRes.clone()).catch(() => {});
      }
      return networkRes;
    })
    .catch((err) => {
      if (cached) return cached;
      throw err;
    });

  if (cached) {
    event.waitUntil(revalidate.catch(() => {}));
    return cached;
  }

  return revalidate;
}

// --------------------------------------------------------------------------
// Fetch router
// --------------------------------------------------------------------------
self.addEventListener("fetch", (event) => {
  const { request } = event;

  // Never intercept POST/PUT/DELETE/PATCH or non-GET mutations
  if (request.method !== "GET") return;

  let url;
  try {
    url = new URL(request.url);
  } catch (_) {
    return;
  }

  // Only handle same-origin requests
  if (url.origin !== self.location.origin) return;

  // Never intercept /api/jobs requests
  if (url.pathname === "/api/jobs" || url.pathname.startsWith("/api/jobs/")) {
    return;
  }

  if (isOfflineMediaRequest(url.pathname)) {
    event.respondWith(handleOfflineMedia(request, url.pathname));
    return;
  }

  if (isListenNavigation(request, url.pathname)) {
    event.respondWith(handleListenNavigation(request));
    return;
  }

  if (isListenStaticAsset(url.pathname)) {
    event.respondWith(handleStaleWhileRevalidate(event, request));
  }
});
