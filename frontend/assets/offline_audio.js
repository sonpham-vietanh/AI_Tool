/* ==========================================================================
   Sách Nói — Tôi Luyện | Offline Audio Engine (Zero Dependencies)
   Pure browser Cache API ("bth-offline-audio-v1") + localStorage metadata
   Exposes: window.BTHOfflineAudio
   ========================================================================== */
(() => {
  "use strict";

  const AUDIO_CACHE = "bth-offline-audio-v1";
  const META_KEY = "bth_offline_books_v1";

  function isSupported() {
    return Boolean(typeof window !== "undefined" && "caches" in window && window.caches);
  }

  function toAbsoluteUrl(url) {
    if (!url || typeof url !== "string") return "";
    try {
      return new URL(url, window.location.origin).href;
    } catch (_) {
      return url;
    }
  }

  function createAbortError() {
    if (typeof DOMException === "function") {
      return new DOMException("Offline download was cancelled.", "AbortError");
    }
    const err = new Error("Offline download was cancelled.");
    err.name = "AbortError";
    return err;
  }

  function readMeta() {
    try {
      const raw = window.localStorage.getItem(META_KEY);
      if (!raw) return {};
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === "object" && !Array.isArray(parsed)
        ? parsed
        : {};
    } catch (_) {
      return {};
    }
  }

  function writeMeta(meta) {
    try {
      window.localStorage.setItem(META_KEY, JSON.stringify(meta));
    } catch (err) {
      console.warn("[BTHOfflineAudio] Failed to persist offline metadata:", err);
    }
  }

  async function registerSW() {
    if (
      typeof navigator === "undefined" ||
      !("serviceWorker" in navigator) ||
      !navigator.serviceWorker
    ) {
      return null;
    }
    try {
      return await navigator.serviceWorker.register("/sw.js", { scope: "/" });
    } catch (err) {
      console.warn("[BTHOfflineAudio] Service Worker registration failed:", err);
      return null;
    }
  }

  function getOfflineMeta() {
    return readMeta();
  }

  function isBookOffline(bookId) {
    if (bookId === null || bookId === undefined || bookId === "") return false;
    const meta = readMeta();
    const entry = meta[String(bookId)];
    return Boolean(entry && Array.isArray(entry.urls) && entry.urls.length > 0);
  }

  async function isChapterOffline(_bookId, streamUrl) {
    if (!isSupported() || !streamUrl) return false;
    try {
      const cache = await window.caches.open(AUDIO_CACHE);
      const match = await cache.match(toAbsoluteUrl(streamUrl), {
        ignoreVary: true,
      });
      return Boolean(match);
    } catch (_) {
      return false;
    }
  }

  function extractReadyChapters(book) {
    const raw = Array.isArray(book && book.chapters)
      ? book.chapters
      : Array.isArray(book && book.audiobook && book.audiobook.chapters)
        ? book.audiobook.chapters
        : [];

    return raw.filter((ch) => {
      if (!ch || !ch.stream_url) return false;
      if (ch.status === undefined || ch.status === null || ch.status === "") {
        return true;
      }
      return ch.status === "ready" || ch.status === "done" || ch.ready === true;
    });
  }

  function normalizeSaveArgs(onProgressOrOpts, signalOrOpts) {
    let onProgress = null;
    let signal = null;

    if (typeof onProgressOrOpts === "function") {
      onProgress = onProgressOrOpts;
    } else if (onProgressOrOpts && typeof onProgressOrOpts === "object") {
      if (typeof onProgressOrOpts.onProgress === "function") {
        onProgress = onProgressOrOpts.onProgress;
      }
      if (onProgressOrOpts.signal) {
        signal = onProgressOrOpts.signal;
      }
    }

    if (signalOrOpts) {
      if (typeof AbortSignal !== "undefined" && signalOrOpts instanceof AbortSignal) {
        signal = signalOrOpts;
      } else if (typeof signalOrOpts === "object" && "aborted" in signalOrOpts) {
        signal = signalOrOpts;
      } else if (typeof signalOrOpts === "object" && signalOrOpts.signal) {
        signal = signalOrOpts.signal;
      }
    }

    return { onProgress, signal };
  }

  function collectUsedUrls(meta, excludeBookId) {
    const used = new Set();
    const excludeKey =
      excludeBookId !== null && excludeBookId !== undefined
        ? String(excludeBookId)
        : null;

    for (const [id, entry] of Object.entries(meta)) {
      if (excludeKey !== null && id === excludeKey) continue;
      if (entry && Array.isArray(entry.urls)) {
        for (const u of entry.urls) {
          used.add(toAbsoluteUrl(u));
        }
      }
    }
    return used;
  }

  async function saveBookOffline(book, onProgressOrOpts, signalOrOpts) {
    if (!isSupported()) {
      throw new Error("Trình duyệt không hỗ trợ lưu trữ offline (Cache API).");
    }
    if (!book || typeof book !== "object") {
      throw new Error("Thông tin sách không hợp lệ.");
    }

    const bookId = String(book.id ?? book.job_id ?? book.book_id ?? "").trim();
    if (!bookId) {
      throw new Error("Thiếu mã định danh sách để lưu offline.");
    }

    const { onProgress, signal } = normalizeSaveArgs(
      onProgressOrOpts,
      signalOrOpts
    );

    const checkAborted = () => {
      if (signal && signal.aborted) {
        throw createAbortError();
      }
    };

    const readyChapters = extractReadyChapters(book);
    if (readyChapters.length === 0) {
      throw new Error("Sách chưa có chương audio nào sẵn sàng để tải offline.");
    }

    const tasks = [];
    const seenUrls = new Set();

    const addTask = (rawUrl, label, optional) => {
      const absUrl = toAbsoluteUrl(rawUrl);
      if (!absUrl || seenUrls.has(absUrl)) return;
      seenUrls.add(absUrl);
      tasks.push({ url: absUrl, label, optional: Boolean(optional) });
    };

    if (book.cover_url) {
      addTask(book.cover_url, "Ảnh bìa", true);
    }

    readyChapters.forEach((ch, idx) => {
      const chapterLabel =
        ch.title || `Chương ${ch.index !== undefined ? ch.index : idx + 1}`;
      addTask(ch.stream_url, chapterLabel, false);
      if (ch.has_sync && ch.sync_url) {
        addTask(ch.sync_url, `${chapterLabel} (đồng bộ chữ)`, true);
      }
    });

    const total = tasks.length;
    const emitProgress = (done, currentTitle) => {
      if (typeof onProgress !== "function") return;
      const percent = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
      try {
        onProgress({ done, total, percent, currentTitle: currentTitle || "" });
      } catch (_) {}
    };

    checkAborted();

    const cache = await window.caches.open(AUDIO_CACHE);
    const metaBefore = readMeta();
    const otherBooksUrls = collectUsedUrls(metaBefore, bookId);
    const prevEntry = metaBefore[bookId];
    const prevBookUrls = new Set(
      prevEntry && Array.isArray(prevEntry.urls)
        ? prevEntry.urls.map(toAbsoluteUrl)
        : []
    );

    const savedUrls = [];
    const newlyWrittenUrls = [];
    let totalBytes = 0;
    let done = 0;

    emitProgress(0, tasks[0] ? tasks[0].label : "");

    try {
      for (const task of tasks) {
        checkAborted();
        emitProgress(done, task.label);

        const res = await fetch(task.url, {
          method: "GET",
          credentials: "same-origin",
          cache: "no-store",
          signal: signal || undefined,
        });

        if (!res.ok) {
          if (task.optional) {
            done += 1;
            emitProgress(done, task.label);
            continue;
          }
          throw new Error(`Không thể tải "${task.label}" (HTTP ${res.status}).`);
        }

        const buf = await res.arrayBuffer();
        checkAborted();

        const byteLength = buf.byteLength;
        const headers = new Headers();
        const contentType = res.headers.get("Content-Type");
        if (contentType) headers.set("Content-Type", contentType);
        const etag = res.headers.get("ETag");
        if (etag) headers.set("ETag", etag);
        const lastMod = res.headers.get("Last-Modified");
        if (lastMod) headers.set("Last-Modified", lastMod);
        headers.set("Content-Length", String(byteLength));
        headers.set("Accept-Ranges", "bytes");

        const cacheableResponse = new Response(buf, {
          status: 200,
          statusText: "OK",
          headers,
        });

        await cache.put(task.url, cacheableResponse);

        savedUrls.push(task.url);
        if (!prevBookUrls.has(task.url)) {
          newlyWrittenUrls.push(task.url);
        }
        totalBytes += byteLength;
        done += 1;
        emitProgress(done, task.label);
      }

      // Remove stale URLs that belonged to an older version of this same book
      const savedSet = new Set(savedUrls);
      for (const oldUrl of prevBookUrls) {
        if (!savedSet.has(oldUrl) && !otherBooksUrls.has(oldUrl)) {
          await cache.delete(oldUrl).catch(() => {});
        }
      }

      const latestMeta = readMeta();
      const record = {
        title: String(book.title || book.name || bookId),
        savedAt: new Date().toISOString(),
        chapterCount: readyChapters.length,
        totalBytes,
        urls: savedUrls,
      };
      latestMeta[bookId] = record;
      writeMeta(latestMeta);
      return record;
    } catch (err) {
      // Roll back newly cached entries on cancellation or failure
      await Promise.allSettled(
        newlyWrittenUrls
          .filter((u) => !otherBooksUrls.has(u))
          .map((u) => cache.delete(u))
      );
      throw err;
    }
  }

  async function removeBookOffline(bookId) {
    if (bookId === null || bookId === undefined || bookId === "") return false;
    const key = String(bookId);
    const meta = readMeta();
    const entry = meta[key];

    if (!entry) return false;

    const urlsToRemove = Array.isArray(entry.urls)
      ? entry.urls.map(toAbsoluteUrl)
      : [];

    delete meta[key];
    writeMeta(meta);

    if (isSupported() && urlsToRemove.length > 0) {
      const stillUsed = collectUsedUrls(meta, null);
      try {
        const cache = await window.caches.open(AUDIO_CACHE);
        await Promise.allSettled(
          urlsToRemove
            .filter((u) => u && !stillUsed.has(u))
            .map((u) => cache.delete(u))
        );
      } catch (err) {
        console.warn("[BTHOfflineAudio] Failed to delete cached URLs:", err);
      }
    }

    return true;
  }

  function getTotalOfflineBytes() {
    const meta = readMeta();
    let sum = 0;
    for (const entry of Object.values(meta)) {
      if (entry && typeof entry.totalBytes === "number" && Number.isFinite(entry.totalBytes)) {
        sum += Math.max(0, entry.totalBytes);
      }
    }
    return sum;
  }

  function formatBytes(bytes) {
    const n = Number(bytes);
    if (!Number.isFinite(n) || n <= 0) return "0 B";
    if (n < 1024) return `${Math.round(n)} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
    return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  }

  window.BTHOfflineAudio = Object.freeze({
    AUDIO_CACHE,
    META_KEY,
    registerSW,
    isSupported,
    getOfflineMeta,
    isBookOffline,
    isChapterOffline,
    saveBookOffline,
    removeBookOffline,
    getTotalOfflineBytes,
    formatBytes,
  });
})();
