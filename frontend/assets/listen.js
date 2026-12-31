/* ==========================================================================
   Fonos-Inspired Dedicated Audiobook Listener App
   Routing (/listen & /listen/{job_id}), Warm Editorial Library, Immersive
   Player, Read-Along Sync, Web Audio Ambience, Sleep Timer Fade-Out,
   30s AI Recap, Offline Cache API, Podcast RSS, Media Session & PWA Install
   ========================================================================== */
(() => {
  "use strict";

  const STATE_KEY = "bth_ab_playback_v2";
  const BOOKMARKS_KEY = "bth_ab_bookmarks_v2";
  const THEME_KEY = "bth_listen_theme";
  const RA_SIZE_KEY = "bth_listen_ra_size";
  const SPEEDS = [0.75, 0.9, 1.0, 1.15, 1.25, 1.5, 1.75, 2.0];
  const TWELVE_HOURS_MS = 12 * 60 * 60 * 1000;

  const $ = (id) => document.getElementById(id);

  // --------------------------------------------------------------------------
  // UTILITIES
  // --------------------------------------------------------------------------
  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtClock(sec) {
    const sTotal = Math.max(0, Math.floor(Number(sec) || 0));
    const h = Math.floor(sTotal / 3600);
    const m = Math.floor((sTotal % 3600) / 60);
    const s = sTotal % 60;
    const pad = (n) => String(n).padStart(2, "0");
    return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
  }

  function fmtHumanDuration(sec) {
    const sTotal = Math.max(0, Math.floor(Number(sec) || 0));
    if (sTotal < 60) return `${sTotal} giây`;
    const h = Math.floor(sTotal / 3600);
    const m = Math.round((sTotal % 3600) / 60);
    if (h > 0) return m > 0 ? `${h}g ${m}p` : `${h} giờ`;
    return `${m} phút`;
  }

  function readLS(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch (_) {
      return fallback;
    }
  }

  function writeLS(key, value) {
    try {
      localStorage.setItem(key, JSON.stringify(value));
    } catch (_) {}
  }

  function toAbsUrl(pathOrUrl) {
    if (!pathOrUrl) return "";
    try {
      return new URL(pathOrUrl, window.location.origin).href;
    } catch (_) {
      return String(pathOrUrl);
    }
  }

  function toPodcastScheme(absUrl) {
    return String(absUrl || "").replace(/^https?:\/\//i, "podcast://");
  }

  function showToast(msg, type = "info") {
    const container = $("toastContainer");
    if (!container) return;
    const el = document.createElement("div");
    el.className = `toast toast-${type}`;
    el.textContent = msg;
    container.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transition = "opacity 0.22s ease";
      setTimeout(() => el.remove(), 240);
    }, 3200);
  }

  async function copyText(text, okMsg) {
    try {
      await navigator.clipboard.writeText(text);
      showToast(okMsg || "Đã sao chép vào bộ nhớ tạm!", "success");
      return true;
    } catch (_) {
      try {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
        showToast(okMsg || "Đã sao chép vào bộ nhớ tạm!", "success");
        return true;
      } catch (__) {
        showToast("Không thể sao chép tự động.", "error");
        return false;
      }
    }
  }

  // --------------------------------------------------------------------------
  // STORAGE HELPERS (100% compatible with Studio audiobook_player.js)
  // --------------------------------------------------------------------------
  function getAllPlaybackState() {
    const data = readLS(STATE_KEY, {});
    return data && typeof data === "object" ? data : {};
  }

  function getBookState(jobId) {
    const all = getAllPlaybackState();
    const st = all[jobId];
    return st && typeof st === "object"
      ? st
      : { chapterIdx: 1, currentTime: 0, rate: 1.0, completedChapters: [], updatedAt: 0 };
  }

  function saveBookState(jobId, patch) {
    if (!jobId) return;
    const all = getAllPlaybackState();
    const prev = getBookState(jobId);
    all[jobId] = { ...prev, ...patch, updatedAt: Date.now() };
    writeLS(STATE_KEY, all);
  }

  function getBookmarks(jobId) {
    const all = readLS(BOOKMARKS_KEY, {});
    return Array.isArray(all[jobId]) ? all[jobId] : [];
  }

  function saveBookmarks(jobId, list) {
    if (!jobId) return;
    const all = readLS(BOOKMARKS_KEY, {});
    all[jobId] = list;
    writeLS(BOOKMARKS_KEY, all);
  }

  function setPitchPreserved(audioEl) {
    if (!audioEl) return;
    if ("preservesPitch" in audioEl) audioEl.preservesPitch = true;
    if ("mozPreservesPitch" in audioEl) audioEl.mozPreservesPitch = true;
    if ("webkitPreservesPitch" in audioEl) audioEl.webkitPreservesPitch = true;
  }

  // --------------------------------------------------------------------------
  // DEFENSIVE ADAPTER FOR window.BTHOfflineAudio
  // --------------------------------------------------------------------------
  const OfflineBridge = {
    api() {
      return window.BTHOfflineAudio || null;
    },
    isSupported() {
      const api = this.api();
      if (!api || typeof api.isSupported !== "function") return false;
      try {
        return Boolean(api.isSupported());
      } catch (_) {
        return false;
      }
    },
    async registerSW() {
      const api = this.api();
      if (api && typeof api.registerSW === "function") {
        try {
          return await Promise.resolve(api.registerSW());
        } catch (_) {}
      }
      return null;
    },
    async isBookOffline(id) {
      const api = this.api();
      if (!api || typeof api.isBookOffline !== "function") return false;
      try {
        return Boolean(await Promise.resolve(api.isBookOffline(id)));
      } catch (_) {
        return false;
      }
    },
    async getOfflineMeta() {
      const api = this.api();
      if (!api || typeof api.getOfflineMeta !== "function") return {};
      try {
        const res = await Promise.resolve(api.getOfflineMeta());
        return res || {};
      } catch (_) {
        return {};
      }
    },
    async getTotalOfflineBytes() {
      const api = this.api();
      if (!api || typeof api.getTotalOfflineBytes !== "function") return 0;
      try {
        return Number(await Promise.resolve(api.getTotalOfflineBytes())) || 0;
      } catch (_) {
        return 0;
      }
    },
    formatBytes(n) {
      const api = this.api();
      if (api && typeof api.formatBytes === "function") {
        try {
          return api.formatBytes(n);
        } catch (_) {}
      }
      const bytes = Math.max(0, Number(n) || 0);
      if (bytes < 1024) return `${bytes} B`;
      if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KB`;
      if (bytes < 1073741824) return `${(bytes / 1048576).toFixed(1)} MB`;
      return `${(bytes / 1073741824).toFixed(2)} GB`;
    },
    async saveBookOffline(book, onProgress) {
      const api = this.api();
      if (!api || typeof api.saveBookOffline !== "function") {
        throw new Error("Trình duyệt chưa hỗ trợ tải nghe Offline.");
      }
      return await Promise.resolve(api.saveBookOffline(book, onProgress));
    },
    async removeBookOffline(id) {
      const api = this.api();
      if (!api || typeof api.removeBookOffline !== "function") return false;
      return await Promise.resolve(api.removeBookOffline(id));
    },
  };

  // --------------------------------------------------------------------------
  // LIVE WEB AUDIO AMBIENCE SYNTHESIZER (Zero external audio files!)
  // --------------------------------------------------------------------------
  const ambience = {
    ctx: null,
    gain: null,
    nodes: [],
    mode: "off", // off | rain | fireplace | library
    volume: 0.11,

    _stopNodes() {
      this.nodes.forEach((n) => {
        try {
          if (typeof n.stop === "function") n.stop();
          if (typeof n.disconnect === "function") n.disconnect();
        } catch (_) {}
      });
      this.nodes = [];
    },

    _createNoiseBuffer(ctx, color) {
      const sr = ctx.sampleRate;
      const len = sr * 4;
      const buf = ctx.createBuffer(1, len, sr);
      const data = buf.getChannelData(0);
      let lastOut = 0;
      let b0 = 0, b1 = 0, b2 = 0;
      for (let i = 0; i < len; i++) {
        const white = Math.random() * 2 - 1;
        if (color === "brown") {
          lastOut = (lastOut + 0.02 * white) / 1.02;
          data[i] = lastOut * 3.1;
        } else if (color === "pink") {
          b0 = 0.99765 * b0 + white * 0.099046;
          b1 = 0.96300 * b1 + white * 0.2965164;
          b2 = 0.57000 * b2 + white * 1.0526913;
          data[i] = (b0 + b1 + b2 + white * 0.1848) * 0.16;
        } else {
          data[i] = white * 0.2;
        }
      }
      return buf;
    },

    start(mode, vol) {
      this.mode = mode || "off";
      if (typeof vol === "number") this.volume = vol;
      this._stopNodes();
      if (this.mode === "off") return;

      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      if (!this.ctx) {
        this.ctx = new AudioCtx();
        this.gain = this.ctx.createGain();
        this.gain.connect(this.ctx.destination);
      }
      if (this.ctx.state === "suspended") {
        this.ctx.resume().catch(() => {});
      }

      const ctx = this.ctx;
      const master = this.gain;
      master.gain.setTargetAtTime(this.volume, ctx.currentTime, 0.18);

      const src = ctx.createBufferSource();
      const filter = ctx.createBiquadFilter();

      if (this.mode === "rain") {
        src.buffer = this._createNoiseBuffer(ctx, "pink");
        filter.type = "bandpass";
        filter.frequency.value = 1150;
        filter.Q.value = 0.65;
      } else if (this.mode === "fireplace") {
        src.buffer = this._createNoiseBuffer(ctx, "brown");
        filter.type = "lowpass";
        filter.frequency.value = 410;
        // Subtle warm crackle resonance
        const lfo = ctx.createOscillator();
        const lfoGain = ctx.createGain();
        lfo.frequency.value = 0.35;
        lfoGain.gain.value = 95;
        lfo.connect(lfoGain);
        lfoGain.connect(filter.frequency);
        lfo.start();
        this.nodes.push(lfo, lfoGain);
      } else {
        // Thư viện đêm — warm velvet air + hushed low drone
        src.buffer = this._createNoiseBuffer(ctx, "brown");
        filter.type = "lowpass";
        filter.frequency.value = 280;
        [130.81, 196.0].forEach((freq) => {
          const osc = ctx.createOscillator();
          const og = ctx.createGain();
          osc.type = "sine";
          osc.frequency.value = freq;
          og.gain.value = 0.055;
          osc.connect(og);
          og.connect(master);
          osc.start();
          this.nodes.push(osc, og);
        });
      }

      src.loop = true;
      src.connect(filter);
      filter.connect(master);
      src.start();
      this.nodes.push(src, filter);
    },

    setVolume(vol) {
      this.volume = Math.max(0.01, Math.min(0.4, Number(vol) || 0.1));
      if (this.ctx && this.gain) {
        this.gain.gain.setTargetAtTime(this.volume, this.ctx.currentTime, 0.08);
      }
    },

    pause() {
      if (this.ctx && this.gain) {
        this.gain.gain.setTargetAtTime(0.0001, this.ctx.currentTime, 0.22);
      }
    },

    resume() {
      if (this.mode !== "off") {
        if (!this.nodes.length) {
          this.start(this.mode, this.volume);
        } else if (this.ctx && this.gain) {
          if (this.ctx.state === "suspended") this.ctx.resume().catch(() => {});
          this.gain.gain.setTargetAtTime(this.volume, this.ctx.currentTime, 0.22);
        }
      }
    },
  };

  // --------------------------------------------------------------------------
  // APPLICATION STATE
  // --------------------------------------------------------------------------
  const state = {
    view: "library", // "library" | "player"
    books: [],
    booksLoaded: false,
    filter: "all", // "all" | "offline" | "text"
    search: "",
    offlineIds: new Set(),
    offlineBytes: 0,
    offlineBusyBookId: null,

    // Active Player State
    currentBook: null,
    currentChapterIdx: 1,
    activeTab: "readalong",
    isScrubbing: false,
    lastPausedAt: 0,
    lastPersistTs: 0,

    // Read-Along Sync
    syncCache: new Map(),
    currentSyncData: null,
    lastActiveCueIdx: -1,
    autoScroll: true,
    userScrolledUntil: 0,
    raFontSize: Number(localStorage.getItem(RA_SIZE_KEY)) || 1.08,

    // Sleep Timer
    sleepMode: "0", // "0" | "15" | "30" | "45" | "chapter"
    sleepEndMs: 0,
    sleepTimerId: null,
    baseVolume: 1.0,

    // 30s Recap
    recapCheckedJobs: new Set(),
    recapDismissedJobs: new Set(),
    recapInFlight: false,

    // PWA Install Prompt
    deferredInstallPrompt: null,
  };

  const audio = $("mainAudio");

  // --------------------------------------------------------------------------
  // THEME MANAGEMENT
  // --------------------------------------------------------------------------
  function applyTheme(theme) {
    const t = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", t);
    localStorage.setItem(THEME_KEY, t);
    const meta = $("metaThemeColor");
    if (meta) meta.setAttribute("content", t === "light" ? "#f8f4ec" : "#101114");
    const icon = $("themeIcon");
    if (icon) icon.textContent = t === "light" ? "🌙" : "☀️";
  }

  function initTheme() {
    const saved = localStorage.getItem(THEME_KEY);
    applyTheme(saved === "light" ? "light" : "dark");
  }

  // --------------------------------------------------------------------------
  // ROUTING (/listen & /listen/{job_id} & ?book={job_id})
  // --------------------------------------------------------------------------
  function parseRouteFromLocation() {
    const path = window.location.pathname || "/listen";
    const m = path.match(/^\/listen\/([^/?#]+)\/?$/i);
    if (m && m[1]) {
      try {
        return { view: "player", jobId: decodeURIComponent(m[1]) };
      } catch (_) {
        return { view: "player", jobId: m[1] };
      }
    }
    const params = new URLSearchParams(window.location.search);
    const qBook = params.get("book") || params.get("job");
    if (qBook) {
      return { view: "player", jobId: qBook };
    }
    return { view: "library", jobId: null };
  }

  function navigateToLibrary(push = true) {
    state.view = "library";
    $("viewPlayer").classList.add("hidden");
    $("viewLibrary").classList.remove("hidden");
    if (push) {
      try {
        history.pushState({ view: "library" }, "", "/listen");
      } catch (_) {}
    }
    document.title = "Sách Nói · Thư viện Nghe Đọc";
    closeAllPopovers();
    renderContinueHero();
    renderBooksGrid();
    updateMiniPlayer();
    updateMobileNavActive();
  }

  function navigateToPlayer(bookOrId, { autoplay = false, push = true } = {}) {
    const book =
      typeof bookOrId === "string"
        ? state.books.find((b) => String(b.id) === String(bookOrId))
        : bookOrId;

    if (!book) {
      showToast("Không tìm thấy sách nói này trong thư viện.", "error");
      navigateToLibrary(false);
      return;
    }

    if (!book.has_audiobook || !Array.isArray(book.chapters) || !book.chapters.length) {
      showToast("Cuốn sách này chưa có bản thu âm. Mở Xưởng Studio để tạo sách nói.", "info");
      window.location.href = `/?job=${encodeURIComponent(book.id)}&tab=audiobook`;
      return;
    }

    state.view = "player";
    $("viewLibrary").classList.add("hidden");
    $("viewPlayer").classList.remove("hidden");
    closeAllPopovers();

    if (push) {
      const targetUrl = `/listen/${encodeURIComponent(book.id)}`;
      if (window.location.pathname !== targetUrl) {
        try {
          history.pushState({ view: "player", jobId: book.id }, "", targetUrl);
        } catch (_) {}
      }
    }

    document.title = `${book.title || "Sách Nói"} · Sách Nói`;
    const isSameBook = state.currentBook && String(state.currentBook.id) === String(book.id);

    if (!isSameBook) {
      openBookInPlayer(book, { autoplay });
    } else {
      renderPlayerBookHeader(book);
      renderChaptersList();
      renderNotesTab();
      renderDeliveryTab();
      if (autoplay && audio.paused) {
        audio.play().catch(() => {});
      }
    }

    updateMiniPlayer();
    updateMobileNavActive();
    window.scrollTo({ top: 0, behavior: "instant" });
  }

  // --------------------------------------------------------------------------
  // FETCH LIBRARY & OFFLINE STATUS
  // --------------------------------------------------------------------------
  async function refreshOfflineSnapshot() {
    const ids = new Set();
    const meta = await OfflineBridge.getOfflineMeta();
    if (Array.isArray(meta)) {
      meta.forEach((item) => {
        if (item && (item.id || item.bookId)) ids.add(String(item.id || item.bookId));
      });
    } else if (meta && typeof meta === "object") {
      Object.keys(meta).forEach((k) => {
        if (meta[k]) ids.add(String(k));
      });
    }
    // Also double-check per book via isBookOffline if meta was empty
    if (ids.size === 0 && state.books.length && OfflineBridge.isSupported()) {
      await Promise.all(
        state.books.map(async (b) => {
          if (await OfflineBridge.isBookOffline(b.id)) ids.add(String(b.id));
        })
      );
    }
    state.offlineIds = ids;
    state.offlineBytes = await OfflineBridge.getTotalOfflineBytes();

    const badge = $("offlineStorageBadge");
    if (badge) {
      if (state.offlineIds.size > 0 && state.offlineBytes > 0) {
        badge.textContent = `⬇ Offline: ${OfflineBridge.formatBytes(state.offlineBytes)}`;
        badge.classList.remove("hidden");
      } else {
        badge.classList.add("hidden");
      }
    }

    const mobDot = $("mobileOfflineDot");
    if (mobDot) {
      mobDot.textContent = String(state.offlineIds.size);
      mobDot.classList.toggle("hidden", state.offlineIds.size === 0);
    }
  }

  async function fetchLibrary() {
    try {
      const res = await fetch("/api/library", { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      state.books = Array.isArray(data.books) ? data.books : [];
      state.booksLoaded = true;
    } catch (err) {
      state.books = [];
      state.booksLoaded = true;
      showToast("Không thể tải danh sách thư viện. Kiểm tra kết nối máy chủ.", "error");
    }

    await refreshOfflineSnapshot();
    updateFilterCounts();

    const route = parseRouteFromLocation();
    if (route.view === "player" && route.jobId) {
      navigateToPlayer(route.jobId, { autoplay: false, push: false });
    } else {
      navigateToLibrary(false);
    }
  }

  // --------------------------------------------------------------------------
  // BOOK PROGRESS CALCULATION
  // --------------------------------------------------------------------------
  function calcBookProgress(book) {
    if (!book || !Array.isArray(book.chapters) || !book.chapters.length) {
      return { pct: 0, elapsedSec: 0, totalSec: 0, remainingAdjSec: 0, saved: null, chapter: null };
    }
    const saved = getBookState(book.id);
    const totalSec =
      Number(book.total_duration_sec) ||
      book.chapters.reduce((sum, c) => sum + (Number(c.duration_sec) || 0), 0);

    const isCurrentlyLoaded = state.currentBook && String(state.currentBook.id) === String(book.id);
    const activeIdx = isCurrentlyLoaded
      ? Number(state.currentChapterIdx)
      : Number(saved.chapterIdx || book.chapters[0].index);
    const activeTime = isCurrentlyLoaded
      ? Number(audio.currentTime || 0)
      : Number(saved.currentTime || 0);
    const rate = isCurrentlyLoaded
      ? Math.max(0.5, Number(audio.playbackRate || 1))
      : Math.max(0.5, Number(saved.rate || 1));

    let beforeSec = 0;
    let curChapter = book.chapters[0];
    for (const ch of book.chapters) {
      if (Number(ch.index) === activeIdx) {
        curChapter = ch;
        break;
      }
      beforeSec += Number(ch.duration_sec) || 0;
    }
    const elapsedSec = Math.min(totalSec, beforeSec + Math.max(0, activeTime));
    const pct = totalSec > 0 ? Math.min(100, Math.max(0, (elapsedSec / totalSec) * 100)) : 0;
    const remainingAdjSec = Math.max(0, (totalSec - elapsedSec) / rate);

    return { pct, elapsedSec, totalSec, remainingAdjSec, rate, saved, chapter: curChapter };
  }

  // --------------------------------------------------------------------------
  // VIEW 1 RENDERING: CONTINUE HERO & BOOKSHELF
  // --------------------------------------------------------------------------
  function updateFilterCounts() {
    const audioBooks = state.books.filter((b) => b.has_audiobook);
    const offlineBooks = audioBooks.filter((b) => state.offlineIds.has(String(b.id)));
    const textBooks = state.books.filter((b) => !b.has_audiobook);

    if ($("countAll")) $("countAll").textContent = String(audioBooks.length);
    if ($("countOffline")) $("countOffline").textContent = String(offlineBooks.length);
    if ($("countText")) $("countText").textContent = String(textBooks.length);
  }

  function findLatestListenedBook() {
    const allState = getAllPlaybackState();
    let bestBook = null;
    let bestTs = 0;
    for (const book of state.books) {
      if (!book.has_audiobook) continue;
      const st = allState[book.id];
      if (!st) continue;
      const ts = Number(st.updatedAt || 0);
      const hasProgress = Number(st.currentTime || 0) > 0 || Number(st.chapterIdx || 1) > 1;
      if (hasProgress && ts >= bestTs) {
        bestTs = ts;
        bestBook = book;
      }
    }
    return bestBook;
  }

  function renderContinueHero() {
    const wrap = $("continueHeroWrap");
    if (!wrap) return;
    const book = state.currentBook || findLatestListenedBook();
    if (!book || !book.has_audiobook) {
      wrap.classList.add("hidden");
      wrap.innerHTML = "";
      return;
    }

    const prog = calcBookProgress(book);
    const chTitle = prog.chapter
      ? `Chương ${prog.chapter.index}: ${prog.chapter.title || ""}`
      : "Chương 1";
    const isOffline = state.offlineIds.has(String(book.id));
    const speedNote = prog.rate && prog.rate !== 1 ? ` ở ${prog.rate}x` : "";
    const coverHtml = book.cover_url
      ? `<img src="${escapeHtml(book.cover_url)}" alt="${escapeHtml(book.title)}" loading="eager" onerror="this.style.display='none'" />`
      : `<div class="book-cover-fallback" style="padding:10px"><span class="fb-icon">🎧</span><span class="fb-title" style="font-size:0.74rem">${escapeHtml(book.title)}</span></div>`;

    wrap.classList.remove("hidden");
    wrap.innerHTML = `
      <div class="continue-hero">
        ${book.cover_url ? `<div class="continue-hero-bg" style="background-image:url('${escapeHtml(book.cover_url)}')"></div>` : ""}
        <div class="continue-hero-cover">${coverHtml}</div>
        <div class="continue-hero-info">
          <div class="hero-eyebrow">
            <span>● ĐANG NGHE DỞ</span>
            ${isOffline ? `<span class="status-pill status-offline">✓ Đã tải Offline</span>` : ""}
          </div>
          <h2 class="hero-title">${escapeHtml(book.title)}</h2>
          <p class="hero-chapter">${escapeHtml(chTitle)}</p>
          <div class="hero-progress-meta">
            <span>${Math.round(prog.pct)}% cuốn sách</span>
            <span>Còn ${fmtHumanDuration(prog.remainingAdjSec)}${speedNote}</span>
          </div>
          <div class="hero-progress-track">
            <div class="hero-progress-fill" style="width:${prog.pct.toFixed(1)}%"></div>
          </div>
        </div>
        <div class="continue-hero-cta">
          <button type="button" class="btn-gold" id="btnHeroContinue">▶ Nghe tiếp</button>
        </div>
      </div>
    `;

    $("btnHeroContinue")?.addEventListener("click", () => {
      navigateToPlayer(book, { autoplay: true, push: true });
    });
  }

  function getFilteredBooks() {
    const q = state.search.trim().toLowerCase();
    return state.books.filter((b) => {
      if (state.filter === "all" && !b.has_audiobook) return false;
      if (state.filter === "offline" && (!b.has_audiobook || !state.offlineIds.has(String(b.id)))) return false;
      if (state.filter === "text" && b.has_audiobook) return false;
      if (!q) return true;
      const hay = `${b.title || ""} ${b.author || ""} ${b.voice || ""} ${b.provider || ""}`.toLowerCase();
      return hay.includes(q);
    });
  }

  function renderBooksGrid() {
    const grid = $("booksGrid");
    if (!grid || !state.booksLoaded) return;
    updateFilterCounts();

    const list = getFilteredBooks();
    if (!list.length) {
      let emoji = "📚";
      let title = "Chưa có sách nói nào";
      let desc = "Hãy mở Xưởng Studio để dịch sách và thu âm sách nói đầu tiên của bạn.";
      let cta = `<a href="/" class="btn-gold">🛠️ Mở Xưởng Studio</a>`;

      if (state.search.trim()) {
        emoji = "🔍";
        title = `Không tìm thấy "${state.search.trim()}"`;
        desc = "Thử tìm bằng từ khóa ngắn hơn hoặc chuyển sang bộ lọc khác.";
        cta = `<button type="button" class="btn-soft" id="btnClearEmptySearch">Xóa từ khóa tìm kiếm</button>`;
      } else if (state.filter === "offline") {
        emoji = "✈️";
        title = "Chưa có sách nào được lưu Offline";
        desc = "Mở một cuốn sách nói và chọn tab '🚀 Mang sách đi' → '⬇ Tải nghe Offline' để nghe khi không có mạng.";
        cta = `<button type="button" class="btn-soft" id="btnSwitchAllFilter">Xem tất cả Sách nói</button>`;
      } else if (state.filter === "text") {
        emoji = "✨";
        title = "Tất cả sách đều đã có bản Sách nói!";
        desc = "Tuyệt vời — không còn cuốn sách chữ nào đang chờ thu âm.";
        cta = `<button type="button" class="btn-soft" id="btnSwitchAllFilter">Về kệ Sách nói</button>`;
      }

      grid.innerHTML = `
        <div class="empty-library-box">
          <div class="empty-emoji">${emoji}</div>
          <h3>${escapeHtml(title)}</h3>
          <p>${escapeHtml(desc)}</p>
          ${cta}
        </div>
      `;
      $("btnClearEmptySearch")?.addEventListener("click", () => {
        setSearchQuery("");
      });
      $("btnSwitchAllFilter")?.addEventListener("click", () => {
        setLibraryFilter("all");
      });
      return;
    }

    const html = list
      .map((book) => {
        const isOffline = state.offlineIds.has(String(book.id));
        const isPlayingThis =
          state.currentBook && String(state.currentBook.id) === String(book.id) && !audio.paused;
        const prog = book.has_audiobook ? calcBookProgress(book) : { pct: 0 };
        const chaptersCount =
          Number(book.chapters_done) || (Array.isArray(book.chapters) ? book.chapters.length : 0);
        const totalDur = Number(book.total_duration_sec) || 0;

        const coverVisual = book.cover_url
          ? `<img class="book-cover-img" src="${escapeHtml(book.cover_url)}" alt="${escapeHtml(book.title)}" loading="lazy" onerror="this.classList.add('hidden');this.nextElementSibling.classList.remove('hidden');" />
             <div class="book-cover-fallback hidden">
               <span class="fb-icon">🎧</span>
               <span class="fb-title">${escapeHtml(book.title)}</span>
               <span class="fb-author">${escapeHtml(book.author || "")}</span>
             </div>`
          : `<div class="book-cover-fallback">
               <span class="fb-icon">${book.has_audiobook ? "🎧" : "📖"}</span>
               <span class="fb-title">${escapeHtml(book.title)}</span>
               <span class="fb-author">${escapeHtml(book.author || "")}</span>
             </div>`;

        const topLeftBadge = isPlayingThis
          ? `<span class="cover-badge cover-badge-playing">● Đang phát</span>`
          : !book.has_audiobook
          ? `<span class="cover-badge cover-badge-muted">Chưa thu âm</span>`
          : "";
        const topRightBadge = isOffline
          ? `<span class="cover-badge cover-badge-offline">✓ Offline</span>`
          : "";

        const bottomOverlay = book.has_audiobook
          ? `<div class="cover-bottom-bar">
               <div class="cover-dur-stack">
                 <span>${totalDur > 0 ? fmtHumanDuration(totalDur) : "Sách nói"}</span>
                 <span class="cover-dur-sub">${chaptersCount} chương</span>
               </div>
               <button type="button" class="card-play-fab" data-quick-play="${escapeHtml(book.id)}" title="Phát ngay" aria-label="Phát ${escapeHtml(book.title)}">
                 <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor">
                   ${isPlayingThis ? `<path d="M6 5h4v14H6zm8 0h4v14h-4z"/>` : `<path d="M8 5.14v14l11-7-11-7z"/>`}
                 </svg>
               </button>
             </div>`
          : "";

        const progressLine =
          book.has_audiobook && prog.pct > 1
            ? `<div class="card-progress-line"><span style="width:${prog.pct.toFixed(1)}%"></span></div>`
            : "";

        const metaText = [book.author, book.voice || (book.format ? String(book.format).toUpperCase() : "")]
          .filter(Boolean)
          .join(" · ");

        const studioAction = !book.has_audiobook
          ? `<div class="book-studio-cta">
               <a href="/?job=${encodeURIComponent(book.id)}&tab=audiobook" class="btn-card-studio" data-stop-card="1">
                 🎙️ Thu âm trong Studio
               </a>
             </div>`
          : "";

        return `
          <article class="book-card" data-book-id="${escapeHtml(book.id)}" tabindex="0">
            <div class="book-cover-box">
              ${coverVisual}
              <div class="cover-top-badges">
                <div>${topLeftBadge}</div>
                <div>${topRightBadge}</div>
              </div>
              ${bottomOverlay}
              ${progressLine}
            </div>
            <div class="book-card-body">
              <h3 class="book-card-title" title="${escapeHtml(book.title)}">${escapeHtml(book.title)}</h3>
              <div class="book-card-meta">${escapeHtml(metaText || "BookTranslator Studio")}</div>
              ${studioAction}
            </div>
          </article>
        `;
      })
      .join("");

    grid.innerHTML = html;

    grid.querySelectorAll(".book-card").forEach((card) => {
      const bookId = card.getAttribute("data-book-id");
      const book = state.books.find((b) => String(b.id) === String(bookId));
      if (!book) return;

      card.addEventListener("click", (e) => {
        if (e.target.closest("[data-stop-card]")) return;
        const quickPlay = e.target.closest("[data-quick-play]");
        if (book.has_audiobook) {
          if (quickPlay && state.currentBook && String(state.currentBook.id) === String(book.id)) {
            togglePlayPause();
            return;
          }
          navigateToPlayer(book, { autoplay: Boolean(quickPlay), push: true });
        } else {
          window.location.href = `/?job=${encodeURIComponent(book.id)}&tab=audiobook`;
        }
      });

      card.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          card.click();
        }
      });
    });
  }

  function setLibraryFilter(filter) {
    state.filter = filter;
    document.querySelectorAll("#filterPillsBar .filter-pill").forEach((btn) => {
      const active = btn.getAttribute("data-filter") === filter;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
    });
    renderBooksGrid();
    updateMobileNavActive();
  }

  function setSearchQuery(q) {
    state.search = q;
    if ($("desktopSearchInput") && $("desktopSearchInput").value !== q) {
      $("desktopSearchInput").value = q;
    }
    if ($("mobileSearchInput") && $("mobileSearchInput").value !== q) {
      $("mobileSearchInput").value = q;
    }
    $("btnDesktopSearchClear")?.classList.toggle("hidden", !q);
    $("btnMobileSearchClear")?.classList.toggle("hidden", !q);
    renderBooksGrid();
  }

  // --------------------------------------------------------------------------
  // VIEW 2: IMMERSIVE PLAYER ENGINE
  // --------------------------------------------------------------------------
  function getCurrentChapterObj() {
    if (!state.currentBook || !Array.isArray(state.currentBook.chapters)) return null;
    return (
      state.currentBook.chapters.find((c) => Number(c.index) === Number(state.currentChapterIdx)) ||
      state.currentBook.chapters[0] ||
      null
    );
  }

  function getChapterStreamUrl(book, ch) {
    if (ch && ch.stream_url) return ch.stream_url;
    return `/api/audio/${encodeURIComponent(book.id)}/chapter/${encodeURIComponent(ch.index)}`;
  }

  function getChapterSyncUrl(book, ch) {
    if (ch && ch.sync_url) return ch.sync_url;
    return `/api/audio/${encodeURIComponent(book.id)}/chapter/${encodeURIComponent(ch.index)}/sync`;
  }

  function openBookInPlayer(book, { autoplay = false } = {}) {
    state.currentBook = book;
    hideRecapBanner(false);
    closeBookmarkComposer();

    const saved = getBookState(book.id);
    const chapters = book.chapters || [];
    const savedChapter = chapters.find((c) => Number(c.index) === Number(saved.chapterIdx));
    const startChapter = savedChapter || chapters[0];
    const startIdx = Number(startChapter.index);

    // Auto-resume with 3s Smart Rewind
    const resumeSec =
      savedChapter && Number(saved.currentTime) > 3
        ? Math.max(0, Number(saved.currentTime) - 3)
        : 0;

    // Offer 30s AI Catch-Up Recap if returning after >12 hours and position > 30s
    if (!state.recapCheckedJobs.has(book.id) && !state.recapDismissedJobs.has(book.id)) {
      state.recapCheckedJobs.add(book.id);
      if (
        Number(saved.updatedAt || 0) > 0 &&
        Date.now() - Number(saved.updatedAt) > TWELVE_HOURS_MS &&
        Number(saved.currentTime || 0) > 30
      ) {
        showRecapReturnPrompt(saved);
      }
    }

    renderPlayerBookHeader(book);
    renderNotesTab();
    renderDeliveryTab();

    const savedRate = SPEEDS.includes(Number(saved.rate)) ? Number(saved.rate) : 1.0;
    setPlaybackSpeed(savedRate, false);

    loadChapter(startIdx, { seekToSec: resumeSec, autoplay });
  }

  function renderPlayerBookHeader(book) {
    const coverImg = $("playerCoverImg");
    const fallback = $("playerCoverFallback");
    const ambient = $("playerAmbientBg");

    if (book.cover_url) {
      coverImg.src = book.cover_url;
      coverImg.alt = book.title || "";
      coverImg.classList.remove("hidden");
      fallback.classList.add("hidden");
      coverImg.onerror = () => {
        coverImg.classList.add("hidden");
        fallback.classList.remove("hidden");
      };
      if (ambient) ambient.style.backgroundImage = `url('${book.cover_url.replace(/'/g, "\\'")}')`;
    } else {
      coverImg.classList.add("hidden");
      fallback.classList.remove("hidden");
      if (ambient) ambient.style.backgroundImage = "none";
    }

    const cleanAuthor =
      book.author && String(book.author).trim().toLowerCase() !== "unknown"
        ? String(book.author).trim()
        : "";
    $("playerFallbackTitle").textContent = book.title || "Sách nói";
    $("playerFallbackAuthor").textContent = cleanAuthor;
    $("playerBookTitle").textContent = book.title || "Sách nói";
    const authorEl = $("playerBookAuthor");
    if (authorEl) {
      authorEl.textContent = cleanAuthor;
      authorEl.classList.toggle("hidden", !cleanAuthor);
    }

    const voiceBadge = $("playerVoiceBadge");
    if (book.voice || book.provider) {
      voiceBadge.textContent = `🎙️ ${[book.voice, book.provider].filter(Boolean).join(" · ")}`;
      voiceBadge.classList.remove("hidden");
    } else {
      voiceBadge.classList.add("hidden");
    }

    const isOffline = state.offlineIds.has(String(book.id));
    $("playerTopOfflinePill")?.classList.toggle("hidden", !isOffline);
  }

  function loadChapter(chapterIdx, { seekToSec = 0, autoplay = false } = {}) {
    const book = state.currentBook;
    if (!book || !Array.isArray(book.chapters)) return;
    const ch = book.chapters.find((c) => Number(c.index) === Number(chapterIdx));
    if (!ch) return;

    state.currentChapterIdx = Number(ch.index);
    state.lastActiveCueIdx = -1;
    state.userScrolledUntil = 0;
    $("btnJumpToActive")?.classList.add("hidden");

    $("playerChapterTitle").textContent = `Chương ${ch.index}: ${ch.title || ""}`;

    // Prev / Next button states
    const pos = book.chapters.findIndex((c) => Number(c.index) === Number(ch.index));
    if ($("btnPrevChapter")) $("btnPrevChapter").disabled = pos <= 0;
    if ($("btnNextChapter")) $("btnNextChapter").disabled = pos < 0 || pos >= book.chapters.length - 1;

    const streamUrl = getChapterStreamUrl(book, ch);
    updateTopDownloadControls(book, ch);
    setPitchPreserved(audio);
    audio.src = streamUrl;
    audio.load();

    const savedRate = Number(getBookState(book.id).rate || audio.playbackRate || 1.0);
    audio.playbackRate = savedRate;

    const onMeta = () => {
      setPitchPreserved(audio);
      audio.playbackRate = savedRate;
      if (seekToSec > 0 && Number.isFinite(audio.duration) && seekToSec < audio.duration - 1) {
        audio.currentTime = seekToSec;
      }
      updateProgressUI();
      updateMediaSession();
      if (autoplay) {
        audio.play().catch(() => {});
      }
    };

    if (audio.readyState >= 1) {
      onMeta();
    } else {
      audio.addEventListener("loadedmetadata", onMeta, { once: true });
      if (autoplay) {
        audio.play().catch(() => {});
      }
    }

    renderChaptersList();
    loadReadAlong(book, ch);
    updateProgressUI();
    updateMiniPlayer();
    updateMediaSession();
  }

  function stepChapter(delta, autoplay = true) {
    const book = state.currentBook;
    if (!book || !Array.isArray(book.chapters)) return;
    const pos = book.chapters.findIndex((c) => Number(c.index) === Number(state.currentChapterIdx));
    const nextPos = pos + delta;
    if (nextPos < 0 || nextPos >= book.chapters.length) return;
    const target = book.chapters[nextPos];
    loadChapter(target.index, { seekToSec: 0, autoplay });
  }

  function togglePlayPause() {
    if (!state.currentBook) return;
    if (audio.paused) {
      audio.play().catch((err) => {
        showToast("Chạm lại vào nút Phát để bắt đầu nghe.", "info");
        console.warn(err);
      });
    } else {
      audio.pause();
    }
  }

  function skipBy(deltaSec) {
    if (!state.currentBook || !audio.src) return;
    const dur = Number.isFinite(audio.duration) ? audio.duration : Infinity;
    audio.currentTime = Math.max(0, Math.min(dur, (audio.currentTime || 0) + deltaSec));
    updateProgressUI();
    highlightActiveCue(audio.currentTime || 0);
    updateMediaSession();
  }

  function setPlayButtonVisual(isPlaying, isBuffering = false) {
    const icon = $("playPauseIcon");
    const spin = $("playSpinner");
    const coverWrap = $("playerCoverWrap");
    if (coverWrap) coverWrap.classList.toggle("is-playing", isPlaying);

    if (spin) spin.classList.toggle("hidden", !isBuffering);
    if (icon) {
      icon.classList.toggle("hidden", isBuffering);
      icon.innerHTML = isPlaying
        ? `<svg viewBox="0 0 24 24" width="30" height="30" fill="currentColor"><path d="M6 5h4v14H6zm8 0h4v14h-4z"/></svg>`
        : `<svg viewBox="0 0 24 24" width="30" height="30" fill="currentColor"><path d="M8 5.14v14l11-7-11-7z"/></svg>`;
    }

    if ($("btnMiniPlayPause")) {
      $("btnMiniPlayPause").textContent = isPlaying ? "⏸" : "▶";
    }

    // Update chapter list equalizer animation state
    document.querySelectorAll("#chaptersList .eq-bars").forEach((eq) => {
      eq.classList.toggle("is-paused", !isPlaying);
    });
  }

  function updateProgressUI() {
    const book = state.currentBook;
    if (!book) return;
    const ch = getCurrentChapterObj();
    const dur = Number.isFinite(audio.duration) && audio.duration > 0
      ? audio.duration
      : Number(ch?.duration_sec || 0);
    const cur = Math.max(0, Number(audio.currentTime || 0));
    const rate = Math.max(0.5, Number(audio.playbackRate || 1));

    const chPct = dur > 0 ? Math.min(100, Math.max(0, (cur / dur) * 100)) : 0;
    const scrubber = $("playerScrubber");
    if (scrubber && !state.isScrubbing) {
      scrubber.value = String(Math.round(chPct * 10));
      scrubber.style.setProperty("--progress", `${chPct.toFixed(2)}%`);
    }

    if ($("timeElapsed")) $("timeElapsed").textContent = fmtClock(cur);
    const chLeft = Math.max(0, dur - cur);
    if ($("timeRemaining")) $("timeRemaining").textContent = `-${fmtClock(chLeft / rate)}`;

    const prog = calcBookProgress(book);
    if ($("timeBookRemaining")) {
      $("timeBookRemaining").textContent = `Còn ${fmtHumanDuration(prog.remainingAdjSec)} cả cuốn`;
    }
    if ($("bookProgressFill")) {
      $("bookProgressFill").style.width = `${prog.pct.toFixed(1)}%`;
    }
    const chPos = (book.chapters || []).findIndex((c) => Number(c.index) === Number(state.currentChapterIdx)) + 1;
    if ($("bookProgressLabel")) {
      $("bookProgressLabel").textContent = `Ch.${chPos}/${book.chapters.length} · ${Math.round(prog.pct)}%`;
    }

    if ($("miniProgressBar")) {
      $("miniProgressBar").style.width = `${chPct.toFixed(1)}%`;
    }
  }

  // --------------------------------------------------------------------------
  // SPEED, SLEEP TIMER & AMBIENCE CONTROLS
  // --------------------------------------------------------------------------
  function renderSpeedGrid() {
    const grid = $("speedOptionsGrid");
    if (!grid) return;
    const cur = Number(audio.playbackRate || 1.0);
    grid.innerHTML = SPEEDS.map(
      (sp) =>
        `<button type="button" class="option-chip${Math.abs(sp - cur) < 0.01 ? " is-selected" : ""}" data-speed="${sp}">${sp}x</button>`
    ).join("");
    grid.querySelectorAll("[data-speed]").forEach((btn) => {
      btn.addEventListener("click", () => {
        setPlaybackSpeed(Number(btn.getAttribute("data-speed")), true);
        closeAllPopovers();
      });
    });
  }

  function setPlaybackSpeed(rate, notify = false) {
    const r = Math.max(0.75, Math.min(2.0, Number(rate) || 1.0));
    setPitchPreserved(audio);
    audio.playbackRate = r;
    if ($("speedValueLabel")) $("speedValueLabel").textContent = `${r}x`;
    $("btnSpeedToggle")?.classList.toggle("is-active", r !== 1.0);
    if (state.currentBook) {
      saveBookState(state.currentBook.id, { rate: r });
    }
    renderSpeedGrid();
    updateProgressUI();
    updateMediaSession();
    if (notify) showToast(`⚡ Tốc độ đọc: ${r}x`, "info");
  }

  function clearSleepTimer() {
    if (state.sleepTimerId) {
      clearInterval(state.sleepTimerId);
      state.sleepTimerId = null;
    }
    state.sleepMode = "0";
    state.sleepEndMs = 0;
    audio.volume = state.baseVolume;
    if ($("sleepValueLabel")) $("sleepValueLabel").textContent = "Hẹn tắt";
    $("btnSleepToggle")?.classList.remove("is-active");
    $("playerSleepBadge")?.classList.add("hidden");
    document.querySelectorAll("#sleepOptionsList .option-chip").forEach((c) => {
      c.classList.toggle("is-selected", c.getAttribute("data-sleep") === "0");
    });
  }

  function setSleepTimer(mode) {
    if (state.sleepTimerId) {
      clearInterval(state.sleepTimerId);
      state.sleepTimerId = null;
    }
    audio.volume = state.baseVolume;
    state.sleepMode = String(mode || "0");

    document.querySelectorAll("#sleepOptionsList .option-chip").forEach((c) => {
      c.classList.toggle("is-selected", c.getAttribute("data-sleep") === state.sleepMode);
    });

    if (state.sleepMode === "0") {
      clearSleepTimer();
      return;
    }

    $("btnSleepToggle")?.classList.add("is-active");

    if (state.sleepMode === "chapter") {
      state.sleepEndMs = 0;
      if ($("sleepValueLabel")) $("sleepValueLabel").textContent = "Hết chương";
      const badge = $("playerSleepBadge");
      if (badge) {
        badge.textContent = "🌙 Tắt sau hết chương";
        badge.classList.remove("hidden");
      }
      showToast("🌙 Đã hẹn tự tắt sau khi hết chương hiện tại.", "info");
      return;
    }

    const mins = Number(state.sleepMode);
    if (!mins || mins <= 0) return;
    state.sleepEndMs = Date.now() + mins * 60 * 1000;
    showToast(`🌙 Đã hẹn tự tắt sau ${mins} phút (êm dần 30s cuối).`, "info");

    const tick = () => {
      const remMs = state.sleepEndMs - Date.now();
      if (remMs <= 0) {
        audio.pause();
        audio.volume = state.baseVolume;
        ambience.pause();
        clearSleepTimer();
        showToast("🌙 Đã hết giờ hẹn — sách nói đã tạm dừng êm ái.", "info");
        return;
      }
      const clock = fmtClock(remMs / 1000);
      if ($("sleepValueLabel")) $("sleepValueLabel").textContent = clock;
      const badge = $("playerSleepBadge");
      if (badge) {
        badge.textContent = `🌙 Tắt sau ${clock}`;
        badge.classList.remove("hidden");
      }
      // Smooth 30-second exponential fade-out
      if (remMs <= 30000) {
        const frac = Math.max(0.02, remMs / 30000);
        audio.volume = Math.max(0.02, state.baseVolume * frac * frac);
      }
    };
    tick();
    state.sleepTimerId = setInterval(tick, 500);
  }

  function setAmbienceMode(mode) {
    const labels = {
      off: "Âm nền",
      rain: "Mưa nhẹ",
      fireplace: "Lò sưởi",
      library: "Thư viện",
    };
    const m = labels[mode] ? mode : "off";
    const vol = Number($("ambienceVolRange")?.value || 0.11);
    ambience.start(m, vol);
    if (m !== "off" && audio.paused) {
      ambience.pause();
    }

    document.querySelectorAll("#ambienceOptionsList .option-chip").forEach((c) => {
      c.classList.toggle("is-selected", c.getAttribute("data-ambience") === m);
    });
    if ($("ambienceValueLabel")) $("ambienceValueLabel").textContent = labels[m];
    $("btnAmbienceToggle")?.classList.toggle("is-active", m !== "off");

    const badge = $("playerAmbienceBadge");
    if (badge) {
      if (m === "off") {
        badge.classList.add("hidden");
      } else {
        badge.textContent = `🎵 Nền: ${labels[m]}`;
        badge.classList.remove("hidden");
      }
    }
  }

  function closeAllPopovers() {
    document.querySelectorAll(".utility-popover").forEach((p) => p.classList.add("hidden"));
    document.querySelectorAll(".btn-utility[aria-expanded]").forEach((b) =>
      b.setAttribute("aria-expanded", "false")
    );
  }

  function togglePopover(btnId, popId) {
    const pop = $(popId);
    const btn = $(btnId);
    if (!pop || !btn) return;
    const willOpen = pop.classList.contains("hidden");
    closeAllPopovers();
    if (willOpen) {
      pop.classList.remove("hidden");
      btn.setAttribute("aria-expanded", "true");
    }
  }

  // --------------------------------------------------------------------------
  // 30-SECOND AI CATCH-UP RECAP
  // --------------------------------------------------------------------------
  function hideRecapBanner(dismiss = false) {
    const rAudio = $("recapAudio");
    if (rAudio) {
      try {
        rAudio.pause();
      } catch (_) {}
    }
    $("recapBanner")?.classList.add("hidden");
    $("recapPromptRow")?.classList.add("hidden");
    $("recapBody")?.classList.add("hidden");
    if (dismiss && state.currentBook) {
      state.recapDismissedJobs.add(state.currentBook.id);
    }
  }

  function showRecapReturnPrompt(saved) {
    const hoursAgo = Math.max(12, Math.round((Date.now() - Number(saved.updatedAt || 0)) / 3600000));
    const chNum = Number(saved.chapterIdx || 1);
    const posStr = fmtClock(saved.currentTime || 0);
    $("recapMeta").textContent = `Lần nghe trước: ${hoursAgo} giờ trước · Ch.${chNum} (${posStr})`;
    $("recapPromptText").textContent = `Bạn đã dừng ở Chương ${chNum} (${posStr}) cách đây ${hoursAgo} giờ. Nghe nhanh tóm tắt 30 giây nhé?`;
    $("recapBody").classList.add("hidden");
    $("recapPromptRow").classList.remove("hidden");
    $("recapBanner").classList.remove("hidden");
  }

  async function requestRecap30s() {
    if (!state.currentBook || state.recapInFlight) return;
    const book = state.currentBook;
    const triggerBtn = $("btnRecapTrigger");

    if (!audio.paused) {
      audio.pause();
    }

    state.recapInFlight = true;
    if (triggerBtn) triggerBtn.disabled = true;

    const chIdx = Number(state.currentChapterIdx || 1);
    const posSec = Number(audio.currentTime || 0);

    $("recapBanner").classList.remove("hidden");
    $("recapPromptRow").classList.add("hidden");
    $("recapBody").classList.remove("hidden");
    $("recapAudio").classList.add("hidden");
    $("recapWarn").classList.add("hidden");
    $("recapMeta").textContent = `Chương ${chIdx} · ${fmtClock(posSec)}`;
    $("recapText").textContent = "⏳ AI đang đọc lại bối cảnh và soạn bản tóm tắt 30 giây cho bạn...";

    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(book.id)}/audiobook/recap`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          chapter_index: chIdx,
          position_sec: posSec,
          speak: true,
        }),
      });
      let data = {};
      try {
        data = await res.json();
      } catch (_) {}
      if (!res.ok || !data.ok) {
        const msg = data.detail || data.error || data.message || `Lỗi tóm tắt (HTTP ${res.status})`;
        throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
      }

      const chTitle = data.chapter_title ? `: ${data.chapter_title}` : "";
      $("recapMeta").textContent = `Chương ${chIdx}${chTitle} · ${fmtClock(posSec)}`;
      $("recapText").textContent = data.recap_text || "Không có nội dung tóm tắt.";

      const rAudio = $("recapAudio");
      if (data.audio_base64 && rAudio) {
        const mime = data.audio_mime || "audio/mpeg";
        rAudio.src = `data:${mime};base64,${data.audio_base64}`;
        rAudio.classList.remove("hidden");
        rAudio.play().catch(() => {});
      } else if (data.audio_error) {
        $("recapWarn").textContent = `Lưu ý âm thanh: ${data.audio_error}`;
        $("recapWarn").classList.remove("hidden");
      }
      showToast("🧠 Đã sẵn sàng bản tóm tắt 30 giây!", "success");
    } catch (err) {
      $("recapText").textContent = `⚠️ ${err.message || "Không thể tạo tóm tắt 30 giây."}`;
      showToast(err.message || "Không thể tạo tóm tắt 30 giây.", "error");
    } finally {
      state.recapInFlight = false;
      if (triggerBtn) triggerBtn.disabled = false;
    }
  }

  // --------------------------------------------------------------------------
  // TAB 1: READ-ALONG SYNC VIEWER
  // --------------------------------------------------------------------------
  function findActiveCueIndex(cues, t) {
    if (!cues || !cues.length) return -1;
    let lo = 0;
    let hi = cues.length - 1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      const c = cues[mid];
      if (t < c.start) hi = mid - 1;
      else if (t > c.end) lo = mid + 1;
      else return mid;
    }
    return Math.max(0, Math.min(cues.length - 1, hi));
  }

  function applyRaFontSize() {
    document.documentElement.style.setProperty("--ra-font-size", `${state.raFontSize.toFixed(2)}rem`);
    localStorage.setItem(RA_SIZE_KEY, String(state.raFontSize));
  }

  async function loadReadAlong(book, ch) {
    const body = $("readAlongBody");
    const meta = $("raSyncMeta");
    if (!body) return;

    state.currentSyncData = null;
    state.lastActiveCueIdx = -1;

    if (!ch || ch.has_sync === false) {
      body.innerHTML = `<div class="empty-pane-state"><p>Chương này chưa có dữ liệu đồng bộ chữ (Read-Along).</p></div>`;
      if (meta) meta.textContent = "Chưa có dữ liệu đồng bộ chữ";
      return;
    }

    const cacheKey = `${book.id}|${ch.index}`;
    if (state.syncCache.has(cacheKey)) {
      state.currentSyncData = state.syncCache.get(cacheKey);
      renderReadAlong(state.currentSyncData);
      return;
    }

    body.innerHTML = `<div class="empty-pane-state"><p>⏳ Đang tải văn bản đồng bộ...</p></div>`;

    try {
      const res = await fetch(getChapterSyncUrl(book, ch));
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      state.syncCache.set(cacheKey, data);
      if (
        state.currentBook &&
        String(state.currentBook.id) === String(book.id) &&
        Number(state.currentChapterIdx) === Number(ch.index)
      ) {
        state.currentSyncData = data;
        renderReadAlong(data);
        highlightActiveCue(audio.currentTime || 0);
      }
    } catch (_) {
      body.innerHTML = `<div class="empty-pane-state"><p>Chưa thể tải văn bản đồng bộ cho chương này.</p></div>`;
      if (meta) meta.textContent = "Không có dữ liệu đồng bộ";
    }
  }

  function renderReadAlong(syncData) {
    const body = $("readAlongBody");
    const meta = $("raSyncMeta");
    if (!body) return;

    const cues = Array.isArray(syncData?.cues) ? syncData.cues : [];
    if (!cues.length) {
      body.innerHTML = `<div class="empty-pane-state"><p>Chưa có câu đồng bộ nào cho chương này.</p></div>`;
      return;
    }

    if (meta) meta.textContent = `${cues.length} câu đồng bộ · Chạm câu bất kỳ để nghe`;

    const groups = new Map();
    cues.forEach((c, idx) => {
      const pid = c.p_idx ?? 0;
      if (!groups.has(pid)) groups.set(pid, []);
      groups.get(pid).push({ ...c, _idx: idx });
    });
    const paraMeta = new Map((syncData.paragraphs || []).map((p) => [p.p_idx, p]));

    body.innerHTML = Array.from(groups.entries())
      .sort((a, b) => a[0] - b[0])
      .map(([pid, list]) => {
        const pm = paraMeta.get(pid);
        const cls = pm && pm.is_title ? "ra-para ra-heading" : "ra-para";
        const spans = list
          .map(
            (c) =>
              `<span class="ra-cue" data-cue-idx="${c._idx}" data-start="${Number(c.start || 0)}">${escapeHtml(
                c.text
              )}</span>`
          )
          .join(" ");
        return `<p class="${cls}">${spans}</p>`;
      })
      .join("");

    body.querySelectorAll(".ra-cue").forEach((span) => {
      span.addEventListener("click", () => {
        const st = Number(span.getAttribute("data-start") || 0);
        audio.currentTime = Math.max(0, st);
        audio.play().catch(() => {});
        state.userScrolledUntil = 0;
        $("btnJumpToActive")?.classList.add("hidden");
      });
    });

    state.lastActiveCueIdx = -1;
    highlightActiveCue(audio.currentTime || 0);
  }

  function highlightActiveCue(currentTime) {
    const cues = state.currentSyncData?.cues;
    if (!cues || !cues.length) return;
    const idx = findActiveCueIndex(cues, currentTime);
    if (idx < 0 || idx === state.lastActiveCueIdx) return;

    const body = $("readAlongBody");
    if (!body) return;

    if (state.lastActiveCueIdx >= 0) {
      body.querySelector(`.ra-cue[data-cue-idx="${state.lastActiveCueIdx}"]`)?.classList.remove("is-active");
    }
    const span = body.querySelector(`.ra-cue[data-cue-idx="${idx}"]`);
    if (span) {
      span.classList.add("is-active");
      if (state.autoScroll && Date.now() >= state.userScrolledUntil && state.activeTab === "readalong") {
        // Scroll inside container smoothly without jumping the entire window
        const targetTop = span.offsetTop - body.clientHeight * 0.38;
        body.scrollTo({ top: Math.max(0, targetTop), behavior: "smooth" });
      } else if (Date.now() < state.userScrolledUntil) {
        $("btnJumpToActive")?.classList.remove("hidden");
      }
    }
    state.lastActiveCueIdx = idx;
  }

  function getActiveCueExcerpt() {
    const cues = state.currentSyncData?.cues;
    if (cues && state.lastActiveCueIdx >= 0 && cues[state.lastActiveCueIdx]) {
      return cues[state.lastActiveCueIdx].text || "";
    }
    const ch = getCurrentChapterObj();
    return ch ? `Chương ${ch.index}: ${ch.title || ""}` : "";
  }

  // --------------------------------------------------------------------------
  // TAB 2: CHAPTERS LIST
  // --------------------------------------------------------------------------
  function renderChaptersList() {
    const book = state.currentBook;
    const listEl = $("chaptersList");
    if (!book || !listEl) return;

    const chapters = book.chapters || [];
    const saved = getBookState(book.id);
    const completedSet = new Set((saved.completedChapters || []).map(Number));

    if ($("tabChaptersCount")) $("tabChaptersCount").textContent = String(chapters.length);
    const totalDur =
      Number(book.total_duration_sec) ||
      chapters.reduce((acc, c) => acc + (Number(c.duration_sec) || 0), 0);
    if ($("chaptersSummary")) {
      $("chaptersSummary").textContent = `${chapters.length} chương · Tổng ${fmtHumanDuration(totalDur)} · Đã nghe xong ${completedSet.size} chương`;
    }

    listEl.innerHTML = chapters
      .map((ch) => {
        const isActive = Number(ch.index) === Number(state.currentChapterIdx);
        const isDone = completedSet.has(Number(ch.index));
        const badgeContent = isActive
          ? `<span class="eq-bars${audio.paused ? " is-paused" : ""}"><span></span><span></span><span></span></span>`
          : isDone
          ? "✓"
          : String(ch.index);
        const chDlUrl = buildDownloadUrl(getChapterStreamUrl(book, ch));

        return `
          <div class="chapter-row${isActive ? " is-active" : ""}${isDone ? " is-completed" : ""}" data-ch-idx="${ch.index}" role="button" tabindex="0">
            <div class="chapter-left">
              <span class="chapter-idx-badge">${badgeContent}</span>
              <span class="chapter-title-text">${escapeHtml(ch.title || `Chương ${ch.index}`)}</span>
            </div>
            <div class="chapter-right">
              ${isDone && !isActive ? `<span style="color:var(--success)">✓</span>` : ""}
              <span>${fmtClock(ch.duration_sec || 0)}</span>
              <a href="${escapeHtml(chDlUrl)}" download class="btn-ch-dl" title="Tải xuống chương ${ch.index} (.MP3)" aria-label="Tải chương ${ch.index} MP3">⬇</a>
            </div>
          </div>
        `;
      })
      .join("");

    listEl.querySelectorAll(".btn-ch-dl").forEach((a) => {
      a.addEventListener("click", (e) => e.stopPropagation());
    });

    listEl.querySelectorAll("[data-ch-idx]").forEach((row) => {
      const activate = () => {
        const idx = Number(row.getAttribute("data-ch-idx"));
        if (idx === Number(state.currentChapterIdx)) {
          togglePlayPause();
        } else {
          loadChapter(idx, { seekToSec: 0, autoplay: true });
        }
      };
      row.addEventListener("click", activate);
      row.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          activate();
        }
      });
    });
  }

  function buildDownloadUrl(streamUrl) {
    if (!streamUrl) return "#";
    return streamUrl.includes("?") ? `${streamUrl}&download=1` : `${streamUrl}?download=1`;
  }

  function updateTopDownloadControls(book, ch) {
    const chBtn = $("btnTopDownloadChapter");
    const menu = $("topDownloadMenu");
    const chDlUrl = ch ? buildDownloadUrl(getChapterStreamUrl(book, ch)) : "#";

    if (chBtn) {
      chBtn.href = chDlUrl;
      chBtn.classList.toggle("hidden", !ch);
      if (ch) {
        chBtn.title = `Tải ngay Chương ${ch.index}: ${ch.title || ""} (.MP3)`;
      }
    }

    if (!menu || !book) return;
    const items = [];
    if (ch) {
      items.push(`<a class="dl-menu-item dl-menu-primary" href="${escapeHtml(chDlUrl)}" download role="menuitem"><span>🎧 Tải chương đang nghe (.MP3)</span><small>Ch.${ch.index}</small></a>`);
      if (ch.has_sync !== false) {
        const srtUrl = `/api/audio/${encodeURIComponent(book.id)}/chapter/${encodeURIComponent(ch.index)}/subtitles.srt`;
        items.push(`<a class="dl-menu-item" href="${escapeHtml(srtUrl)}" download role="menuitem"><span>📝 Tải phụ đề chương này (.SRT)</span><small>SRT</small></a>`);
      }
    }
    const dl = book.downloads || {};
    if (dl.mp3) {
      items.push(`<a class="dl-menu-item" href="${escapeHtml(dl.mp3)}" download role="menuitem"><span>🎵 Tải trọn bộ sách nói (.MP3)</span><small>MP3</small></a>`);
    }
    if (dl.m4b) {
      items.push(`<a class="dl-menu-item" href="${escapeHtml(dl.m4b)}" download role="menuitem"><span>📚 Tải cho Apple Books (.M4B)</span><small>M4B</small></a>`);
    }
    if (dl.chapters_zip) {
      items.push(`<a class="dl-menu-item" href="${escapeHtml(dl.chapters_zip)}" download role="menuitem"><span>📦 Tải tất cả các chương (.ZIP)</span><small>ZIP</small></a>`);
    }
    const atts = Array.isArray(book.attachments) ? book.attachments : [];
    if (atts.length) {
      items.push(`<div class="dl-menu-sep"></div>`);
      atts.slice(0, 3).forEach((att) => {
        items.push(`<a class="dl-menu-item" href="${escapeHtml(att.url)}" target="_blank" rel="noopener" download role="menuitem"><span>📄 ${escapeHtml(att.label || "Bản sách chữ")}</span><small>${escapeHtml((att.kind || "").toUpperCase())}</small></a>`);
      });
    }
    items.push(`<div class="dl-menu-sep"></div>`);
    items.push(`<button type="button" class="dl-menu-item" id="btnMenuSaveOffline" role="menuitem"><span>💾 Lưu nghe Offline trên máy này</span><small>PWA</small></button>`);

    menu.innerHTML = items.join("");
    menu.querySelector("#btnMenuSaveOffline")?.addEventListener("click", () => {
      closeTopDownloadMenu();
      switchPanelTab("delivery");
      handleSaveBookOffline();
    });
    menu.querySelectorAll("a.dl-menu-item").forEach((a) => {
      a.addEventListener("click", () => closeTopDownloadMenu());
    });
  }

  function closeTopDownloadMenu() {
    $("topDownloadMenu")?.classList.add("hidden");
    $("btnTopDownloadMenu")?.setAttribute("aria-expanded", "false");
  }

  // --------------------------------------------------------------------------
  // TAB 3: BOOKMARKS & VISUAL ATTACHMENTS
  // --------------------------------------------------------------------------
  function openBookmarkComposer() {
    if (!state.currentBook) return;
    const composer = $("bookmarkComposer");
    const excerpt = getActiveCueExcerpt();
    $("bookmarkComposerTime").textContent = `🔖 Chương ${state.currentChapterIdx} · ${fmtClock(audio.currentTime || 0)}`;
    $("bookmarkExcerptPreview").textContent = excerpt ? `“${excerpt}”` : "Đánh dấu vị trí nghe hiện tại";
    $("bookmarkNoteInput").value = "";
    composer.classList.remove("hidden");
    $("bookmarkNoteInput").focus();
  }

  function closeBookmarkComposer() {
    $("bookmarkComposer")?.classList.add("hidden");
  }

  function commitBookmark() {
    if (!state.currentBook) return;
    const note = ($("bookmarkNoteInput")?.value || "").trim();
    const excerpt = getActiveCueExcerpt().slice(0, 240);
    const list = getBookmarks(state.currentBook.id);
    list.unshift({
      chapterIdx: Number(state.currentChapterIdx || 1),
      time: Math.floor(audio.currentTime || 0),
      excerpt,
      note,
      createdAt: Date.now(),
    });
    saveBookmarks(state.currentBook.id, list.slice(0, 120));
    closeBookmarkComposer();
    renderNotesTab();
    showToast(`🔖 Đã lưu bookmark tại Ch.${state.currentChapterIdx} (${fmtClock(audio.currentTime || 0)})`, "success");
  }

  function renderNotesTab() {
    const book = state.currentBook;
    if (!book) return;
    const bookmarks = getBookmarks(book.id);
    const attachments = Array.isArray(book.attachments) ? book.attachments : [];

    if ($("tabNotesCount")) {
      $("tabNotesCount").textContent = String(bookmarks.length + attachments.length);
    }

    const exportBtn = $("btnExportBookmarksMd");
    if (exportBtn) exportBtn.classList.toggle("hidden", bookmarks.length === 0);

    const bmListEl = $("bookmarksList");
    if (bmListEl) {
      if (!bookmarks.length) {
        bmListEl.innerHTML = `<div class="empty-pane-state" style="padding:18px"><p>Chưa có dấu trang nào. Bấm <strong>🔖 Bookmark</strong> (hoặc phím B) khi nghe đoạn tâm đắc.</p></div>`;
      } else {
        bmListEl.innerHTML = bookmarks
          .map(
            (b, i) => `
              <div class="bookmark-card">
                <button type="button" class="bookmark-jump-btn" data-bm-jump="${i}">
                  <span class="bookmark-time-pill">Chương ${b.chapterIdx} · ${fmtClock(b.time)}</span>
                  ${b.excerpt ? `<span class="bookmark-excerpt">“${escapeHtml(b.excerpt)}”</span>` : ""}
                  ${b.note ? `<span class="bookmark-note">📝 ${escapeHtml(b.note)}</span>` : ""}
                </button>
                <button type="button" class="btn-icon-xs" data-bm-del="${i}" title="Xóa bookmark" aria-label="Xóa bookmark">✕</button>
              </div>
            `
          )
          .join("");

        bmListEl.querySelectorAll("[data-bm-jump]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const bm = bookmarks[Number(btn.getAttribute("data-bm-jump"))];
            if (!bm) return;
            if (Number(bm.chapterIdx) === Number(state.currentChapterIdx)) {
              audio.currentTime = Math.max(0, Number(bm.time || 0));
              audio.play().catch(() => {});
            } else {
              loadChapter(Number(bm.chapterIdx), { seekToSec: Number(bm.time || 0), autoplay: true });
            }
            switchPanelTab("readalong");
          });
        });

        bmListEl.querySelectorAll("[data-bm-del]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const idx = Number(btn.getAttribute("data-bm-del"));
            const next = bookmarks.filter((_, k) => k !== idx);
            saveBookmarks(book.id, next);
            renderNotesTab();
            showToast("Đã xóa bookmark.", "info");
          });
        });
      }
    }

    const attListEl = $("attachmentsList");
    if (attListEl) {
      if (!attachments.length) {
        attListEl.innerHTML = `<div class="empty-pane-state" style="padding:18px"><p>Chưa có tệp sách chữ đính kèm cho cuốn này.</p></div>`;
      } else {
        attListEl.innerHTML = attachments
          .map(
            (att) => `
              <a class="attachment-card" href="${escapeHtml(att.url)}" target="_blank" rel="noopener">
                <div class="attachment-left">
                  <span class="attachment-kind">${escapeHtml(att.kind || "FILE")}</span>
                  <span class="attachment-label">${escapeHtml(att.label || "Tài liệu đính kèm")}</span>
                </div>
                <span aria-hidden="true" style="color:var(--accent);font-weight:700">⬇</span>
              </a>
            `
          )
          .join("");
      }
    }
  }

  // --------------------------------------------------------------------------
  // TAB 4: DELIVERY & SHARE (OFFLINE, ZALO/MESSENGER, PODCAST RSS, FILES)
  // --------------------------------------------------------------------------
  function renderDeliveryTab() {
    const book = state.currentBook;
    if (!book) return;

    // 1. Offline Cache Status
    const isOffline = state.offlineIds.has(String(book.id));
    const isBusy = state.offlineBusyBookId === String(book.id);
    const offlineSupported = OfflineBridge.isSupported();

    const statusEl = $("deliveryOfflineStatus");
    const btnAction = $("btnOfflineAction");
    const btnRemove = $("btnOfflineRemove");

    if (!offlineSupported) {
      statusEl.textContent = "Trình duyệt hiện tại chưa hỗ trợ Cache API Offline (cần HTTPS hoặc localhost).";
      btnAction.disabled = true;
      btnAction.textContent = "Không khả dụng trên trình duyệt này";
      btnRemove.classList.add("hidden");
    } else if (isBusy) {
      btnAction.disabled = true;
      btnAction.textContent = "⏳ Đang lưu Offline...";
      btnRemove.classList.add("hidden");
    } else if (isOffline) {
      statusEl.textContent = "✓ Cuốn sách này đã được lưu sẵn trên thiết bị — có thể nghe mượt kể cả khi bật Chế độ máy bay.";
      btnAction.disabled = false;
      btnAction.textContent = "✓ Đã tải Offline (Cập nhật lại)";
      btnRemove.classList.remove("hidden");
    } else {
      statusEl.textContent = `Lưu toàn bộ ${(book.chapters || []).length} chương âm thanh & bản chữ vào máy để nghe không cần Internet.`;
      btnAction.disabled = false;
      btnAction.textContent = "⬇ Tải nghe Offline";
      btnRemove.classList.add("hidden");
    }

    $("playerTopOfflinePill")?.classList.toggle("hidden", !isOffline);

    // 2. Share Link
    const listenAbsUrl = toAbsUrl(book.listen_url || `/listen/${encodeURIComponent(book.id)}`);
    if ($("shareLinkDisplay")) $("shareLinkDisplay").value = listenAbsUrl;

    // 3. Podcast RSS
    const rssAbsUrl = toAbsUrl(book.rss_url || `/api/podcast/${encodeURIComponent(book.id)}/feed.xml`);
    if ($("rssLinkDisplay")) $("rssLinkDisplay").value = rssAbsUrl;
    if ($("btnOpenApplePodcast")) {
      $("btnOpenApplePodcast").href = toPodcastScheme(rssAbsUrl);
    }

    // 4. Direct File Downloads
    const dlGrid = $("downloadsGrid");
    if (dlGrid) {
      const dl = book.downloads || {};
      const items = [
        {
          url: dl.m4b,
          ext: "M4B Audiobook",
          sub: "Apple Books · BookPlayer (có mục lục chương)",
        },
        {
          url: dl.mp3,
          ext: "MP3 Trọn bộ",
          sub: "1 file MP3 đầy đủ · nghe mọi thiết bị",
        },
        {
          url: dl.chapters_zip,
          ext: "ZIP Từng chương",
          sub: "Gói nén tất cả file chương riêng lẻ",
        },
      ].filter((x) => Boolean(x.url));

      if (!items.length) {
        dlGrid.innerHTML = `<div class="empty-pane-state" style="padding:12px">Chưa có gói tệp tải về cho sách này.</div>`;
      } else {
        dlGrid.innerHTML = items
          .map(
            (item) => `
              <a class="download-file-btn" href="${escapeHtml(item.url)}" download>
                <span class="download-file-ext">⬇ ${escapeHtml(item.ext)}</span>
                <span class="download-file-sub">${escapeHtml(item.sub)}</span>
              </a>
            `
          )
          .join("");
      }
    }
  }

  async function handleSaveBookOffline() {
    const book = state.currentBook;
    if (!book || state.offlineBusyBookId) return;
    if (!OfflineBridge.isSupported()) {
      showToast("Trình duyệt không hỗ trợ lưu Offline.", "error");
      return;
    }

    state.offlineBusyBookId = String(book.id);
    const progWrap = $("offlineProgressWrap");
    const progFill = $("offlineProgressFill");
    const progText = $("offlineProgressText");
    progWrap?.classList.remove("hidden");
    if (progFill) progFill.style.width = "4%";
    if (progText) progText.textContent = "Đang chuẩn bị tải chương...";
    renderDeliveryTab();

    try {
      await OfflineBridge.saveBookOffline(book, (arg1, arg2, arg3) => {
        let pct = 0;
        let label = "Đang tải...";
        if (arg1 && typeof arg1 === "object") {
          const done = Number(arg1.done ?? arg1.completed ?? 0);
          const total = Number(arg1.total ?? (book.chapters || []).length ?? 1);
          const rawPct =
            typeof arg1.percent === "number"
              ? arg1.percent
              : typeof arg1.pct === "number"
              ? arg1.pct
              : total > 0
              ? Math.round((done / total) * 100)
              : 0;
          pct = rawPct;
          const titleSuffix = arg1.currentTitle ? ` · ${arg1.currentTitle}` : "";
          label = arg1.label || `Đang lưu ${done}/${total} (${pct}%)${titleSuffix}`;
        } else {
          const done = Number(arg1 || 0);
          const total = Number(arg2 || (book.chapters || []).length || 1);
          pct = typeof arg3 === "number" ? arg3 : total > 0 ? Math.round((done / total) * 100) : 0;
          label = `Đang lưu ${done}/${total} tệp (${pct}%)`;
        }
        pct = Math.max(2, Math.min(100, Math.round(pct)));
        if (progFill) progFill.style.width = `${pct}%`;
        if (progText) progText.textContent = label;
      });

      await refreshOfflineSnapshot();
      showToast(`✓ Đã tải Offline "${book.title}" thành công!`, "success");
    } catch (err) {
      showToast(err?.message || "Không thể tải sách Offline.", "error");
    } finally {
      state.offlineBusyBookId = null;
      progWrap?.classList.add("hidden");
      renderDeliveryTab();
      renderBooksGrid();
    }
  }

  async function handleRemoveBookOffline() {
    const book = state.currentBook;
    if (!book) return;
    try {
      await OfflineBridge.removeBookOffline(book.id);
      await refreshOfflineSnapshot();
      renderDeliveryTab();
      renderBooksGrid();
      showToast("Đã xóa bản lưu Offline của cuốn sách này.", "info");
    } catch (err) {
      showToast("Không thể xóa dữ liệu Offline.", "error");
    }
  }

  async function shareCurrentBook() {
    const book = state.currentBook;
    if (!book) return;
    const url = toAbsUrl(book.listen_url || `/listen/${encodeURIComponent(book.id)}`);
    const shareData = {
      title: `🎧 Sách nói: ${book.title}`,
      text: `Mời bạn nghe sách nói "${book.title}"${book.author ? ` — ${book.author}` : ""}`,
      url,
    };
    if (navigator.share) {
      try {
        await navigator.share(shareData);
        return;
      } catch (err) {
        if (err && err.name === "AbortError") return;
      }
    }
    await copyText(url, "🔗 Đã sao chép link nghe sách! Dán vào Zalo / Messenger để chia sẻ.");
  }

  function switchPanelTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll(".panel-tab").forEach((btn) => {
      const active = btn.getAttribute("data-tab") === tabName;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
    });

    const panes = {
      readalong: $("tabPaneReadalong"),
      chapters: $("tabPaneChapters"),
      notes: $("tabPaneNotes"),
      delivery: $("tabPaneDelivery"),
    };
    Object.entries(panes).forEach(([k, node]) => {
      if (!node) return;
      node.classList.toggle("hidden", k !== tabName);
      node.classList.toggle("is-active", k === tabName);
    });
  }

  // --------------------------------------------------------------------------
  // PERSISTENT MINI-PLAYER & MOBILE BOTTOM NAV
  // --------------------------------------------------------------------------
  function updateMiniPlayer() {
    const dock = $("miniPlayer");
    if (!dock) return;
    const hasBook = Boolean(state.currentBook && audio.src);
    const shouldShow = state.view === "library" && hasBook;
    dock.classList.toggle("hidden", !shouldShow);
    if (!shouldShow) return;

    const book = state.currentBook;
    const ch = getCurrentChapterObj();
    $("miniTitle").textContent = book.title || "Sách nói";
    $("miniSub").textContent = ch ? `Chương ${ch.index}: ${ch.title || ""}` : "";
    $("btnMiniPlayPause").textContent = audio.paused ? "▶" : "⏸";

    const img = $("miniCoverImg");
    const fb = $("miniCoverFallback");
    if (book.cover_url) {
      img.src = book.cover_url;
      img.classList.remove("hidden");
      fb.classList.add("hidden");
    } else {
      img.classList.add("hidden");
      fb.classList.remove("hidden");
    }
  }

  function updateMobileNavActive() {
    const nav = $("mobileBottomNav");
    if (!nav) return;
    nav.querySelectorAll("[data-nav]").forEach((btn) => {
      const kind = btn.getAttribute("data-nav");
      let active = false;
      if (kind === "playing") active = state.view === "player";
      else if (kind === "offline") active = state.view === "library" && state.filter === "offline";
      else if (kind === "library") active = state.view === "library" && state.filter !== "offline";
      btn.classList.toggle("is-active", active);
    });
  }

  // --------------------------------------------------------------------------
  // MEDIA SESSION API (Lock Screen & CarPlay Controls)
  // --------------------------------------------------------------------------
  function updateMediaSession() {
    if (!("mediaSession" in navigator) || !state.currentBook) return;
    const book = state.currentBook;
    const ch = getCurrentChapterObj();
    try {
      const artwork = book.cover_url
        ? [{ src: toAbsUrl(book.cover_url), sizes: "512x512", type: "image/jpeg" }]
        : [];
      navigator.mediaSession.metadata = new MediaMetadata({
        title: ch ? `Chương ${ch.index}: ${ch.title || ""}` : book.title,
        artist: book.author || book.title || "Sách Nói",
        album: book.title || "BookTranslator Studio",
        artwork,
      });
      if (Number.isFinite(audio.duration) && audio.duration > 0) {
        navigator.mediaSession.setPositionState({
          duration: audio.duration,
          playbackRate: audio.playbackRate || 1,
          position: Math.min(audio.duration, Math.max(0, audio.currentTime || 0)),
        });
      }
    } catch (_) {}
  }

  function bindMediaSessionHandlers() {
    if (!("mediaSession" in navigator)) return;
    const bind = (action, fn) => {
      try {
        navigator.mediaSession.setActionHandler(action, fn);
      } catch (_) {}
    };
    bind("play", () => audio.play().catch(() => {}));
    bind("pause", () => audio.pause());
    bind("seekbackward", (d) => skipBy(-(d?.seekOffset || 15)));
    bind("seekforward", (d) => skipBy(d?.seekOffset || 30));
    bind("seekto", (d) => {
      if (typeof d?.seekTime === "number" && Number.isFinite(d.seekTime)) {
        audio.currentTime = Math.max(0, d.seekTime);
        updateProgressUI();
        updateMediaSession();
      }
    });
    bind("previoustrack", () => stepChapter(-1, true));
    bind("nexttrack", () => stepChapter(1, true));
  }

  // --------------------------------------------------------------------------
  // LIBRARY RSS MODAL
  // --------------------------------------------------------------------------
  function openLibraryRssModal() {
    const absRss = toAbsUrl("/api/podcast/feed.xml");
    $("rssModalUrl").value = absRss;
    $("btnRssModalApple").href = toPodcastScheme(absRss);
    $("rssModal").classList.remove("hidden");
  }

  function closeLibraryRssModal() {
    $("rssModal").classList.add("hidden");
  }

  // --------------------------------------------------------------------------
  // AUDIO ENGINE EVENT LISTENERS
  // --------------------------------------------------------------------------
  function bindAudioEvents() {
    audio.addEventListener("play", () => {
      setPitchPreserved(audio);
      // Smart Rewind on Resume: rewind 3s if paused >= 60s (5s if >= 10m)
      if (state.lastPausedAt > 0 && audio.currentTime > 5) {
        const pausedSec = (Date.now() - state.lastPausedAt) / 1000;
        if (pausedSec >= 60) {
          const rewind = pausedSec >= 600 ? 5 : 3;
          audio.currentTime = Math.max(0, audio.currentTime - rewind);
        }
        state.lastPausedAt = 0;
      }
      ambience.resume();
      setPlayButtonVisual(true, false);
      updateMiniPlayer();
      updateMediaSession();
      if (state.view === "library") renderBooksGrid();
    });

    audio.addEventListener("pause", () => {
      state.lastPausedAt = Date.now();
      ambience.pause();
      setPlayButtonVisual(false, false);
      updateMiniPlayer();
      if (state.currentBook) {
        saveBookState(state.currentBook.id, {
          chapterIdx: state.currentChapterIdx,
          currentTime: Math.floor(audio.currentTime || 0),
          rate: audio.playbackRate || 1.0,
        });
      }
      if (state.view === "library") renderBooksGrid();
    });

    audio.addEventListener("waiting", () => {
      if (!audio.paused) setPlayButtonVisual(true, true);
    });

    audio.addEventListener("playing", () => {
      setPlayButtonVisual(true, false);
    });

    audio.addEventListener("timeupdate", () => {
      const t = audio.currentTime || 0;
      updateProgressUI();
      highlightActiveCue(t);

      if (state.currentBook && Date.now() - state.lastPersistTs > 2500) {
        state.lastPersistTs = Date.now();
        const st = getBookState(state.currentBook.id);
        const completed = new Set((st.completedChapters || []).map(Number));
        if (audio.duration > 10 && t / audio.duration >= 0.94) {
          completed.add(Number(state.currentChapterIdx));
        }
        saveBookState(state.currentBook.id, {
          chapterIdx: state.currentChapterIdx,
          currentTime: Math.floor(t),
          rate: audio.playbackRate || 1.0,
          completedChapters: Array.from(completed),
        });
      }
    });

    audio.addEventListener("ended", () => {
      if (!state.currentBook) return;
      const st = getBookState(state.currentBook.id);
      const completed = new Set((st.completedChapters || []).map(Number));
      completed.add(Number(state.currentChapterIdx));
      saveBookState(state.currentBook.id, {
        chapterIdx: state.currentChapterIdx,
        currentTime: 0,
        completedChapters: Array.from(completed),
      });
      renderChaptersList();

      if (state.sleepMode === "chapter") {
        clearSleepTimer();
        ambience.pause();
        setPlayButtonVisual(false, false);
        showToast("🌙 Đã hết chương — tự dừng theo hẹn giờ tắt.", "info");
        return;
      }

      const chapters = state.currentBook.chapters || [];
      const pos = chapters.findIndex((c) => Number(c.index) === Number(state.currentChapterIdx));
      if (pos >= 0 && pos < chapters.length - 1) {
        const nextCh = chapters[pos + 1];
        loadChapter(nextCh.index, { seekToSec: 0, autoplay: true });
      } else {
        ambience.pause();
        setPlayButtonVisual(false, false);
        showToast("🎉 Chúc mừng! Bạn đã nghe hết cuốn sách này.", "success");
      }
    });

    audio.addEventListener("error", () => {
      setPlayButtonVisual(false, false);
      showToast("Không thể phát luồng âm thanh chương này. Hãy thử lại hoặc kiểm tra mạng.", "error");
    });
  }

  // --------------------------------------------------------------------------
  // UI EVENT BINDINGS
  // --------------------------------------------------------------------------
  function bindUIEvents() {
    // Theme toggle
    $("btnThemeToggle")?.addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme");
      applyTheme(cur === "light" ? "dark" : "light");
    });

    // Brand Home
    $("btnBrandHome")?.addEventListener("click", (e) => {
      e.preventDefault();
      navigateToLibrary(true);
    });

    // Search inputs (desktop + mobile synced)
    const wireSearch = (inputId, clearId) => {
      const inp = $(inputId);
      const clr = $(clearId);
      inp?.addEventListener("input", () => {
        setSearchQuery(inp.value);
        if (state.view === "player" && inp.value.trim()) {
          navigateToLibrary(true);
        }
      });
      clr?.addEventListener("click", () => {
        setSearchQuery("");
        inp?.focus();
      });
    };
    wireSearch("desktopSearchInput", "btnDesktopSearchClear");
    wireSearch("mobileSearchInput", "btnMobileSearchClear");

    // Library filter pills
    document.querySelectorAll("#filterPillsBar .filter-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        setLibraryFilter(btn.getAttribute("data-filter") || "all");
      });
    });

    // Library RSS modal
    $("btnLibraryRss")?.addEventListener("click", openLibraryRssModal);
    $("btnRssModalClose")?.addEventListener("click", closeLibraryRssModal);
    $("rssModal")?.addEventListener("click", (e) => {
      if (e.target === $("rssModal")) closeLibraryRssModal();
    });
    $("btnRssModalCopy")?.addEventListener("click", () => {
      copyText($("rssModalUrl")?.value || "", "📡 Đã sao chép link Podcast RSS cả Thư viện!");
    });

    // Player topbar
    $("btnBackToLibrary")?.addEventListener("click", () => navigateToLibrary(true));
    $("btnTopShare")?.addEventListener("click", shareCurrentBook);
    $("btnTopDownloadMenu")?.addEventListener("click", (e) => {
      e.stopPropagation();
      const menu = $("topDownloadMenu");
      if (!menu) return;
      const open = menu.classList.toggle("hidden") === false;
      $("btnTopDownloadMenu")?.setAttribute("aria-expanded", String(open));
    });
    document.addEventListener("click", (e) => {
      const wrap = $("btnTopDownloadMenu")?.closest(".dl-menu-wrap");
      if (wrap && !wrap.contains(e.target)) {
        closeTopDownloadMenu();
      }
    });

    // Transport controls
    $("btnPlayPause")?.addEventListener("click", togglePlayPause);
    $("btnSkipBack")?.addEventListener("click", () => skipBy(-15));
    $("btnSkipFwd")?.addEventListener("click", () => skipBy(30));
    $("btnPrevChapter")?.addEventListener("click", () => stepChapter(-1, !audio.paused));
    $("btnNextChapter")?.addEventListener("click", () => stepChapter(1, !audio.paused));

    // Scrubber
    const scrubber = $("playerScrubber");
    scrubber?.addEventListener("input", () => {
      state.isScrubbing = true;
      const pct = Number(scrubber.value) / 10;
      scrubber.style.setProperty("--progress", `${pct}%`);
      const ch = getCurrentChapterObj();
      const dur = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : Number(ch?.duration_sec || 0);
      const previewSec = (pct / 100) * dur;
      if ($("timeElapsed")) $("timeElapsed").textContent = fmtClock(previewSec);
      const rate = Math.max(0.5, Number(audio.playbackRate || 1));
      if ($("timeRemaining")) $("timeRemaining").textContent = `-${fmtClock(Math.max(0, dur - previewSec) / rate)}`;
    });

    const commitScrub = () => {
      if (!state.isScrubbing) return;
      state.isScrubbing = false;
      const pct = Number(scrubber.value) / 1000;
      const ch = getCurrentChapterObj();
      const dur = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : Number(ch?.duration_sec || 0);
      if (dur > 0) {
        audio.currentTime = Math.max(0, Math.min(dur - 0.1, pct * dur));
        highlightActiveCue(audio.currentTime);
        updateProgressUI();
        updateMediaSession();
      }
    };
    scrubber?.addEventListener("change", commitScrub);
    scrubber?.addEventListener("pointerup", commitScrub);

    // Utility Popovers
    renderSpeedGrid();
    $("btnSpeedToggle")?.addEventListener("click", (e) => {
      e.stopPropagation();
      togglePopover("btnSpeedToggle", "popoverSpeed");
    });
    $("btnSleepToggle")?.addEventListener("click", (e) => {
      e.stopPropagation();
      togglePopover("btnSleepToggle", "popoverSleep");
    });
    $("btnAmbienceToggle")?.addEventListener("click", (e) => {
      e.stopPropagation();
      togglePopover("btnAmbienceToggle", "popoverAmbience");
    });

    document.querySelectorAll("#sleepOptionsList .option-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        setSleepTimer(chip.getAttribute("data-sleep") || "0");
        closeAllPopovers();
      });
    });

    document.querySelectorAll("#ambienceOptionsList .option-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        setAmbienceMode(chip.getAttribute("data-ambience") || "off");
      });
    });

    $("ambienceVolRange")?.addEventListener("input", (e) => {
      const v = Number(e.target.value || 0.11);
      ambience.setVolume(v);
      const pct = Math.round((v / 0.35) * 100);
      if ($("ambienceVolLabel")) $("ambienceVolLabel").textContent = `${pct}%`;
    });

    // Close popovers when clicking outside
    document.addEventListener("click", (e) => {
      if (!e.target.closest(".utility-item")) {
        closeAllPopovers();
      }
    });

    // 30s Recap
    $("btnRecapTrigger")?.addEventListener("click", requestRecap30s);
    $("btnRecapAccept")?.addEventListener("click", requestRecap30s);
    $("btnRecapDismiss")?.addEventListener("click", () => hideRecapBanner(true));
    $("btnRecapClose")?.addEventListener("click", () => hideRecapBanner(true));

    // Bookmarks
    $("btnBookmarkTrigger")?.addEventListener("click", openBookmarkComposer);
    $("btnBookmarkCancel")?.addEventListener("click", closeBookmarkComposer);
    $("btnBookmarkSave")?.addEventListener("click", commitBookmark);
    $("bookmarkNoteInput")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        commitBookmark();
      }
    });

    $("btnExportBookmarksMd")?.addEventListener("click", () => {
      if (!state.currentBook) return;
      const list = getBookmarks(state.currentBook.id);
      if (!list.length) return;
      const md =
        `# Ghi chú Sách nói — ${state.currentBook.title}\n\n` +
        list
          .map(
            (b) =>
              `- **[Chương ${b.chapterIdx} · ${fmtClock(b.time)}]** ${b.excerpt}${
                b.note ? `\n  - *Ghi chú:* ${b.note}` : ""
              }`
          )
          .join("\n");
      copyText(md, "📋 Đã copy toàn bộ ghi chú dạng Markdown!");
    });

    // Content Panel Tabs
    document.querySelectorAll(".panel-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        switchPanelTab(btn.getAttribute("data-tab") || "readalong");
      });
    });

    // Read-Along controls
    applyRaFontSize();
    $("btnRaFontDec")?.addEventListener("click", () => {
      state.raFontSize = Math.max(0.88, Math.round((state.raFontSize - 0.08) * 100) / 100);
      applyRaFontSize();
    });
    $("btnRaFontInc")?.addEventListener("click", () => {
      state.raFontSize = Math.min(1.56, Math.round((state.raFontSize + 0.08) * 100) / 100);
      applyRaFontSize();
    });
    $("btnRaAutoScroll")?.addEventListener("click", (e) => {
      state.autoScroll = !state.autoScroll;
      e.currentTarget.classList.toggle("is-on", state.autoScroll);
      if (state.autoScroll) {
        state.userScrolledUntil = 0;
        $("btnJumpToActive")?.classList.add("hidden");
      }
    });

    const raBody = $("readAlongBody");
    const isCueVisible = (body, idx) => {
      if (!body || idx < 0) return true;
      const span = body.querySelector(`.ra-cue[data-cue-idx="${idx}"]`);
      if (!span) return true;
      const top = span.offsetTop;
      const bottom = top + span.offsetHeight;
      return bottom >= body.scrollTop && top <= body.scrollTop + body.clientHeight;
    };
    const updateJumpButtonVisibility = () => {
      if (
        state.lastActiveCueIdx >= 0 &&
        (!audio.paused || (audio.currentTime || 0) > 0.5) &&
        !isCueVisible(raBody, state.lastActiveCueIdx)
      ) {
        $("btnJumpToActive")?.classList.remove("hidden");
      } else {
        $("btnJumpToActive")?.classList.add("hidden");
      }
    };
    const markUserScroll = () => {
      state.userScrolledUntil = Date.now() + 7000;
      updateJumpButtonVisibility();
    };
    raBody?.addEventListener("wheel", markUserScroll, { passive: true });
    raBody?.addEventListener("touchstart", markUserScroll, { passive: true });
    raBody?.addEventListener("scroll", updateJumpButtonVisibility, { passive: true });

    $("btnJumpToActive")?.addEventListener("click", () => {
      state.userScrolledUntil = 0;
      $("btnJumpToActive")?.classList.add("hidden");
      if (state.lastActiveCueIdx >= 0 && raBody) {
        const activeSpan = raBody.querySelector(`.ra-cue[data-cue-idx="${state.lastActiveCueIdx}"]`);
        if (activeSpan) {
          const targetTop = activeSpan.offsetTop - raBody.clientHeight * 0.38;
          raBody.scrollTo({ top: Math.max(0, targetTop), behavior: "smooth" });
        }
      }
    });

    // Delivery & Share actions
    $("btnOfflineAction")?.addEventListener("click", handleSaveBookOffline);
    $("btnOfflineRemove")?.addEventListener("click", handleRemoveBookOffline);
    $("btnShareNative")?.addEventListener("click", shareCurrentBook);
    $("btnCopyShareLink")?.addEventListener("click", () => {
      copyText($("shareLinkDisplay")?.value || "", "🔗 Đã sao chép link nghe sách!");
    });
    $("btnCopyBookRss")?.addEventListener("click", () => {
      copyText($("rssLinkDisplay")?.value || "", "📡 Đã sao chép link Podcast RSS!");
    });

    // Mini-player controls
    $("miniOpenPlayerBtn")?.addEventListener("click", () => {
      if (state.currentBook) navigateToPlayer(state.currentBook, { autoplay: false, push: true });
    });
    $("btnMiniPlayPause")?.addEventListener("click", togglePlayPause);
    $("btnMiniBack")?.addEventListener("click", () => skipBy(-15));
    $("btnMiniFwd")?.addEventListener("click", () => skipBy(30));
    $("btnMiniClose")?.addEventListener("click", () => {
      audio.pause();
      audio.removeAttribute("src");
      audio.load();
      ambience.pause();
      state.currentBook = null;
      updateMiniPlayer();
      renderBooksGrid();
    });

    // Mobile Bottom Navigation
    document.querySelectorAll("#mobileBottomNav [data-nav]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.getAttribute("data-nav");
        if (target === "library") {
          if (state.filter === "offline") setLibraryFilter("all");
          navigateToLibrary(true);
        } else if (target === "offline") {
          setLibraryFilter("offline");
          navigateToLibrary(true);
        } else if (target === "playing") {
          const book = state.currentBook || findLatestListenedBook() || state.books.find((b) => b.has_audiobook);
          if (book) {
            navigateToPlayer(book, { autoplay: false, push: true });
          } else {
            showToast("Chưa có sách nói nào để phát.", "info");
          }
        }
      });
    });

    // History Back / Forward
    window.addEventListener("popstate", () => {
      const route = parseRouteFromLocation();
      if (route.view === "player" && route.jobId) {
        navigateToPlayer(route.jobId, { autoplay: false, push: false });
      } else {
        navigateToLibrary(false);
      }
    });

    // PWA Install Prompt
    window.addEventListener("beforeinstallprompt", (e) => {
      e.preventDefault();
      state.deferredInstallPrompt = e;
      $("btnInstallPwa")?.classList.remove("hidden");
    });

    window.addEventListener("appinstalled", () => {
      state.deferredInstallPrompt = null;
      $("btnInstallPwa")?.classList.add("hidden");
      showToast("📲 Đã cài đặt ứng dụng Sách Nói thành công!", "success");
    });

    $("btnInstallPwa")?.addEventListener("click", async () => {
      if (!state.deferredInstallPrompt) return;
      try {
        state.deferredInstallPrompt.prompt();
        const choice = await state.deferredInstallPrompt.userChoice;
        if (choice && choice.outcome === "accepted") {
          $("btnInstallPwa")?.classList.add("hidden");
        }
      } catch (_) {}
      state.deferredInstallPrompt = null;
    });

    // Keyboard shortcuts
    document.addEventListener("keydown", (e) => {
      const tag = (e.target && e.target.tagName) || "";
      const isInput = ["INPUT", "TEXTAREA", "SELECT"].includes(tag) || e.target?.isContentEditable;

      if (e.key === "Escape") {
        closeAllPopovers();
        closeTopDownloadMenu();
        closeLibraryRssModal();
        closeBookmarkComposer();
        return;
      }

      if (isInput) return;

      if (e.key === "/" && state.view === "library") {
        e.preventDefault();
        $("desktopSearchInput")?.focus();
        return;
      }

      if (!state.currentBook || !audio.src) return;

      if (e.code === "Space" || e.key === "k" || e.key === "K") {
        e.preventDefault();
        togglePlayPause();
      } else if (e.key === "ArrowLeft" && e.shiftKey) {
        e.preventDefault();
        stepChapter(-1, !audio.paused);
      } else if (e.key === "ArrowRight" && e.shiftKey) {
        e.preventDefault();
        stepChapter(1, !audio.paused);
      } else if (e.key === "ArrowLeft" || e.key === "j" || e.key === "J") {
        e.preventDefault();
        skipBy(-15);
      } else if (e.key === "ArrowRight" || e.key === "l" || e.key === "L") {
        e.preventDefault();
        skipBy(30);
      } else if ((e.key === "b" || e.key === "B") && state.view === "player") {
        e.preventDefault();
        openBookmarkComposer();
      } else if (e.key === "[" || e.key === "]") {
        e.preventDefault();
        const curIdx = SPEEDS.findIndex((s) => Math.abs(s - (audio.playbackRate || 1)) < 0.01);
        const baseIdx = curIdx >= 0 ? curIdx : 2;
        const nextIdx = Math.max(0, Math.min(SPEEDS.length - 1, baseIdx + (e.key === "]" ? 1 : -1)));
        setPlaybackSpeed(SPEEDS[nextIdx], true);
      }
    });
  }

  // --------------------------------------------------------------------------
  // BOOTSTRAP
  // --------------------------------------------------------------------------
  async function boot() {
    initTheme();
    bindAudioEvents();
    bindMediaSessionHandlers();
    bindUIEvents();
    OfflineBridge.registerSW();
    await fetchLibrary();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
