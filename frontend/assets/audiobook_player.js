/* ==========================================================================
   Flagship Audiobook Player Module
   Read-Along Karaoke Sync, Sleep Timer (smooth fade-out), Web Audio Ambience
   Mixer, Auto-Resume + Smart Rewind, Timestamped Bookmarks, Persistent
   Mini-Player, Media Session API & Keyboard Shortcuts
   ========================================================================== */
(() => {
  "use strict";

  const STATE_KEY = "bth_ab_playback_v2";
  const BOOKMARKS_KEY = "bth_ab_bookmarks_v2";

  const el = (id) => document.getElementById(id);

  function fmtClock(sec) {
    sec = Math.max(0, Math.floor(Number(sec) || 0));
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    const pad = (n) => String(n).padStart(2, "0");
    return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function readJsonLS(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch (_) {
      return fallback;
    }
  }

  function writeJsonLS(key, val) {
    try {
      localStorage.setItem(key, JSON.stringify(val));
    } catch (_) {}
  }

  // -------------------------------------------------------------------------
  // 1. WEB AUDIO API LIVE AMBIENCE SYNTHESIZER (Zero external audio files!)
  // -------------------------------------------------------------------------
  const ambience = {
    ctx: null,
    gain: null,
    nodes: [],
    mode: "off",
    volume: 0.1,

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
          data[i] = lastOut * 3.2;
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
      master.gain.setTargetAtTime(this.volume, ctx.currentTime, 0.15);

      const src = ctx.createBufferSource();
      const filter = ctx.createBiquadFilter();
      if (this.mode === "rain") {
        src.buffer = this._createNoiseBuffer(ctx, "pink");
        filter.type = "bandpass";
        filter.frequency.value = 1100;
        filter.Q.value = 0.65;
      } else if (this.mode === "fireplace") {
        src.buffer = this._createNoiseBuffer(ctx, "brown");
        filter.type = "lowpass";
        filter.frequency.value = 420;
      } else if (this.mode === "night") {
        src.buffer = this._createNoiseBuffer(ctx, "brown");
        filter.type = "lowpass";
        filter.frequency.value = 260;
      } else {
        // Warm soft lo-fi drone + gentle filtered air
        src.buffer = this._createNoiseBuffer(ctx, "brown");
        filter.type = "lowpass";
        filter.frequency.value = 340;
        [130.81, 196.0, 261.63].forEach((freq) => {
          const osc = ctx.createOscillator();
          const og = ctx.createGain();
          osc.type = "sine";
          osc.frequency.value = freq;
          og.gain.value = 0.08;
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
      this.volume = Math.max(0, Math.min(0.4, Number(vol) || 0));
      if (this.ctx && this.gain) {
        this.gain.gain.setTargetAtTime(this.volume, this.ctx.currentTime, 0.08);
      }
    },

    pause() {
      if (this.ctx && this.gain) {
        this.gain.gain.setTargetAtTime(0.0001, this.ctx.currentTime, 0.2);
      }
    },

    resume() {
      if (this.mode !== "off") {
        if (!this.nodes.length) {
          this.start(this.mode, this.volume);
        } else if (this.ctx && this.gain) {
          if (this.ctx.state === "suspended") this.ctx.resume().catch(() => {});
          this.gain.gain.setTargetAtTime(this.volume, this.ctx.currentTime, 0.2);
        }
      }
    },
  };

  // -------------------------------------------------------------------------
  // 2. READ-ALONG SYNC, PLAYBACK MEMORY, SLEEP TIMER & BOOKMARKS STATE
  // -------------------------------------------------------------------------
  const syncCache = new Map();
  let currentJob = null;
  let currentChapterIdx = 0;
  let currentSyncData = null;
  let lastActiveCueId = -1;
  let userScrolledUntil = 0;
  let lastPausedAt = 0;
  let readAlongVisible = true;
  let onToast = (msg) => console.log(msg);
  let onOpenAudiobookTab = () => {};
  let onPlayChapter = () => {};
  let getCurrentVoices = () => [];
  let onJobAudiobookUpdated = () => {};

  // Phase 2: 30s Catch-Up Recap state
  const TWELVE_HOURS_MS = 12 * 60 * 60 * 1000;
  const recapCheckedJobs = new Set();
  const recapPromptDismissedJobs = new Set();
  let recapInFlight = false;

  // Sleep Timer state
  let sleepMode = "0"; // "0" | "15" | "30" | "45" | "60" | "chapter"
  let sleepEndEpochMs = 0;
  let sleepInterval = null;
  let baseAudioVolume = 1.0;

  function getBookState(jobId) {
    const all = readJsonLS(STATE_KEY, {});
    return all[jobId] || { chapterIdx: 1, currentTime: 0, rate: 1.0, completedChapters: [], updatedAt: 0 };
  }

  function saveBookState(jobId, patch) {
    if (!jobId) return;
    const all = readJsonLS(STATE_KEY, {});
    const prev = all[jobId] || { chapterIdx: 1, currentTime: 0, rate: 1.0, completedChapters: [] };
    all[jobId] = { ...prev, ...patch, updatedAt: Date.now() };
    writeJsonLS(STATE_KEY, all);
  }

  function getBookmarks(jobId) {
    const all = readJsonLS(BOOKMARKS_KEY, {});
    return Array.isArray(all[jobId]) ? all[jobId] : [];
  }

  function saveBookmarks(jobId, list) {
    if (!jobId) return;
    const all = readJsonLS(BOOKMARKS_KEY, {});
    all[jobId] = list;
    writeJsonLS(BOOKMARKS_KEY, all);
  }

  function setPitchPreserved(audioEl) {
    if (!audioEl) return;
    if ("preservesPitch" in audioEl) audioEl.preservesPitch = true;
    if ("mozPreservesPitch" in audioEl) audioEl.mozPreservesPitch = true;
    if ("webkitPreservesPitch" in audioEl) audioEl.webkitPreservesPitch = true;
  }

  function updateMediaSession(job, ch, audioEl) {
    if (!("mediaSession" in navigator) || !job || !ch) return;
    try {
      navigator.mediaSession.metadata = new MediaMetadata({
        title: `Chương ${ch.index}: ${ch.title || ""}`,
        artist: job.title || "AI Book Translator Hub",
        album: "BookTranslator Studio Audiobook",
      });
      if (audioEl && Number.isFinite(audioEl.duration) && audioEl.duration > 0) {
        navigator.mediaSession.setPositionState({
          duration: audioEl.duration,
          playbackRate: audioEl.playbackRate || 1,
          position: Math.min(audioEl.duration, Math.max(0, audioEl.currentTime || 0)),
        });
      }
    } catch (_) {}
  }

  function updateRemainingTimeUI() {
    const badge = el("abRemainingBadge");
    const audioEl = el("abAudioElement");
    if (!badge || !currentJob || !currentJob.audiobook) return;
    const rate = Math.max(0.5, Number(audioEl?.playbackRate || 1));
    const chapters = (currentJob.audiobook.chapters || []).filter((c) => c.status === "ready" || c.filename);
    const ch = chapters.find((c) => Number(c.index) === Number(currentChapterIdx));
    const chDur = Number(audioEl?.duration) || Number(ch?.duration_sec || 0);
    const chLeft = Math.max(0, chDur - Number(audioEl?.currentTime || 0));
    const laterDur = chapters
      .filter((c) => Number(c.index) > Number(currentChapterIdx))
      .reduce((acc, c) => acc + Number(c.duration_sec || 0), 0);
    const chAdj = chLeft / rate;
    const bookAdj = (chLeft + laterDur) / rate;
    badge.textContent = `Còn lại: ${fmtClock(chAdj)} ch · ${fmtClock(bookAdj)} cuốn`;
  }

  function updateMiniPlayer() {
    const dock = el("abMiniPlayer");
    const audioEl = el("abAudioElement");
    if (!dock || !audioEl || !currentJob) return;
    const abPane = el("subtabAudiobookPane");
    const paneHidden = !abPane || abPane.classList.contains("hidden");
    const shouldShow = paneHidden && (!audioEl.paused || audioEl.currentTime > 0);
    dock.classList.toggle("hidden", !shouldShow);

    const chs = (currentJob.audiobook && currentJob.audiobook.chapters) || [];
    const ch = chs.find((c) => Number(c.index) === Number(currentChapterIdx));
    if (el("abMiniTitle")) el("abMiniTitle").textContent = currentJob.title || "Sách nói";
    if (el("abMiniSub")) el("abMiniSub").textContent = ch ? `Chương ${ch.index}: ${ch.title}` : "";
    if (el("btnAbMiniPlayPause")) el("btnAbMiniPlayPause").textContent = audioEl.paused ? "▶" : "⏸";
    if (el("abMiniTime")) {
      el("abMiniTime").textContent = `${fmtClock(audioEl.currentTime)} / ${fmtClock(audioEl.duration || ch?.duration_sec || 0)}`;
    }
  }

  // -------------------------------------------------------------------------
  // 3. READ-ALONG SYNC VIEWER (Binary Search + Click-to-Seek + Smart Scroll)
  // -------------------------------------------------------------------------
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

  function closeSegmentEditor() {
    const body = el("abReadAlongBody");
    if (!body) return;
    body.querySelectorAll(".ab-seg-editor").forEach((n) => n.remove());
    body.querySelectorAll(".ab-cue.is-editing-cue").forEach((n) => n.classList.remove("is-editing-cue"));
  }

  function findSegmentMeta(segIdx) {
    if (!currentSyncData || !Array.isArray(currentSyncData.segments)) return null;
    return currentSyncData.segments.find((s) => Number(s.seg_idx) === Number(segIdx)) || null;
  }

  async function regenerateSegment(segIdx, editedText, selectedVoice, editorEl, cue, seg) {
    if (!currentJob || !currentChapterIdx) return;
    const submitBtn = editorEl.querySelector(".ab-seg-submit-btn");
    const cancelBtn = editorEl.querySelector(".ab-seg-cancel-btn");
    const textInput = editorEl.querySelector(".ab-seg-text-input");
    const voiceSelect = editorEl.querySelector(".ab-seg-voice-select");
    const origLabel = submitBtn ? submitBtn.textContent : "";

    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.innerHTML = `<span class="ab-inline-spinner"></span> Đang thu âm lại...`;
    }
    if (cancelBtn) cancelBtn.disabled = true;
    if (textInput) textInput.disabled = true;
    if (voiceSelect) voiceSelect.disabled = true;

    const payload = { segment_index: Number(segIdx) };
    const cleanText = String(editedText || "").trim();
    if (cleanText) {
      payload.spoken_text = cleanText;
      if (!seg || !seg.spoken_text || seg.spoken_text === seg.display_text) {
        payload.new_text = cleanText;
      }
    }
    if (selectedVoice) payload.voice = selectedVoice;
    const moodVal = el("abMoodSelect")?.value;
    if (moodVal) payload.mood = moodVal;

    try {
      const url = `/api/jobs/${encodeURIComponent(currentJob.id)}/audiobook/chapter/${encodeURIComponent(
        String(currentChapterIdx)
      )}/regenerate-segment`;
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      let data = {};
      try {
        data = await res.json();
      } catch (_) {}
      if (!res.ok || !data.ok) {
        const msg =
          (data && (data.detail || data.error || data.message)) ||
          `Lỗi thu âm lại đoạn (HTTP ${res.status})`;
        throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
      }

      const audioEl = el("abAudioElement");
      const prevTime = Number(audioEl?.currentTime || 0);
      const wasPlaying = Boolean(audioEl && !audioEl.paused);
      const ts = Date.now();

      // Update in-memory job audiobook metadata if returned
      if (data.audiobook && currentJob) {
        currentJob.audiobook = data.audiobook;
      } else if (data.chapter && currentJob && currentJob.audiobook && Array.isArray(currentJob.audiobook.chapters)) {
        const idxPos = currentJob.audiobook.chapters.findIndex(
          (c) => Number(c.index) === Number(currentChapterIdx)
        );
        if (idxPos >= 0) currentJob.audiobook.chapters[idxPos] = data.chapter;
      }
      onJobAudiobookUpdated(currentJob.id, data.audiobook || null, data.chapter || null);

      closeSegmentEditor();

      // Update cache-busted chapter audio & smoothly restore timestamp
      if (audioEl) {
        const freshUrl = `/api/audio/${encodeURIComponent(currentJob.id)}/chapter/${currentChapterIdx}?t=${ts}`;
        const restoreTime = Number.isFinite(prevTime) && prevTime > 0
          ? prevTime
          : Number(data.segment?.start ?? cue?.start ?? 0);
        const onReady = () => {
          setPitchPreserved(audioEl);
          const dur = Number.isFinite(audioEl.duration) ? audioEl.duration : restoreTime + 1;
          audioEl.currentTime = Math.max(0, Math.min(restoreTime, Math.max(0, dur - 0.3)));
          updateRemainingTimeUI();
          updateMiniPlayer();
          if (wasPlaying) {
            audioEl.play().catch(() => {});
          }
        };
        audioEl.src = freshUrl;
        audioEl.setAttribute("data-src-url", freshUrl);
        audioEl.addEventListener("loadedmetadata", onReady, { once: true });
        audioEl.load();
      }

      // Reload fresh sync.json (bypassing cache)
      const chs = (currentJob.audiobook && currentJob.audiobook.chapters) || [];
      const ch =
        data.chapter ||
        chs.find((c) => Number(c.index) === Number(currentChapterIdx)) || {
          index: currentChapterIdx,
          has_sync: true,
        };
      await loadReadAlongForChapter(currentJob, ch, ts);
      highlightActiveCue(Number(audioEl?.currentTime || prevTime || 0));
      onToast(`✅ Đã thu âm lại đoạn #${Number(segIdx) + 1} thành công!`, "success");
    } catch (err) {
      onToast(err.message || "Không thể thu âm lại đoạn này.", "error");
      if (submitBtn) {
        submitBtn.disabled = false;
        submitBtn.textContent = origLabel || "⚡ Thu âm lại đoạn này";
      }
      if (cancelBtn) cancelBtn.disabled = false;
      if (textInput) textInput.disabled = false;
      if (voiceSelect) voiceSelect.disabled = false;
    }
  }

  function openSegmentEditor(cueWrap, cue, segIdx) {
    closeSegmentEditor();
    if (!cueWrap || !currentJob) return;

    const seg = findSegmentMeta(segIdx);
    const initialText = (seg && (seg.spoken_text || seg.display_text)) || (cue && cue.text) || "";
    const curVoice = (seg && seg.voice) || "";
    const voices = getCurrentVoices() || [];

    const cueSpan = cueWrap.querySelector(".ab-cue");
    cueSpan?.classList.add("is-editing-cue");

    const voiceOptions = [
      `<option value="">— Giữ nguyên giọng hiện tại${curVoice ? ` (${escapeHtml(curVoice)})` : ""} —</option>`,
      ...voices.map(
        (v) =>
          `<option value="${escapeHtml(v.id)}"${v.id === curVoice ? " selected" : ""}>${escapeHtml(
            v.name || v.id
          )}</option>`
      ),
    ].join("");

    const kindBadge =
      seg && seg.kind
        ? `<span class="badge-pill ab-seg-kind-pill">${escapeHtml(seg.kind)}</span>`
        : "";

    const editor = document.createElement("div");
    editor.className = "ab-seg-editor";
    editor.setAttribute("data-seg-idx", String(segIdx));
    editor.innerHTML = `
      <div class="ab-seg-editor-header">
        <div class="ab-seg-editor-title">
          <strong>🔄 Thu âm lại đoạn #${Number(segIdx) + 1}</strong>
          ${kindBadge}
        </div>
        <span class="text-xs text-muted">Sửa phiên âm hoặc đổi giọng rồi bấm Thu âm lại</span>
      </div>
      <textarea class="input-textarea ab-seg-text-input" rows="2" placeholder="Nhập nội dung đọc (spoken text)...">${escapeHtml(
        initialText
      )}</textarea>
      <div class="ab-seg-editor-controls">
        <select class="input-select-sm ab-seg-voice-select" title="Chọn giọng đọc riêng cho đoạn này">
          ${voiceOptions}
        </select>
        <div class="ab-seg-editor-actions">
          <button type="button" class="btn btn-primary btn-sm ab-seg-submit-btn">⚡ Thu âm lại đoạn này</button>
          <button type="button" class="btn btn-ghost-sm ab-seg-cancel-btn">Hủy</button>
        </div>
      </div>
    `;

    cueWrap.insertAdjacentElement("afterend", editor);

    const textInput = editor.querySelector(".ab-seg-text-input");
    const voiceSelect = editor.querySelector(".ab-seg-voice-select");
    editor.querySelector(".ab-seg-cancel-btn")?.addEventListener("click", () => closeSegmentEditor());
    editor.querySelector(".ab-seg-submit-btn")?.addEventListener("click", () => {
      regenerateSegment(segIdx, textInput?.value || "", voiceSelect?.value || "", editor, cue, seg);
    });
    textInput?.focus();
    editor.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function renderReadAlongBody(syncData) {
    const body = el("abReadAlongBody");
    const card = el("abReadAlongCard");
    if (!body || !card) return;
    if (!syncData || !Array.isArray(syncData.cues) || !syncData.cues.length) {
      card.classList.add("hidden");
      return;
    }
    card.classList.toggle("hidden", !readAlongVisible);

    // Group cues by p_idx for clean literary paragraph layout
    const groups = new Map();
    syncData.cues.forEach((c, idx) => {
      const pid = c.p_idx ?? 0;
      if (!groups.has(pid)) groups.set(pid, []);
      groups.get(pid).push({ ...c, _idx: idx });
    });
    const paraMeta = new Map((syncData.paragraphs || []).map((p) => [p.p_idx, p]));

    const html = Array.from(groups.entries())
      .sort((a, b) => a[0] - b[0])
      .map(([pid, cues]) => {
        const meta = paraMeta.get(pid);
        const cls = meta && meta.is_title ? "ab-ra-para ab-ra-heading" : "ab-ra-para";
        const spans = cues
          .map((c) => {
            const hasSeg = c.seg_idx !== null && c.seg_idx !== undefined;
            const cueSpan = `<span class="ab-cue" data-cue-idx="${c._idx}" data-start="${c.start}"${
              hasSeg ? ` data-seg-idx="${c.seg_idx}"` : ""
            }>${escapeHtml(c.text)}</span>`;
            if (!hasSeg) return cueSpan;
            return `<span class="ab-cue-wrap">${cueSpan}<button type="button" class="ab-cue-regen-btn" data-cue-idx="${c._idx}" data-seg-idx="${c.seg_idx}" title="Tạo lại riêng đoạn đọc lỗi này" aria-label="Tạo lại riêng đoạn đọc lỗi này">🔄</button></span>`;
          })
          .join(" ");
        return `<div class="${cls}" data-p-idx="${pid}">${spans}</div>`;
      })
      .join("");

    body.innerHTML = html;
    lastActiveCueId = -1;

    body.querySelectorAll(".ab-cue").forEach((span) => {
      span.addEventListener("click", () => {
        const audioEl = el("abAudioElement");
        if (!audioEl) return;
        const st = Number(span.getAttribute("data-start") || 0);
        audioEl.currentTime = Math.max(0, st);
        audioEl.play().catch(() => {});
        userScrolledUntil = 0;
        el("btnAbJumpToActive")?.classList.add("hidden");
      });
    });

    body.querySelectorAll(".ab-cue-regen-btn").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const cueIdx = Number(btn.getAttribute("data-cue-idx"));
        const segIdx = Number(btn.getAttribute("data-seg-idx"));
        const cue = syncData.cues[cueIdx];
        const wrap = btn.closest(".ab-cue-wrap");
        openSegmentEditor(wrap, cue, segIdx);
      });
    });
  }

  async function loadReadAlongForChapter(job, ch, forceBust = 0) {
    const lkSrt = el("abLinkSrt");
    const lkVtt = el("abLinkVtt");
    if (!job || !ch || (!ch.has_sync && !forceBust)) {
      currentSyncData = null;
      el("abReadAlongCard")?.classList.add("hidden");
      lkSrt?.classList.add("hidden");
      lkVtt?.classList.add("hidden");
      return;
    }
    const base = `/api/audio/${encodeURIComponent(job.id)}/chapter/${ch.index}`;
    if (lkSrt) { lkSrt.href = `${base}/subtitles.srt`; lkSrt.classList.remove("hidden"); }
    if (lkVtt) { lkVtt.href = `${base}/subtitles.vtt`; lkVtt.classList.remove("hidden"); }

    const cachePrefix = `${job.id}|${ch.index}|`;
    const cacheKey = `${cachePrefix}${forceBust || ch.built_at || ch.filename || ""}`;
    if (forceBust) {
      for (const k of Array.from(syncCache.keys())) {
        if (k.startsWith(cachePrefix)) syncCache.delete(k);
      }
    } else if (syncCache.has(cacheKey)) {
      currentSyncData = syncCache.get(cacheKey);
      renderReadAlongBody(currentSyncData);
      return;
    }
    try {
      const qs = forceBust
        ? `t=${encodeURIComponent(String(forceBust))}`
        : `v=${encodeURIComponent(String(ch.built_at || ""))}`;
      const res = await fetch(`${base}/sync?${qs}`);
      if (!res.ok) {
        currentSyncData = null;
        el("abReadAlongCard")?.classList.add("hidden");
        return;
      }
      const data = await res.json();
      syncCache.set(cacheKey, data);
      if (currentJob && currentJob.id === job.id && Number(currentChapterIdx) === Number(ch.index)) {
        currentSyncData = data;
        renderReadAlongBody(data);
      }
    } catch (_) {
      currentSyncData = null;
      el("abReadAlongCard")?.classList.add("hidden");
    }
  }

  // -------------------------------------------------------------------------
  // 3B. 30-SECOND AI CATCH-UP RECAP ("Nghe tới đâu rồi?")
  // -------------------------------------------------------------------------
  function hideRecapBanner(dismissForJob = false) {
    const recapAudio = el("abRecapAudio");
    if (recapAudio) {
      try {
        recapAudio.pause();
      } catch (_) {}
    }
    el("abRecapBanner")?.classList.add("hidden");
    el("abRecapPromptRow")?.classList.add("hidden");
    el("abRecapBody")?.classList.add("hidden");
    if (dismissForJob && currentJob && currentJob.id) {
      recapPromptDismissedJobs.add(currentJob.id);
    }
  }

  function showRecapReturnPrompt(job, st) {
    const banner = el("abRecapBanner");
    const promptRow = el("abRecapPromptRow");
    const body = el("abRecapBody");
    if (!banner || !promptRow) return;

    const hoursAgo = Math.max(12, Math.round((Date.now() - Number(st.updatedAt || 0)) / 3600000));
    const chNum = Number(st.chapterIdx || currentChapterIdx || 1);
    const posStr = fmtClock(st.currentTime || 0);
    if (el("abRecapMeta")) {
      el("abRecapMeta").textContent = `Lần nghe trước: ${hoursAgo} giờ trước · Ch.${chNum} (${posStr})`;
    }
    if (el("abRecapPromptText")) {
      el("abRecapPromptText").textContent = `Bạn đã dừng ở Chương ${chNum} (${posStr}) cách đây ${hoursAgo} giờ.`;
    }
    body?.classList.add("hidden");
    promptRow.classList.remove("hidden");
    banner.classList.remove("hidden");
  }

  async function requestCatchupRecap() {
    if (!currentJob || recapInFlight) return;
    const audioEl = el("abAudioElement");
    const btn = el("btnAbCatchupRecap");
    const banner = el("abRecapBanner");
    const promptRow = el("abRecapPromptRow");
    const body = el("abRecapBody");
    const textEl = el("abRecapText");
    const metaEl = el("abRecapMeta");
    const audioRow = el("abRecapAudioRow");
    const recapAudio = el("abRecapAudio");
    const warnEl = el("abRecapAudioWarn");

    const st = getBookState(currentJob.id);
    const chapterIndex = Number(currentChapterIdx || st.chapterIdx || 1);
    const positionSec = Number(audioEl?.currentTime || st.currentTime || 0);

    // Pause main audiobook so recap audio won't overlap
    if (audioEl && !audioEl.paused) {
      try {
        audioEl.pause();
      } catch (_) {}
    }

    recapInFlight = true;
    const origBtnText = btn ? btn.textContent : "";
    if (btn) {
      btn.disabled = true;
      btn.textContent = "⏳ Đang tóm tắt...";
    }
    if (banner) banner.classList.remove("hidden");
    promptRow?.classList.add("hidden");
    body?.classList.remove("hidden");
    audioRow?.classList.add("hidden");
    warnEl?.classList.add("hidden");
    if (metaEl) metaEl.textContent = `Chương ${chapterIndex} · ${fmtClock(positionSec)}`;
    if (textEl) textEl.textContent = "⏳ AI đang đọc lại bối cảnh và soạn bản tóm tắt 30 giây cho bạn...";

    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(currentJob.id)}/audiobook/recap`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          chapter_index: chapterIndex,
          position_sec: positionSec,
          speak: true,
        }),
      });
      let data = {};
      try {
        data = await res.json();
      } catch (_) {}
      if (!res.ok || !data.ok) {
        const msg =
          (data && (data.detail || data.error || data.message)) ||
          `Không thể tạo tóm tắt 30s (HTTP ${res.status})`;
        throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
      }

      if (metaEl) {
        const titlePart = data.chapter_title ? `: ${data.chapter_title}` : "";
        metaEl.textContent = `Chương ${data.chapter_index ?? chapterIndex}${titlePart} · ${fmtClock(
          data.position_sec ?? positionSec
        )}`;
      }
      if (textEl) {
        textEl.textContent = data.recap_text || "Chưa có nội dung tóm tắt.";
      }

      if (data.audio_base64 && recapAudio) {
        const mime = data.audio_mime || "audio/mpeg";
        recapAudio.src = `data:${mime};base64,${data.audio_base64}`;
        audioRow?.classList.remove("hidden");
        warnEl?.classList.add("hidden");
        recapAudio.play().catch(() => {});
      } else {
        audioRow?.classList.add("hidden");
        if (data.audio_error && warnEl) {
          warnEl.textContent = `Lưu ý âm thanh tóm tắt: ${data.audio_error}`;
          warnEl.classList.remove("hidden");
        }
      }
      onToast("🧠 Đã sẵn sàng bản tóm tắt 30s!", "success");
    } catch (err) {
      if (textEl) textEl.textContent = `⚠️ ${err.message || "Không thể tạo tóm tắt 30s."}`;
      onToast(err.message || "Lỗi khi tạo tóm tắt 30s", "error");
    } finally {
      recapInFlight = false;
      if (btn) {
        btn.disabled = false;
        btn.textContent = origBtnText || "🧠 Tóm tắt 30s";
      }
    }
  }

  function highlightActiveCue(currentTime) {
    if (!currentSyncData || !currentSyncData.cues || !currentSyncData.cues.length) return;
    const idx = findActiveCueIndex(currentSyncData.cues, currentTime);
    if (idx === lastActiveCueId || idx < 0) return;

    const body = el("abReadAlongBody");
    if (!body) return;
    if (lastActiveCueId >= 0) {
      body.querySelector(`.ab-cue[data-cue-idx="${lastActiveCueId}"]`)?.classList.remove("is-active-cue");
    }
    const activeSpan = body.querySelector(`.ab-cue[data-cue-idx="${idx}"]`);
    if (activeSpan) {
      activeSpan.classList.add("is-active-cue");
      const autoScroll = el("abAutoScrollSyncCheckbox")?.checked !== false;
      if (autoScroll && Date.now() >= userScrolledUntil && readAlongVisible) {
        activeSpan.scrollIntoView({ behavior: "smooth", block: "center" });
      } else if (Date.now() < userScrolledUntil) {
        el("btnAbJumpToActive")?.classList.remove("hidden");
      }
    }
    lastActiveCueId = idx;
  }

  function getActiveExcerptText() {
    if (currentSyncData && currentSyncData.cues && lastActiveCueId >= 0 && currentSyncData.cues[lastActiveCueId]) {
      return currentSyncData.cues[lastActiveCueId].text;
    }
    const chs = (currentJob && currentJob.audiobook && currentJob.audiobook.chapters) || [];
    const ch = chs.find((c) => Number(c.index) === Number(currentChapterIdx));
    return ch ? `Chương ${ch.index}: ${ch.title}` : "";
  }

  // -------------------------------------------------------------------------
  // 4. SLEEP TIMER WITH SMOOTH 30s EXPONENTIAL FADE-OUT
  // -------------------------------------------------------------------------
  function clearSleepTimer() {
    if (sleepInterval) {
      clearInterval(sleepInterval);
      sleepInterval = null;
    }
    sleepMode = "0";
    sleepEndEpochMs = 0;
    const audioEl = el("abAudioElement");
    if (audioEl) audioEl.volume = baseAudioVolume;
    el("abSleepCountdown")?.classList.add("hidden");
    if (el("abSleepTimerSelect")) el("abSleepTimerSelect").value = "0";
  }

  function setSleepTimer(val) {
    if (sleepInterval) {
      clearInterval(sleepInterval);
      sleepInterval = null;
    }
    const audioEl = el("abAudioElement");
    if (audioEl) audioEl.volume = baseAudioVolume;

    sleepMode = String(val || "0");
    const badge = el("abSleepCountdown");
    if (sleepMode === "0") {
      sleepEndEpochMs = 0;
      badge?.classList.add("hidden");
      return;
    }
    if (sleepMode === "chapter") {
      sleepEndEpochMs = 0;
      if (badge) {
        badge.textContent = "Hết chương";
        badge.classList.remove("hidden");
      }
      onToast("🌙 Đã hẹn tự tắt sau khi hết chương hiện tại.", "info");
      return;
    }
    const mins = Number(sleepMode);
    if (!mins || mins <= 0) return;
    sleepEndEpochMs = Date.now() + mins * 60 * 1000;
    badge?.classList.remove("hidden");
    onToast(`🌙 Đã hẹn tự tắt sau ${mins} phút (êm dần 30s cuối).`, "info");

    sleepInterval = setInterval(() => {
      const remMs = sleepEndEpochMs - Date.now();
      const a = el("abAudioElement");
      if (remMs <= 0) {
        if (a) {
          a.pause();
          a.volume = baseAudioVolume;
        }
        ambience.pause();
        clearSleepTimer();
        onToast("🌙 Đã hết giờ hẹn — sách nói đã tạm dừng êm ái.", "info");
        return;
      }
      if (badge) badge.textContent = `🌙 ${fmtClock(remMs / 1000)}`;
      // Smooth exponential fade-out during final 30 seconds
      if (a && remMs <= 30000) {
        const frac = Math.max(0.02, remMs / 30000);
        a.volume = Math.max(0.02, baseAudioVolume * frac * frac);
      }
    }, 500);
  }

  // -------------------------------------------------------------------------
  // 5. TIMESTAMPED BOOKMARKS & MARKDOWN EXPORT
  // -------------------------------------------------------------------------
  function renderBookmarks(jobId) {
    const list = jobId ? getBookmarks(jobId) : [];
    if (el("abBookmarkCount")) el("abBookmarkCount").textContent = String(list.length);
    const card = el("abBookmarksCard");
    const box = el("abBookmarksList");
    if (!card || !box) return;
    card.classList.toggle("hidden", list.length === 0);
    if (!list.length) return;

    box.innerHTML = list
      .map(
        (b, idx) => `
        <div class="ab-bookmark-item">
          <button type="button" class="ab-bm-jump" data-bm-idx="${idx}">
            <span class="ab-chapter-num">Ch.${b.chapterIdx} · ${fmtClock(b.time)}</span>
            <span class="ab-bm-text">${escapeHtml(b.excerpt || b.note || "")}</span>
            ${b.note ? `<em class="ab-bm-note">📝 ${escapeHtml(b.note)}</em>` : ""}
          </button>
          <button type="button" class="btn-icon-ghost ab-bm-del" data-bm-del="${idx}" title="Xóa bookmark">✕</button>
        </div>
      `
      )
      .join("");

    box.querySelectorAll(".ab-bm-jump").forEach((btn) => {
      btn.addEventListener("click", () => {
        const bm = list[Number(btn.getAttribute("data-bm-idx"))];
        if (!bm || !currentJob) return;
        onPlayChapter(currentJob, bm.chapterIdx, true, bm.time);
      });
    });
    box.querySelectorAll(".ab-bm-del").forEach((btn) => {
      btn.addEventListener("click", () => {
        const i = Number(btn.getAttribute("data-bm-del"));
        const next = list.filter((_, k) => k !== i);
        saveBookmarks(jobId, next);
        renderBookmarks(jobId);
      });
    });
  }

  function addCurrentBookmark() {
    const audioEl = el("abAudioElement");
    if (!currentJob || !audioEl) return;
    const excerpt = getActiveExcerptText();
    const note = window.prompt("Ghi chú ngắn cho bookmark này (có thể để trống):", "") ?? null;
    if (note === null) return; // user clicked Cancel
    const list = getBookmarks(currentJob.id);
    list.unshift({
      chapterIdx: currentChapterIdx || 1,
      time: Math.floor(audioEl.currentTime || 0),
      excerpt: excerpt.slice(0, 220),
      note: note.trim(),
      createdAt: Date.now(),
    });
    saveBookmarks(currentJob.id, list.slice(0, 100));
    renderBookmarks(currentJob.id);
    onToast(`🔖 Đã lưu bookmark tại Ch.${currentChapterIdx} (${fmtClock(audioEl.currentTime)})`, "success");
  }

  // -------------------------------------------------------------------------
  // 6. INIT & PUBLIC API
  // -------------------------------------------------------------------------
  function skipBy(deltaSec) {
    const audioEl = el("abAudioElement");
    if (!audioEl) return;
    const dur = Number.isFinite(audioEl.duration) ? audioEl.duration : Infinity;
    audioEl.currentTime = Math.max(0, Math.min(dur, (audioEl.currentTime || 0) + deltaSec));
    updateRemainingTimeUI();
    updateMiniPlayer();
  }

  function init(opts = {}) {
    if (opts.onToast) onToast = opts.onToast;
    if (opts.onOpenAudiobookTab) onOpenAudiobookTab = opts.onOpenAudiobookTab;
    if (opts.onPlayChapter) onPlayChapter = opts.onPlayChapter;
    if (opts.getCurrentVoices) getCurrentVoices = opts.getCurrentVoices;
    if (opts.onJobAudiobookUpdated) onJobAudiobookUpdated = opts.onJobAudiobookUpdated;

    const audioEl = el("abAudioElement");
    setPitchPreserved(audioEl);

    el("btnAbCatchupRecap")?.addEventListener("click", () => requestCatchupRecap());
    el("btnAbRecapFromPrompt")?.addEventListener("click", () => requestCatchupRecap());
    el("btnAbCloseRecap")?.addEventListener("click", () => hideRecapBanner(true));

    el("btnAbSkipBack")?.addEventListener("click", () => skipBy(-15));
    el("btnAbSkipFwd")?.addEventListener("click", () => skipBy(30));
    el("btnAbMiniBack")?.addEventListener("click", () => skipBy(-15));
    el("btnAbMiniFwd")?.addEventListener("click", () => skipBy(30));
    el("btnAbMiniPlayPause")?.addEventListener("click", () => {
      if (!audioEl) return;
      if (audioEl.paused) audioEl.play().catch(() => {});
      else audioEl.pause();
    });
    el("btnAbMiniOpenStudio")?.addEventListener("click", () => onOpenAudiobookTab());
    el("btnAbMiniClose")?.addEventListener("click", () => {
      if (audioEl) {
        audioEl.pause();
        audioEl.currentTime = 0;
      }
      ambience.pause();
      el("abMiniPlayer")?.classList.add("hidden");
    });

    el("abSleepTimerSelect")?.addEventListener("change", (e) => setSleepTimer(e.target.value));
    el("abAmbienceSelect")?.addEventListener("change", (e) => {
      const mode = e.target.value;
      const vol = Number(el("abAmbienceVolRange")?.value || 0.1);
      ambience.start(mode, vol);
      if (mode !== "off" && audioEl && audioEl.paused) {
        ambience.pause();
      }
    });
    el("abAmbienceVolRange")?.addEventListener("input", (e) => ambience.setVolume(Number(e.target.value)));

    el("btnAbAddBookmark")?.addEventListener("click", addCurrentBookmark);
    el("btnAbExportBookmarks")?.addEventListener("click", async () => {
      if (!currentJob) return;
      const list = getBookmarks(currentJob.id);
      if (!list.length) return;
      const md =
        `# Ghi chú Sách nói — ${currentJob.title}\n\n` +
        list
          .map(
            (b) =>
              `- **[Chương ${b.chapterIdx} · ${fmtClock(b.time)}]** ${b.excerpt}${b.note ? `\n  - *Ghi chú:* ${b.note}` : ""}`
          )
          .join("\n");
      try {
        await navigator.clipboard.writeText(md);
        onToast("📋 Đã copy toàn bộ bookmark dạng Markdown!", "success");
      } catch (_) {
        onToast("Không thể copy tự động vào clipboard.", "warning");
      }
    });

    el("btnAbToggleReadAlong")?.addEventListener("click", (e) => {
      readAlongVisible = !readAlongVisible;
      e.currentTarget.classList.toggle("active-tool", readAlongVisible);
      const card = el("abReadAlongCard");
      if (card && currentSyncData && currentSyncData.cues && currentSyncData.cues.length) {
        card.classList.toggle("hidden", !readAlongVisible);
      }
    });

    // Respect manual scroll in Read-Along pane (never fight the user!)
    const raBody = el("abReadAlongBody");
    const markUserScroll = () => {
      userScrolledUntil = Date.now() + 6500;
      if (lastActiveCueId >= 0) el("btnAbJumpToActive")?.classList.remove("hidden");
    };
    raBody?.addEventListener("wheel", markUserScroll, { passive: true });
    raBody?.addEventListener("touchstart", markUserScroll, { passive: true });
    el("btnAbJumpToActive")?.addEventListener("click", () => {
      userScrolledUntil = 0;
      el("btnAbJumpToActive")?.classList.add("hidden");
      if (lastActiveCueId >= 0) {
        raBody?.querySelector(`.ab-cue[data-cue-idx="${lastActiveCueId}"]`)?.scrollIntoView({
          behavior: "smooth",
          block: "center",
        });
      }
    });

    // Audio playback events: sync, auto-resume persistence, smart rewind, ambience, Media Session
    if (audioEl) {
      let lastPersistTs = 0;
      audioEl.addEventListener("timeupdate", () => {
        highlightActiveCue(audioEl.currentTime || 0);
        updateRemainingTimeUI();
        updateMiniPlayer();
        if (currentJob && Date.now() - lastPersistTs > 2500) {
          lastPersistTs = Date.now();
          const st = getBookState(currentJob.id);
          const completed = new Set(st.completedChapters || []);
          if (audioEl.duration > 10 && audioEl.currentTime / audioEl.duration >= 0.94) {
            completed.add(Number(currentChapterIdx));
          }
          saveBookState(currentJob.id, {
            chapterIdx: currentChapterIdx,
            currentTime: Math.floor(audioEl.currentTime || 0),
            rate: audioEl.playbackRate || 1,
            completedChapters: Array.from(completed),
          });
        }
      });

      audioEl.addEventListener("play", () => {
        setPitchPreserved(audioEl);
        // Smart Rewind on Resume (Audiobookshelf pattern): rewind 3-5s if paused > 60s
        if (lastPausedAt > 0 && audioEl.currentTime > 5) {
          const pausedSec = (Date.now() - lastPausedAt) / 1000;
          if (pausedSec >= 60) {
            const rewind = pausedSec >= 600 ? 5 : 3;
            audioEl.currentTime = Math.max(0, audioEl.currentTime - rewind);
          }
          lastPausedAt = 0;
        }
        ambience.resume();
        updateMiniPlayer();
        const chs = (currentJob && currentJob.audiobook && currentJob.audiobook.chapters) || [];
        const ch = chs.find((c) => Number(c.index) === Number(currentChapterIdx));
        updateMediaSession(currentJob, ch, audioEl);
      });

      audioEl.addEventListener("pause", () => {
        lastPausedAt = Date.now();
        ambience.pause();
        updateMiniPlayer();
        if (currentJob) {
          saveBookState(currentJob.id, {
            chapterIdx: currentChapterIdx,
            currentTime: Math.floor(audioEl.currentTime || 0),
            rate: audioEl.playbackRate || 1,
          });
        }
      });

      audioEl.addEventListener("ratechange", () => {
        setPitchPreserved(audioEl);
        updateRemainingTimeUI();
        if (currentJob) {
          saveBookState(currentJob.id, { rate: audioEl.playbackRate || 1 });
          const chs = (currentJob.audiobook && currentJob.audiobook.chapters) || [];
          const ch = chs.find((c) => Number(c.index) === Number(currentChapterIdx));
          updateMediaSession(currentJob, ch, audioEl);
        }
      });

      audioEl.addEventListener("loadedmetadata", () => {
        updateRemainingTimeUI();
        updateMiniPlayer();
      });
    }

    // Media Session API hardware/lock-screen controls
    if ("mediaSession" in navigator) {
      const bindMS = (action, fn) => {
        try { navigator.mediaSession.setActionHandler(action, fn); } catch (_) {}
      };
      bindMS("play", () => audioEl?.play().catch(() => {}));
      bindMS("pause", () => audioEl?.pause());
      bindMS("seekbackward", () => skipBy(-15));
      bindMS("seekforward", () => skipBy(30));
      bindMS("previoustrack", () => el("btnAbPrevChapter")?.click());
      bindMS("nexttrack", () => el("btnAbNextChapter")?.click());
    }

    // Conflict-free keyboard shortcuts (only when Audiobook audio is loaded & focus not in inputs)
    document.addEventListener("keydown", (e) => {
      const tag = (e.target && e.target.tagName) || "";
      if (["INPUT", "TEXTAREA", "SELECT", "BUTTON"].includes(tag) || e.target?.isContentEditable) {
        return;
      }
      if (!currentJob || !audioEl || !audioEl.src) return;
      const abVisible = !el("subtabAudiobookPane")?.classList.contains("hidden");
      const miniVisible = !el("abMiniPlayer")?.classList.contains("hidden");
      if (!abVisible && !miniVisible) return;

      if (e.code === "Space" || e.key === "k" || e.key === "K") {
        e.preventDefault();
        if (audioEl.paused) audioEl.play().catch(() => {});
        else audioEl.pause();
      } else if (e.key === "ArrowLeft" && e.shiftKey) {
        e.preventDefault();
        el("btnAbPrevChapter")?.click();
      } else if (e.key === "ArrowRight" && e.shiftKey) {
        e.preventDefault();
        el("btnAbNextChapter")?.click();
      } else if (e.key === "ArrowLeft" || e.key === "j" || e.key === "J") {
        e.preventDefault();
        skipBy(-15);
      } else if (e.key === "ArrowRight" || e.key === "l" || e.key === "L") {
        e.preventDefault();
        skipBy(30);
      } else if (e.key === "b" || e.key === "B") {
        e.preventDefault();
        addCurrentBookmark();
      } else if (e.key === "[" || e.key === "]") {
        e.preventDefault();
        const next = Math.max(0.75, Math.min(2.5, Math.round(((audioEl.playbackRate || 1) + (e.key === "]" ? 0.1 : -0.1)) * 100) / 100));
        audioEl.playbackRate = next;
        if (el("abPlaybackSpeedSelect")) el("abPlaybackSpeedSelect").value = String(next);
        onToast(`Tốc độ phát: ${next}x`, "info");
      }
    });
  }

  window.BTHAudiobookPlayer = {
    init,
    onJobSwitched() {
      closeSegmentEditor();
      hideRecapBanner(false);
    },
    onChapterLoaded(job, ch, seekToSec = null) {
      const prevJobId = currentJob && currentJob.id;
      currentJob = job;
      currentChapterIdx = Number(ch.index);
      const audioEl = el("abAudioElement");
      const st = getBookState(job.id);
      if (prevJobId && prevJobId !== job.id) {
        closeSegmentEditor();
        hideRecapBanner(false);
      }
      // Offer non-intrusive 30s catch-up recap if returning after > 12 hours and position_sec > 30
      if (!recapCheckedJobs.has(job.id) && !recapPromptDismissedJobs.has(job.id)) {
        recapCheckedJobs.add(job.id);
        if (
          Number(st.updatedAt || 0) > 0 &&
          Date.now() - Number(st.updatedAt) > TWELVE_HOURS_MS &&
          Number(st.currentTime || 0) > 30
        ) {
          showRecapReturnPrompt(job, st);
        }
      }
      if (audioEl) {
        setPitchPreserved(audioEl);
        const savedRate = Number(st.rate || 1);
        if (el("abPlaybackSpeedSelect") && savedRate) {
          el("abPlaybackSpeedSelect").value = String(savedRate);
        }
        audioEl.playbackRate = Number(el("abPlaybackSpeedSelect")?.value || savedRate || 1);
        const resumeSec =
          seekToSec !== null && seekToSec !== undefined
            ? Number(seekToSec)
            : Number(st.chapterIdx) === Number(ch.index) && Number(st.currentTime) > 3
            ? Math.max(0, Number(st.currentTime) - 3)
            : 0;
        if (resumeSec > 0) {
          const applySeek = () => {
            if (Number.isFinite(audioEl.duration) && resumeSec < audioEl.duration - 2) {
              audioEl.currentTime = resumeSec;
            }
          };
          if (audioEl.readyState >= 1) applySeek();
          else audioEl.addEventListener("loadedmetadata", applySeek, { once: true });
        }
      }
      loadReadAlongForChapter(job, ch);
      renderBookmarks(job.id);
      updateRemainingTimeUI();
      updateMiniPlayer();
      updateMediaSession(job, ch, audioEl);
    },
    onTabChanged() {
      updateMiniPlayer();
    },
    shouldStopAfterChapter() {
      if (sleepMode === "chapter") {
        clearSleepTimer();
        ambience.pause();
        onToast("🌙 Đã hết chương — tự dừng theo hẹn giờ tắt.", "info");
        return true;
      }
      return false;
    },
    getCompletedSet(jobId) {
      const st = getBookState(jobId);
      return new Set(st.completedChapters || []);
    },
    getSavedChapter(jobId) {
      return Number(getBookState(jobId).chapterIdx || 0);
    },
  };
})();
