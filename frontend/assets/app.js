/**
 * AI Book Translator Hub PRO v2.5 — Frontend Controller (app.js)
 * Connects 1-Click Auto Search & Translate, Multi-Source Book Picker,
 * File Drag-and-Drop, Live Translation Studio, Auto-Glossary & Settings Drawer.
 */

(function () {
  "use strict";

  const PROVIDER_DEFAULTS = {
    gtx: {
      model: "gtx-free",
      baseUrl: "",
      label: "Google GTX (Siêu tốc)",
      help: "💡 <strong>Google Translate GTX:</strong> Không cần nhập API Key, không lo giới hạn, tốc độ cực nhanh cho sách dài. Nếu muốn văn phong mượt như dịch giả chuyên nghiệp, hãy chọn <strong>Gemini 2.5 Flash</strong> hoặc <strong>DeepSeek</strong>.",
    },
    gemini: {
      model: "gemini-2.5-pro",
      baseUrl: "https://generativelanguage.googleapis.com/v1beta",
      label: "Gemini Ultra / 2.5 Pro",
      help: "💡 <strong>Google Gemini Ultra / AI Studio:</strong> Hỗ trợ <code>gemini-2.5-pro</code>, <code>gemini-ultra</code>, <code>gemini-2.5-flash</code>... Tự động bật <code>BLOCK_NONE</code> chống ngắt quãng. Có thể dán nhiều key AI Studio hoặc key Gemini Gateway vào Kho 2.",
    },
    hybrid: {
      model: "cc/claude-opus-5-5",
      baseUrl: "https://api.openai.com/v1",
      label: "Hybrid (Claude + Gemini)",
      help: "🔥 <strong>Chế độ Hybrid Song Song:</strong> Tự động chia tải (Load-Balance) đồng thời qua cả <strong>Kho 1 (Claude Gateway)</strong> và <strong>Kho 2 (Gemini Ultra)</strong> — Tăng gấp đôi tốc độ dịch và tự động đổi sang Engine còn lại nếu 1 bên chạm giới hạn Rate Limit!",
    },
    deepseek: {
      model: "deepseek-chat",
      baseUrl: "https://api.deepseek.com/v1",
      label: "DeepSeek V3",
      help: "💡 <strong>DeepSeek API:</strong> Văn phong dịch sách chuyên ngành và tiểu thuyết cực kỳ mượt mà, chi phí rẻ.",
    },
    openai: {
      model: "cc/claude-opus-5-5",
      baseUrl: "https://api.openai.com/v1",
      label: "Claude Gateway",
      help: "💡 <strong>Custom AI Gateway:</strong> Nhập Base URL của gateway tương thích OpenAI và API key của bạn. Các model gợi ý: <code>cc/claude-opus-5-5</code>, <code>cc/claude-fable-5-1</code>, <code>cc/claude-sonnet-5-5</code>, <code>cc/claude-haiku-4-5-20251001</code>.",
    },
    claude: {
      model: "cc/claude-opus-5-5",
      baseUrl: "https://api.openai.com/v1",
      label: "Claude Opus 5.5",
      help: "💡 <strong>Anthropic Claude (qua Gateway):</strong> Văn phong dịch văn học, kinh tế và tâm lý học tự nhiên, mượt mà nhất.",
    },
    openrouter: {
      model: "google/gemini-2.5-pro",
      baseUrl: "https://openrouter.ai/api/v1",
      label: "OpenRouter AI",
      help: "💡 <strong>OpenRouter:</strong> Dùng 1 API Key duy nhất để gọi mọi model (Gemini, Claude, DeepSeek, Qwen...).",
    },
    ollama: {
      model: "qwen2.5:14b",
      baseUrl: "http://localhost:11434/v1",
      label: "Ollama Local",
      help: "💡 <strong>Ollama Local:</strong> Chạy trực tiếp bằng GPU trên máy bàn mạnh của bạn, miễn phí 100% và bảo mật tuyệt đối.",
    },
  };

  const LANG_NAMES = {
    vi: "Tiếng Việt (vi)",
    en: "English (en)",
    zh: "中文 Giản thể (zh)",
    ja: "日本語 (ja)",
    ko: "한국어 (ko)",
    fr: "Français (fr)",
    de: "Deutsch (de)",
    es: "Español (es)",
  };

  const STATUS_LABELS = {
    queued: { text: "Đang xếp hàng...", cls: "status-running" },
    searching: { text: "Đang tìm sách...", cls: "status-running" },
    downloading: { text: "Đang tải sách...", cls: "status-running" },
    extracting_glossary: { text: "Đang quét Glossary...", cls: "status-running" },
    awaiting_glossary_approval: { text: "⏸️ Chờ duyệt Từ điển...", cls: "status-running" },
    translating: { text: "Đang dịch đa luồng...", cls: "status-running" },
    editing: { text: "Đang biên tập...", cls: "status-running" },
    packaging: { text: "Đang đóng gói file...", cls: "status-running" },
    completed: { text: "Hoàn tất 100%", cls: "status-completed" },
    failed: { text: "Thất bại", cls: "status-failed" },
    cancelled: { text: "Đã dừng", cls: "status-cancelled" },
    interrupted: { text: "⏸️ Bị gián đoạn — có thể tiếp tục", cls: "status-cancelled" },
  };

  // Translation mode presets -> backend LLMConfig fields
  const TRANSLATE_MODES = {
    fast: {
      enable_editor_agent: false,
      editor_selective: true,
      batch_chars: 8000,
      batch_items: 40,
      hint: "Nhanh nhất: 1 lượt dịch, batch lớn, chỉ tự sửa khi lệch từ điển.",
    },
    balanced: {
      enable_editor_agent: true,
      editor_selective: true,
      batch_chars: 6500,
      batch_items: 32,
      hint: "Chuẩn 5-Agent: BOOK BRIEF + Agent 3 dịch + Agent 4 tự động chuốt văn xuôi, lời thoại & thuật ngữ.",
    },
    quality: {
      enable_editor_agent: true,
      editor_selective: false,
      batch_chars: 4500,
      batch_items: 20,
      hint: "Biên tập toàn phần: Agent 4 đọc lại và chuốt 100% mọi câu & nhãn trong sách.",
    },
  };
  const MODE_STORAGE_KEY = "bth_translate_mode";

  function getTranslateMode() {
    const v = el("translateModeSelect")?.value;
    return TRANSLATE_MODES[v] ? v : "balanced";
  }

  function applyTranslateMode(mode, persist) {
    if (!TRANSLATE_MODES[mode]) mode = "balanced";
    const sel = el("translateModeSelect");
    if (sel) sel.value = mode;
    const cfg = TRANSLATE_MODES[mode];
    const cb = el("enableEditorAgentCheckbox");
    if (cb) {
      cb.checked = cfg.enable_editor_agent;
      document
        .querySelector('.agent-node-card[data-agent-node="4"]')
        ?.classList.toggle("agent-disabled", !cfg.enable_editor_agent);
    }
    if (el("translateModeHint")) el("translateModeHint").textContent = cfg.hint;
    updateCompactPipelineBar();
    if (persist) {
      try {
        localStorage.setItem(MODE_STORAGE_KEY, mode);
      } catch (e) {
        /* ignore */
      }
    }
  }

  function formatDuration(sec) {
    sec = Math.max(0, Math.floor(Number(sec) || 0));
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    if (h > 0) return `${h}g ${m}p ${s}s`;
    if (m > 0) return `${m}p ${s}s`;
    return `${s}s`;
  }

  // State (Loaded from /api/settings on startup)
  let appSettings = {
    provider: "openai",
    model: "cc/claude-opus-5-5",
    base_url: "https://api.openai.com/v1",
    api_keys: [],
    gemini_api_keys: [],
    gemini_model: "gemini-2.5-pro",
    gemini_base_url: "",
    concurrency: 4,
    custom_prompt: "",
    auto_audiobook: false,
    tts_provider: "edge",
    tts_voice: "vi-VN-HoaiMyNeural",
    tts_model: "",
    tts_api_key: "",
    tts_base_url: "",
    tts_rate: 1.0,
    tts_clean_script: true,
    tts_strip_citations: false,
  };
  let ttsCatalog = { providers: {}, voices: {}, provider_ready: {}, casting_roles: [], ffmpeg_available: false };
  const AB_CAST_ROLES = [
    { id: "CHAPTER_TITLE", label: "Tiêu đề chương" },
    { id: "SUBHEADING", label: "Đề mục phụ" },
    { id: "QUOTE", label: "Trích dẫn" },
    { id: "DIALOGUE", label: "Hội thoại" },
    { id: "KEY_TAKEAWAY", label: "Điểm nhấn / Kết luận" },
  ];
  let abVoiceCasting = {};
  let abPronDict = [];
  let abPrefsLoadedForJobId = null;
  let discoveredGatewayModels = new Set();
  let settingsLocked = false;
  let abPlayingJobId = null;
  let abPlayingChapterIdx = 0;
  let abRenderedSig = "";
  let abPreviewBlobUrl = null;
  let searchResultsCache = [];
  let selectedUploadFile = null;
  let jobsList = [];
  let activeJobId = null;
  let pollTimer = null;
  let renderedPreviewCount = 0;

  // DOM Elements
  const el = (id) => document.getElementById(id);

  function showToast(message, type = "info") {
    const container = el("toastContainer");
    if (!container) return;
    const item = document.createElement("div");
    item.className = `toast-item toast-${type}`;
    const icon =
      type === "success"
        ? "✅"
        : type === "error"
        ? "❌"
        : type === "warning"
        ? "⚠️"
        : "✨";
    item.innerHTML = `<span class="toast-icon">${icon}</span><div class="toast-content">${escapeHtml(
      message
    )}</div>`;
    container.appendChild(item);
    setTimeout(() => {
      item.style.opacity = "0";
      item.style.transform = "translateY(8px)";
      setTimeout(() => item.remove(), 260);
    }, Math.min(20000, Math.max(4200, String(message || "").length * 70)));
  }

  // Đọc JSON an toàn: lỗi proxy/HTML không làm mất thông báo lỗi thật.
  async function readJsonSafe(res) {
    try {
      return await res.json();
    } catch (_) {
      return { ok: false, detail: `Máy chủ trả về lỗi HTTP ${res.status}.` };
    }
  }

  // FastAPI: detail có thể là chuỗi hoặc mảng lỗi validation.
  function detailText(data) {
    const d = data && data.detail;
    if (!d) return "";
    if (typeof d === "string") return d;
    if (Array.isArray(d)) return d.map((x) => (x && x.msg) || String(x)).join("; ");
    return String(d.message || JSON.stringify(d));
  }

  // ---- LLM health banner ----
  function renderLlmBanner(llm) {
    const box = el("llmBanner");
    if (!box) return;
    if (!llm || typeof llm !== "object") {
      box.classList.add("hidden");
      return;
    }
    const provider = String(llm.provider || "");
    let kind = "";
    let html = "";
    if (llm.ready === false) {
      kind = "danger";
      html =
        `<div class="llm-banner-title">⛔ Chưa cấu hình AI — bản dịch sẽ bị lỗi hoặc kém chất lượng</div>` +
        (llm.message ? `<div class="llm-banner-msg">${escapeHtml(llm.message)}</div>` : "") +
        `<div class="llm-banner-help">Cách khắc phục: chạy máy cá nhân thì mở <strong>Cài đặt</strong> và nhập API key; ` +
        `chạy trên server thì đặt biến môi trường <code>BTH_API_KEY</code>, <code>BTH_BASE_URL</code>, <code>BTH_MODEL</code> trong bảng điều khiển hosting rồi khởi động lại.</div>`;
    } else if (llm.ready === true && provider === "google_free") {
      kind = "warning";
      html = `<div class="llm-banner-title">⚠ Đang dùng Google Translate miễn phí (chất lượng thấp)</div>`;
    }
    const sig = kind + "|" + html;
    if (!kind) {
      box.classList.add("hidden");
      return;
    }
    let dismissed = "";
    try {
      dismissed = sessionStorage.getItem("bth_llm_banner_dismissed") || "";
    } catch (_) {}
    if (dismissed === sig && kind === "warning") {
      box.classList.add("hidden");
      return;
    }
    box.className = `llm-banner llm-banner-${kind}`;
    box.innerHTML =
      `<div class="llm-banner-body">${html}</div>` +
      (kind === "warning"
        ? `<button type="button" class="llm-banner-close" title="Ẩn thông báo này">✕</button>`
        : "");
    box.querySelector(".llm-banner-close")?.addEventListener("click", () => {
      try {
        sessionStorage.setItem("bth_llm_banner_dismissed", sig);
      } catch (_) {}
      box.classList.add("hidden");
    });
  }

  async function checkLlmHealth() {
    try {
      const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
      const t = ctrl ? setTimeout(() => ctrl.abort(), 8000) : null;
      const res = await fetch("/api/health", ctrl ? { signal: ctrl.signal } : undefined);
      if (t) clearTimeout(t);
      if (!res.ok) throw new Error("health " + res.status);
      const data = await res.json();
      renderLlmBanner(data && data.llm);
    } catch (_) {
      renderLlmBanner(null);
    }
  }

  // Chip + cảnh báo chất lượng của một job (an toàn với dữ liệu cũ).
  function jobEngineChip(job) {
    const prov = String(job.effective_provider || "");
    if (!prov) return "";
    if (prov === "google_free") {
      return `<span class="engine-chip engine-chip-warn" title="Đang dùng Google Translate miễn phí">⚠ Google Translate (kém)</span>`;
    }
    const model = job.effective_model || prov;
    return `<span class="engine-chip" title="Model đang dịch thực tế">AI: ${escapeHtml(model)}</span>`;
  }

  function jobUntranslated(job) {
    const q = job.quality || {};
    const n = Number(q.still_untranslated) || 0;
    return { n, pct: Number(q.percent_untranslated) || 0 };
  }

  function jobHasWarning(job) {
    return jobUntranslated(job).n > 0 || (Array.isArray(job.warnings) && job.warnings.length > 0) || job.effective_provider === "google_free";
  }

  function normSeg(s) {
    return String(s || "").replace(/\s+/g, " ").trim().toLowerCase();
  }

  function escapeHtml(str) {
    if (str === null || str === undefined) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatBytes(bytes) {
    if (!bytes || isNaN(bytes)) return "";
    const mb = bytes / (1024 * 1024);
    if (mb >= 1) return `${mb.toFixed(2)} MB`;
    return `${(bytes / 1024).toFixed(0)} KB`;
  }

  function formatEta(seconds) {
    if (seconds === null || seconds === undefined || isNaN(seconds)) {
      return "Đang tính...";
    }
    if (seconds <= 0) return "Hoàn tất";
    if (seconds < 60) return `~${Math.max(1, Math.round(seconds))} giây`;
    const mins = Math.floor(seconds / 60);
    const secs = Math.round(seconds % 60);
    return `~${mins}p ${secs}s`;
  }

  function getFormatBadgeClass(fmt) {
    const f = String(fmt || "epub").toLowerCase();
    if (f === "epub") return "fmt-epub";
    if (f === "docx") return "fmt-docx";
    if (f === "pdf") return "fmt-pdf";
    return "fmt-txt";
  }

  function getCurrentQuickConfig() {
    const langCode = el("targetLangSelect")?.value || "vi";
    const bilingualMode = el("bilingualModeSelect")?.value || "mono";
    const autoGlossary = !!el("autoGlossaryCheckbox")?.checked;
    const modeCfg = TRANSLATE_MODES[getTranslateMode()];
    // Checkbox is kept in sync with the mode but may be overridden manually.
    const enableEditor = el("enableEditorAgentCheckbox")
      ? !!el("enableEditorAgentCheckbox").checked
      : modeCfg.enable_editor_agent;
    const agentGlossaryModel = el("agentGlossaryModelSelect")?.value || null;
    const agentEditorModel =
      el("agentEditorModelSelect")?.value || appSettings.model || "cc/claude-sonnet-5-5";
    const genrePreset = el("genrePresetSelect")?.value || "auto";
    const chapterLimit = Number(el("chapterLimitSelect")?.value || 0);
    const pageRange = (el("pageRangeInput")?.value || "").trim();
    const inlinePrompt = (el("quickCustomPromptInput")?.value || "").trim();
    const pauseForGlossary = !!el("pauseForGlossaryCheckbox")?.checked;
    const autoAudiobook = !!el("autoAudiobookCheckbox")?.checked;
    return {
      provider: appSettings.provider === "gtx" ? "google_free" : appSettings.provider,
      model: appSettings.model,
      base_url: appSettings.base_url || null,
      api_keys: appSettings.api_keys,
      gemini_api_keys: appSettings.gemini_api_keys || [],
      gemini_model: appSettings.gemini_model || "gemini-2.5-pro",
      gemini_base_url: appSettings.gemini_base_url || null,
      concurrency: Number(appSettings.concurrency) || 12,
      genre_preset: genrePreset,
      custom_prompt: inlinePrompt || appSettings.custom_prompt || "",
      chapter_limit: chapterLimit,
      page_range: pageRange,
      pause_for_glossary: pauseForGlossary,
      auto_audiobook: autoAudiobook,
      tts_provider: appSettings.tts_provider || "edge",
      tts_voice: appSettings.tts_voice || "vi-VN-HoaiMyNeural",
      tts_model: appSettings.tts_model || "",
      tts_api_key: appSettings.tts_api_key || "",
      tts_base_url: appSettings.tts_base_url || "",
      tts_rate: Number(appSettings.tts_rate) || 1.0,
      tts_clean_script: appSettings.tts_clean_script !== false,
      tts_strip_citations: !!appSettings.tts_strip_citations,
      target_lang_code: langCode,
      target_lang: LANG_NAMES[langCode] || "Tiếng Việt",
      bilingual: bilingualMode === "bilingual",
      auto_glossary: autoGlossary,
      enable_editor_agent: enableEditor,
      editor_selective: modeCfg.editor_selective !== false,
      batch_chars: modeCfg.batch_chars,
      batch_items: modeCfg.batch_items,
      agent_glossary_model: agentGlossaryModel,
      agent_translator_model: appSettings.model,
      agent_editor_model: agentEditorModel,
    };
  }

  // =========================================================================
  // 1. SETTINGS DRAWER, QUICK COMMAND BAR & HEADER STATUS
  // =========================================================================
  function updateHeaderPills() {
    const pKey = appSettings.provider === "google_free" ? "gtx" : appSettings.provider;
    const def = PROVIDER_DEFAULTS[pKey] || PROVIDER_DEFAULTS.openai;
    let modelText = "";
    if (pKey === "gtx") {
      modelText = "Google GTX Free";
    } else if (pKey === "hybrid") {
      modelText = "Hybrid (Claude + Gemini)";
    } else if (pKey === "gemini") {
      const gm = (appSettings.model || "").startsWith("gemini")
        ? appSettings.model
        : appSettings.gemini_model || "gemini-2.5-pro";
      modelText = gm;
    } else {
      modelText = (appSettings.model || def.model).replace(/^cc\//, "");
    }

    if (el("headerModelText")) el("headerModelText").textContent = modelText;
    if (el("headerConcurrencyText")) {
      el("headerConcurrencyText").textContent = `${appSettings.concurrency || 12} luồng`;
    }

    const gwCount = (appSettings.api_keys || []).length;
    const gmCount = (appSettings.gemini_api_keys || []).length;
    const totalKeys = gwCount + gmCount;
    if (el("headerKeysCountText")) {
      el("headerKeysCountText").textContent = `${totalKeys} Key`;
    }
    if (el("gatewayKeyCountBadge")) {
      el("gatewayKeyCountBadge").textContent = `${gwCount} Key`;
    }
    if (el("geminiKeyCountBadge")) {
      el("geminiKeyCountBadge").textContent = `${gmCount} Key`;
    }

    // Highlight active Engine Mode Pill on Quick Command Bar
    document.querySelectorAll("#quickEngineModePills .engine-pill").forEach((btn) => {
      const btnProv = btn.getAttribute("data-provider");
      if (btnProv === pKey || (pKey === "claude" && btnProv === "openai")) {
        btn.classList.add("active");
      } else {
        btn.classList.remove("active");
      }
    });

    // Sync Quick Model Select dropdown on the main workspace
    const qSelect = el("quickModelSelect");
    if (qSelect) {
      let desiredVal = appSettings.model || "cc/claude-sonnet-5-5";
      if (pKey === "gtx") {
        desiredVal = "gtx-free";
      } else if (pKey === "hybrid") {
        desiredVal = "hybrid:claude+gemini";
      } else if (pKey === "gemini" && !desiredVal.startsWith("gemini")) {
        desiredVal = appSettings.gemini_model || "gemini-2.5-pro";
      }
      ensureSelectHasOption(qSelect, desiredVal);
      qSelect.value = desiredVal;
    }

    // Highlight active vault card inside modal
    el("vaultCardGateway")?.classList.toggle(
      "active-vault",
      pKey === "openai" || pKey === "claude" || pKey === "hybrid"
    );
    el("vaultCardGemini")?.classList.toggle(
      "active-vault",
      pKey === "gemini" || pKey === "hybrid"
    );

    updateCompactPipelineBar(modelText);
  }

  function updateCompactPipelineBar(modelTextOverride = null) {
    const badgeModel = el("compactModelBadge");
    if (badgeModel) {
      const txt = modelTextOverride || el("headerModelText")?.textContent || appSettings.model || "Claude Opus 5.5";
      badgeModel.textContent = String(txt).replace(/^cc\//, "");
    }
    const glOn = el("autoGlossaryCheckbox") ? !!el("autoGlossaryCheckbox").checked : true;
    const badgeGl = el("compactGlossaryBadge");
    if (badgeGl) {
      badgeGl.textContent = glOn ? "Từ điển A2: Bật" : "Từ điển A2: Tắt";
      badgeGl.classList.toggle("is-on", glOn);
    }
    const edOn = el("enableEditorAgentCheckbox") ? !!el("enableEditorAgentCheckbox").checked : true;
    const badgeEd = el("compactEditorBadge");
    if (badgeEd) {
      badgeEd.textContent = edOn ? "Biên tập A4: Bật" : "Biên tập A4: Tắt";
      badgeEd.classList.toggle("is-on", edOn);
    }
  }

  async function copyTextToClipboard(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return;
    }
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
  }

  function activateSubtab(which) {
    const subPreviewBtn = el("subtabPreviewBtn");
    const subAgentLogsBtn = el("subtabAgentLogsBtn");
    const subGlossaryBtn = el("subtabGlossaryBtn");
    const subBriefBtn = el("subtabBriefBtn");
    const subAudiobookBtn = el("subtabAudiobookBtn");
    const subPreviewPane = el("subtabPreviewPane");
    const subAgentLogsPane = el("subtabAgentLogsPane");
    const subGlossaryPane = el("subtabGlossaryPane");
    const subBriefPane = el("subtabBriefPane");
    const subAudiobookPane = el("subtabAudiobookPane");

    subPreviewBtn?.classList.toggle("active", which === "preview");
    subAgentLogsBtn?.classList.toggle("active", which === "agentlogs");
    subGlossaryBtn?.classList.toggle("active", which === "glossary");
    subBriefBtn?.classList.toggle("active", which === "brief");
    subAudiobookBtn?.classList.toggle("active", which === "audiobook");

    subPreviewPane?.classList.toggle("hidden", which !== "preview");
    subAgentLogsPane?.classList.toggle("hidden", which !== "agentlogs");
    subGlossaryPane?.classList.toggle("hidden", which !== "glossary");
    subBriefPane?.classList.toggle("hidden", which !== "brief");
    subAudiobookPane?.classList.toggle("hidden", which !== "audiobook");
    if (window.BTHAudiobookPlayer) window.BTHAudiobookPlayer.onTabChanged();
  }

  function ensureSelectHasOption(selectEl, val, groupLabel = null) {
    if (!selectEl || !val) return;
    const exists = Array.from(selectEl.options).some((opt) => opt.value === val);
    if (!exists) {
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = `${val} (Custom / API)`;
      if (groupLabel) {
        const grp = selectEl.querySelector(`optgroup[id="${groupLabel}"]`);
        if (grp) {
          grp.appendChild(opt);
          return;
        }
      }
      selectEl.appendChild(opt);
    }
  }

  async function loadSettings() {
    try {
      const res = await fetch("/api/settings");
      if (res.ok) {
        const data = await res.json();
        if (data.settings) {
          const s = data.settings;
          appSettings.provider =
            s.ui_provider || (s.provider === "google_free" ? "gtx" : s.provider) || "openai";
          appSettings.model = s.model || "cc/claude-sonnet-5-5";
          appSettings.base_url = s.base_url || "https://api.openai.com/v1";
          appSettings.api_keys = Array.isArray(s.api_keys) ? s.api_keys : [];
          appSettings.gemini_api_keys = Array.isArray(s.gemini_api_keys)
            ? s.gemini_api_keys
            : [];
          appSettings.gemini_model = s.gemini_model || "gemini-2.5-pro";
          appSettings.gemini_base_url = s.gemini_base_url || "";
          appSettings.concurrency = s.concurrency || 12;
          appSettings.custom_prompt = s.custom_prompt || "";
          appSettings.auto_audiobook = !!s.auto_audiobook;
          appSettings.tts_provider = s.tts_provider || "edge";
          appSettings.tts_voice = s.tts_voice || "vi-VN-HoaiMyNeural";
          appSettings.tts_model = s.tts_model || "";
          appSettings.tts_api_key = s.tts_api_key || "";
          appSettings.tts_base_url = s.tts_base_url || "";
          appSettings.tts_rate = Number(s.tts_rate) || 1.0;
          appSettings.tts_clean_script = s.tts_clean_script !== false;
          appSettings.tts_strip_citations = !!s.tts_strip_citations;
          settingsLocked = !!s.settings_locked;
          if (el("autoAudiobookCheckbox")) {
            el("autoAudiobookCheckbox").checked = appSettings.auto_audiobook;
          }
          if (el("quickCustomPromptInput") && !el("quickCustomPromptInput").value) {
            el("quickCustomPromptInput").value = appSettings.custom_prompt || "";
          }
          if (s.cache_stats) {
            if (el("headerCacheCountText")) {
              el("headerCacheCountText").textContent = String(s.cache_stats.total_entries || 0);
            }
          }
        }
      }
    } catch (err) {
      console.warn("Could not fetch /api/settings:", err);
    }

    syncSettingsToModal();
    updateHeaderPills();
    discoverModelsFromServer(false);
  }

  async function persistSettingsToBackend(silent = false) {
    try {
      localStorage.setItem("bth_settings_v30", JSON.stringify(appSettings));
    } catch (_) {}

    try {
      const payload = {
        ...appSettings,
        provider: appSettings.provider === "gtx" ? "google_free" : appSettings.provider,
      };
      const res = await fetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (res.ok && !silent) {
        showToast("Đã lưu Kho API Key & Cấu hình AI thành công!", "success");
      }
    } catch (err) {
      if (!silent) showToast("Đã lưu cấu hình trên trình duyệt.", "info");
    }
    updateHeaderPills();
  }

  async function discoverModelsFromServer(showNotice = true) {
    try {
      const res = await fetch("/api/settings/models", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...appSettings,
          provider: appSettings.provider === "gtx" ? "google_free" : appSettings.provider,
        }),
      });
      if (!res.ok) return;
      const data = await res.json();
      const qSelect = el("quickModelSelect");
      const gwSelect = el("settingModelSelectGateway");
      const gmSelect = el("settingGeminiModelSelect");

      let totalCount = 0;
      (data.gateway_models || []).forEach((m) => {
        totalCount++;
        discoveredGatewayModels.add(m);
        ensureSelectHasOption(qSelect, m, "optgroupGateway");
        ensureSelectHasOption(gwSelect, m);
      });
      (data.gemini_models || []).forEach((m) => {
        totalCount++;
        ensureSelectHasOption(qSelect, m, "optgroupGemini");
        ensureSelectHasOption(gmSelect, m);
      });
      (data.other_models || []).forEach((m) => {
        totalCount++;
        ensureSelectHasOption(qSelect, m, "optgroupOther");
      });

      updateHeaderPills();
      if (showNotice) {
        showToast(
          `Đã quét thành công ${totalCount} Models từ Claude Gateway & Google Gemini Ultra!`,
          "success"
        );
      }
    } catch (err) {
      if (showNotice) {
        showToast("Không thể quét thêm model từ máy chủ lúc này.", "warning");
      }
    }
  }

  function syncSettingsToModal() {
    const pKey = appSettings.provider === "google_free" ? "gtx" : appSettings.provider;
    if (el("settingProviderSelect")) el("settingProviderSelect").value = pKey;

    const gwModel =
      appSettings.model && !appSettings.model.startsWith("gemini")
        ? appSettings.model
        : "cc/claude-sonnet-5-5";
    if (el("settingModelInput")) el("settingModelInput").value = gwModel;
    if (el("settingModelSelectGateway")) {
      ensureSelectHasOption(el("settingModelSelectGateway"), gwModel);
      el("settingModelSelectGateway").value = gwModel;
    }
    if (el("settingBaseUrlInput")) {
      el("settingBaseUrlInput").value =
        appSettings.base_url || "https://api.openai.com/v1";
    }
    if (el("settingApiKeysTextarea")) {
      el("settingApiKeysTextarea").value = (appSettings.api_keys || []).join("\n");
    }

    const gmModel = appSettings.gemini_model || "gemini-2.5-pro";
    if (el("settingGeminiModelInput")) el("settingGeminiModelInput").value = gmModel;
    if (el("settingGeminiModelSelect")) {
      ensureSelectHasOption(el("settingGeminiModelSelect"), gmModel);
      el("settingGeminiModelSelect").value = gmModel;
    }
    if (el("settingGeminiBaseUrlInput")) {
      el("settingGeminiBaseUrlInput").value = appSettings.gemini_base_url || "";
    }
    if (el("settingGeminiApiKeysTextarea")) {
      el("settingGeminiApiKeysTextarea").value = (appSettings.gemini_api_keys || []).join(
        "\n"
      );
    }

    if (el("settingConcurrencyRange"))
      el("settingConcurrencyRange").value = appSettings.concurrency || 12;
    if (el("concurrencyValueText"))
      el("concurrencyValueText").textContent = appSettings.concurrency || 12;
    if (el("settingCustomPromptTextarea"))
      el("settingCustomPromptTextarea").value = appSettings.custom_prompt || "";

    // TTS / Audiobook Settings in Modal & Studio defaults
    const ttsProv = appSettings.tts_provider || "edge";
    if (el("settingTtsProviderSelect")) el("settingTtsProviderSelect").value = ttsProv;
    populateTtsVoiceSelect(el("settingTtsVoiceSelect"), ttsProv, appSettings.tts_voice);
    if (el("settingTtsRateRange")) el("settingTtsRateRange").value = appSettings.tts_rate || 0.95;
    if (el("settingTtsRateVal")) el("settingTtsRateVal").textContent = `${Number(appSettings.tts_rate || 0.95).toFixed(2).replace(/\.00$/, ".0")}x`;
    if (el("settingTtsModelInput")) el("settingTtsModelInput").value = appSettings.tts_model || "";
    if (el("settingTtsApiKeyInput")) el("settingTtsApiKeyInput").value = appSettings.tts_api_key || "";
    if (el("settingTtsBaseUrlInput")) el("settingTtsBaseUrlInput").value = appSettings.tts_base_url || "";
    if (el("settingTtsAzureRegionInput")) el("settingTtsAzureRegionInput").value = appSettings.tts_azure_region || "eastasia";
    if (el("settingTtsVbeeAppIdInput")) el("settingTtsVbeeAppIdInput").value = appSettings.tts_vbee_app_id || "";
    if (el("settingAutoAudiobookCheckbox")) el("settingAutoAudiobookCheckbox").checked = !!appSettings.auto_audiobook;
    if (el("settingTtsCleanScriptCheckbox")) el("settingTtsCleanScriptCheckbox").checked = appSettings.tts_clean_script !== false;
    if (el("settingTtsStripCitationsCheckbox")) el("settingTtsStripCitationsCheckbox").checked = !!appSettings.tts_strip_citations;
    el("ttsStudioApiRow")?.classList.toggle("hidden", ttsProv === "edge" || ttsProv === "google_tts");
    el("ttsAzureRegionField")?.classList.toggle("hidden", ttsProv !== "azure");
    el("ttsVbeeAppIdField")?.classList.toggle("hidden", ttsProv !== "vbee");

    // Also sync Studio Audiobook tab controls if untouched
    if (el("abProviderSelect") && !el("abProviderSelect").dataset.userTouched) {
      el("abProviderSelect").value = ttsProv;
      populateTtsVoiceSelect(el("abVoiceSelect"), ttsProv, appSettings.tts_voice);
      populateCastingSelects(ttsProv, abVoiceCasting);
    }
    if (el("abRateRange") && !el("abRateRange").dataset.userTouched) {
      el("abRateRange").value = appSettings.tts_rate || 0.95;
      if (el("abRateVal")) el("abRateVal").textContent = `${Number(appSettings.tts_rate || 0.95).toFixed(2).replace(/\.00$/, ".0")}x`;
    }
    if (el("abMoodSelect") && !el("abMoodSelect").dataset.userTouched) {
      el("abMoodSelect").value = appSettings.tts_narration_mood || "storytelling";
    }
    if (el("abPacingSelect") && !el("abPacingSelect").dataset.userTouched) {
      el("abPacingSelect").value = appSettings.tts_pacing || "standard";
    }
    if (el("abMasteringSelect") && !el("abMasteringSelect").dataset.userTouched) {
      el("abMasteringSelect").value = appSettings.tts_mastering || "studio";
    }
    if (el("abChapterChimeCheckbox") && !el("abChapterChimeCheckbox").dataset.userTouched) {
      el("abChapterChimeCheckbox").checked = appSettings.tts_chapter_chime !== false;
    }
    if (el("abCleanScriptCheckbox") && !el("abCleanScriptCheckbox").dataset.userTouched) {
      el("abCleanScriptCheckbox").checked = appSettings.tts_clean_script !== false;
    }
    if (el("abStripCitationsCheckbox") && !el("abStripCitationsCheckbox").dataset.userTouched) {
      el("abStripCitationsCheckbox").checked = !!appSettings.tts_strip_citations;
    }
    if (el("abStripEnGlossCheckbox") && !el("abStripEnGlossCheckbox").dataset.userTouched) {
      el("abStripEnGlossCheckbox").checked = !!appSettings.tts_strip_english_gloss;
    }

    const def = PROVIDER_DEFAULTS[pKey] || PROVIDER_DEFAULTS.openai;
    if (el("providerHelpText")) el("providerHelpText").innerHTML = def.help;
  }

  function readModalSettings() {
    const pKey = el("settingProviderSelect")?.value || "openai";
    const rawGwKeys = el("settingApiKeysTextarea")?.value || "";
    const gwKeys = rawGwKeys
      .split(/[\r\n,;]+/)
      .map((k) => k.trim())
      .filter(Boolean);

    const rawGmKeys = el("settingGeminiApiKeysTextarea")?.value || "";
    const gmKeys = rawGmKeys
      .split(/[\r\n,;]+/)
      .map((k) => k.trim())
      .filter(Boolean);

    const gwModel =
      (el("settingModelInput")?.value || "").trim() || "cc/claude-sonnet-5-5";
    const gmModel =
      (el("settingGeminiModelInput")?.value || "").trim() || "gemini-2.5-pro";

    const activeModel =
      pKey === "gemini"
        ? gmModel
        : pKey === "gtx"
        ? "gtx-free"
        : gwModel;

    return {
      provider: pKey,
      model: activeModel,
      base_url:
        (el("settingBaseUrlInput")?.value || "").trim() ||
        "https://api.openai.com/v1",
      api_keys: gwKeys,
      gemini_api_keys: gmKeys,
      gemini_model: gmModel,
      gemini_base_url: (el("settingGeminiBaseUrlInput")?.value || "").trim(),
      concurrency: Number(el("settingConcurrencyRange")?.value) || 12,
      custom_prompt: (el("settingCustomPromptTextarea")?.value || "").trim(),
      auto_audiobook: !!el("settingAutoAudiobookCheckbox")?.checked,
      tts_provider: el("settingTtsProviderSelect")?.value || "edge",
      tts_voice: el("settingTtsVoiceSelect")?.value || "vi-VN-HoaiMyNeural",
      tts_model: (el("settingTtsModelInput")?.value || "").trim(),
      tts_api_key: (el("settingTtsApiKeyInput")?.value || "").trim(),
      tts_base_url: (el("settingTtsBaseUrlInput")?.value || "").trim(),
      tts_azure_region: (el("settingTtsAzureRegionInput")?.value || "eastasia").trim(),
      tts_vbee_app_id: (el("settingTtsVbeeAppIdInput")?.value || "").trim(),
      tts_rate: Number(el("settingTtsRateRange")?.value) || 0.95,
      tts_clean_script: el("settingTtsCleanScriptCheckbox")
        ? !!el("settingTtsCleanScriptCheckbox").checked
        : true,
      tts_strip_citations: !!el("settingTtsStripCitationsCheckbox")?.checked,
    };
  }

  async function saveSettingsFromModal() {
    const next = readModalSettings();
    appSettings = { ...appSettings, ...next };
    if (el("autoAudiobookCheckbox")) {
      el("autoAudiobookCheckbox").checked = !!appSettings.auto_audiobook;
    }
    await persistSettingsToBackend(false);
    closeSettingsModal();
  }

  async function testApiConnection() {
    const alertBox = el("testConnectionResult");
    const btn = el("btnTestConnection");
    if (!alertBox) return;

    const candidate = readModalSettings();
    const payload = {
      ...candidate,
      provider: candidate.provider === "gtx" ? "google_free" : candidate.provider,
    };

    alertBox.className = "connection-alert";
    alertBox.innerHTML = "⏳ Đang kiểm tra kết nối tới AI Provider & Kho Key...";
    if (btn) btn.disabled = true;

    try {
      const res = await fetch("/api/settings/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (data.ok) {
        alertBox.className = "connection-alert alert-success";
        alertBox.innerHTML = `
          <div><strong>✅ ${escapeHtml(data.message)}</strong> (Kho Gateway: ${data.gateway_keys_count || 0} key · Kho Gemini: ${data.gemini_keys_count || 0} key)</div>
          <div style="margin-top:4px;font-size:0.8rem;opacity:0.9;">
            <em>Câu mẫu dịch thử:</em> "${escapeHtml(data.sample_translation || "")}"
          </div>
        `;
      } else {
        alertBox.className = "connection-alert alert-error";
        alertBox.innerHTML = `<strong>❌ Kết nối thất bại:</strong> ${escapeHtml(
          data.message || data.error || "Không rõ nguyên nhân"
        )}`;
      }
    } catch (err) {
      alertBox.className = "connection-alert alert-error";
      alertBox.innerHTML = `<strong>❌ Lỗi kết nối máy chủ:</strong> ${escapeHtml(err.message)}`;
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function openSettingsModal(focusGemini = false) {
    syncSettingsToModal();
    updateHeaderPills();
    if (el("testConnectionResult")) {
      el("testConnectionResult").className = "connection-alert hidden";
    }
    el("settingsModalBackdrop")?.classList.remove("hidden");
    if (focusGemini) {
      setTimeout(() => {
        el("settingGeminiApiKeysTextarea")?.focus();
      }, 120);
    }
  }

  function closeSettingsModal() {
    el("settingsModalBackdrop")?.classList.add("hidden");
  }

  // =========================================================================
  // 2. SEARCH BOOKS & 1-CLICK AUTO TRANSLATE
  // =========================================================================
  async function startOneClickAutoJob() {
    const queryInput = el("bookQueryInput");
    const query = (queryInput?.value || "").trim();
    if (!query) {
      showToast("Vui lòng nhập tên cuốn sách bạn cần tìm và dịch!", "warning");
      queryInput?.focus();
      return;
    }

    const preferredFormat = el("preferredFormatSelect")?.value || "auto";
    const config = getCurrentQuickConfig();
    const btn = el("btnOneClickAuto");
    if (btn) btn.disabled = true;

    try {
      showToast(`Đang tự động tìm và dịch sách: "${query}"...`, "info");
      const res = await fetch("/api/jobs/auto", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          query,
          preferred_format: preferredFormat,
          config,
        }),
      });
      const data = await readJsonSafe(res);
      if (!res.ok || !data.ok) {
        throw new Error(detailText(data) || data.message || "Không thể tạo tiến trình dịch tự động.");
      }

      activeJobId = data.job_id;
      renderedPreviewCount = 0;
      await fetchJobsList();
      selectJob(activeJobId);
      el("studioActiveView")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (err) {
      showToast(err.message || "Lỗi khi bắt đầu dịch tự động", "error");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  let currentEditionFilter = "all";

  async function searchAndShowVersions() {
    const queryInput = el("bookQueryInput");
    const query = (queryInput?.value || "").trim();
    if (!query) {
      showToast("Vui lòng nhập tên sách để Agent 1 tìm mọi phiên bản & sách leak!", "warning");
      queryInput?.focus();
      return;
    }

    const section = el("searchResultsSection");
    const loading = el("searchLoadingState");
    const tableWrap = el("searchResultsTableWrap");
    const tbody = el("searchResultsTbody");
    const countBadge = el("searchResultsCount");
    const btnSearch = el("btnSearchAndPick");

    section?.classList.remove("hidden");
    loading?.classList.remove("hidden");
    tableWrap?.classList.add("hidden");
    if (tbody) tbody.innerHTML = "";
    if (btnSearch) btnSearch.disabled = true;

    try {
      const res = await fetch(`/api/search?q=${encodeURIComponent(query)}&limit=35`);
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || "Lỗi khi tìm kiếm sách.");
      }

      searchResultsCache = data.results || [];
      currentEditionFilter = "all";
      document.querySelectorAll("#editionFilterPills [data-fmt-filter]").forEach((b) => {
        b.classList.toggle("active-filter", b.getAttribute("data-fmt-filter") === "all");
      });

      if (countBadge) countBadge.textContent = `${searchResultsCache.length} phiên bản`;

      if (searchResultsCache.length === 0) {
        if (tbody) {
          tbody.innerHTML = `
            <tr>
              <td colspan="6" class="text-center text-muted" style="padding: 2rem;">
                Không tìm thấy phiên bản nào cho từ khóa <strong>"${escapeHtml(query)}"</strong>. Hãy thử nhập tên sách ngắn gọn hơn hoặc kèm tên tác giả.
              </td>
            </tr>
          `;
        }
      } else {
        renderSearchResultsTable(searchResultsCache);
        showToast(
          `Agent 1 đã tìm thấy ${searchResultsCache.length} phiên bản / bản leak cho "${query}". Hãy chọn bản bạn muốn dịch!`,
          "success"
        );
      }
    } catch (err) {
      showToast(err.message || "Không thể tìm kiếm sách", "error");
    } finally {
      loading?.classList.add("hidden");
      tableWrap?.classList.remove("hidden");
      if (btnSearch) btnSearch.disabled = false;
    }
  }

  const AVAIL_KIND_LABELS = {
    public_domain: "Miễn phí (public domain)",
    borrow: "Mượn miễn phí",
    buy_ebook: "Mua bản điện tử",
    buy_print: "Mua sách in",
    preview: "Đọc thử",
    library: "Thư viện",
  };

  function safeUrl(u) {
    return /^https?:\/\//i.test(String(u || "")) ? String(u) : "#";
  }

  function renderBookInfo(data) {
    const panel = el("bookInfoPanel");
    if (!panel) return;
    const works = data.works || [];
    const warn = (data.warnings || []).length
      ? `<div class="bookinfo-warn">Một số nguồn không phản hồi: ${escapeHtml((data.warnings || []).join(", "))}. Kết quả có thể thiếu.</div>`
      : "";
    if (!works.length) {
      panel.innerHTML = `<div class="bookinfo-empty">Không tìm thấy thông tin cho <strong>"${escapeHtml(data.query || "")}"</strong>. Thử tên gốc tiếng Anh, tên tác giả hoặc ISBN.</div>${warn}`;
      return;
    }
    panel.innerHTML =
      `<div class="bookinfo-head"><strong>Thông tin sách</strong><button type="button" id="btnCloseBookInfo" class="btn-xs">Đóng</button></div>` +
      works
        .map((w) => {
          const cover = w.cover_url
            ? `<img src="${escapeHtml(safeUrl(w.cover_url))}" alt="" class="bookinfo-cover" onerror="this.style.display='none'" />`
            : "";
          const trans = (w.translations || [])
            .map(
              (t) =>
                `<li>${escapeHtml(t.title)}${t.publisher ? " · " + escapeHtml(t.publisher) : ""}${t.year ? " · " + escapeHtml(String(t.year)) : ""}</li>`
            )
            .join("");
          const transBlock = trans
            ? `<div class="bookinfo-sec"><span class="bookinfo-tag ok">Đã có bản dịch</span><ul>${trans}</ul></div>`
            : `<div class="bookinfo-sec"><span class="bookinfo-tag">Chưa thấy bản dịch trong dữ liệu (có thể dữ liệu thiếu)</span></div>`;
          const direct = (w.availability || []).filter((a) => a.type === "direct");
          const links = (w.availability || []).filter((a) => a.type === "search_link");
          const directHtml = direct.length
            ? direct
                .map(
                  (a) =>
                    `<li><span class="bookinfo-kind">${escapeHtml(AVAIL_KIND_LABELS[a.kind] || a.kind)}</span> <a href="${escapeHtml(safeUrl(a.url))}" target="_blank" rel="noopener noreferrer">${escapeHtml(a.label)}</a>${a.price ? " · " + escapeHtml(a.price) : ""}</li>`
                )
                .join("")
            : `<li class="text-muted">Chưa thấy nguồn mua/mượn trực tiếp. Dùng các link tìm kiếm bên dưới.</li>`;
          const linksHtml = links
            .map(
              (a) =>
                `<a class="bookinfo-chip" href="${escapeHtml(safeUrl(a.url))}" target="_blank" rel="noopener noreferrer">${escapeHtml(a.label)}</a>`
            )
            .join("");
          const meta =
            escapeHtml((w.authors || []).slice(0, 3).join(", ")) +
            (w.first_publish_year ? " · " + escapeHtml(String(w.first_publish_year)) : "") +
            (w.edition_count ? " · " + escapeHtml(String(w.edition_count)) + " ấn bản" : "") +
            (w.isbn13 ? " · ISBN " + escapeHtml(w.isbn13) : "");
          return `<div class="bookinfo-card">
            ${cover}
            <div class="bookinfo-body">
              <div class="bookinfo-title">${escapeHtml(w.title)}</div>
              <div class="bookinfo-meta">${meta}</div>
              ${transBlock}
              <div class="bookinfo-sec"><strong>Kiếm hợp pháp ở đâu</strong><ul>${directHtml}</ul>${linksHtml ? `<div class="bookinfo-chips">${linksHtml}</div>` : ""}</div>
            </div>
          </div>`;
        })
        .join("") +
      warn;
    el("btnCloseBookInfo")?.addEventListener("click", () => panel.classList.add("hidden"));
  }

  async function discoverBookInfo() {
    const q = (el("bookQueryInput")?.value || "").trim();
    if (q.length < 2) {
      showToast("Hãy nhập tên sách, tác giả hoặc ISBN để tra cứu.", "warning");
      return;
    }
    const panel = el("bookInfoPanel");
    const btn = el("btnBookInfo");
    if (btn) btn.disabled = true;
    if (panel) {
      panel.classList.remove("hidden");
      panel.innerHTML = `<div class="loading-inline"><div class="spinner-sm"></div><span>Đang tra cứu thông tin sách...</span></div>`;
    }
    try {
      const lang = el("targetLangSelect")?.value || "vi";
      const res = await fetch(`/api/discover?q=${encodeURIComponent(q)}&lang=${encodeURIComponent(lang)}`);
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Không tra cứu được.");
      renderBookInfo(data);
    } catch (err) {
      if (panel) panel.innerHTML = `<div class="bookinfo-empty">Lỗi: ${escapeHtml(err.message || String(err))}</div>`;
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function applyEditionFilter(filterType) {
    currentEditionFilter = filterType || "all";
    document.querySelectorAll("#editionFilterPills [data-fmt-filter]").forEach((b) => {
      b.classList.toggle("active-filter", b.getAttribute("data-fmt-filter") === currentEditionFilter);
    });
    if (!searchResultsCache.length) return;
    let filtered = searchResultsCache;
    if (currentEditionFilter === "epub") {
      filtered = searchResultsCache.filter((r) => String(r.format || "").toLowerCase() === "epub");
    } else if (currentEditionFilter === "pdf") {
      filtered = searchResultsCache.filter((r) => String(r.format || "").toLowerCase() === "pdf");
    } else if (currentEditionFilter === "leak") {
      filtered = searchResultsCache.filter((r) => {
        const src = String(r.source || "").toLowerCase();
        return src.includes("leak") || src.includes("github") || src.includes("drive") || src.includes("direct");
      });
    }
    const countBadge = el("searchResultsCount");
    if (countBadge) {
      countBadge.textContent = `${filtered.length}/${searchResultsCache.length} phiên bản`;
    }
    renderSearchResultsTable(filtered);
  }

  function renderSearchResultsTable(items) {
    const tbody = el("searchResultsTbody");
    if (!tbody) return;

    if (!items || items.length === 0) {
      tbody.innerHTML = `
        <tr>
          <td colspan="6" class="text-center text-muted" style="padding: 1.5rem;">
            Không có phiên bản nào thuộc bộ lọc này. Hãy bấm <strong>"Tất cả"</strong> để xem toàn bộ ${searchResultsCache.length} phiên bản.
          </td>
        </tr>
      `;
      return;
    }

    tbody.innerHTML = items
      .map((item) => {
        const realIdx = searchResultsCache.indexOf(item);
        const fmt = String(item.format || "epub").toLowerCase();
        const badgeCls = getFormatBadgeClass(fmt);
        const fmtLabel =
          fmt === "epub"
            ? "EPUB ★ Chuẩn dịch"
            : fmt === "docx"
            ? "DOCX Word"
            : fmt.toUpperCase();

        const coverHtml = item.cover_url
          ? `<img src="${escapeHtml(safeUrl(item.cover_url))}" alt="" class="book-cover-thumb" onerror="this.style.display='none'" />`
          : `<div class="book-cover-fallback">${fmt === "epub" ? "📗" : "📕"}</div>`;

        const yearBadge = item.year
          ? `<span style="display:inline-block;padding:1px 6px;border-radius:4px;background:rgba(99,102,241,0.12);color:#818cf8;font-weight:600;font-size:0.72rem;margin-right:4px;">${escapeHtml(
              item.year
            )}</span>`
          : "";
        const editionText = item.edition || (item.size ? `Dung lượng: ${item.size}` : "Ấn bản tiêu chuẩn");
        const sizeNote = item.size ? ` · ${escapeHtml(item.size)}` : "";

        return `
          <tr>
            <td>
              <div class="book-cell">
                ${coverHtml}
                <div>
                  <div class="book-title-cell">${escapeHtml(item.title)}</div>
                  <div class="book-sub-cell">
                    ${yearBadge}<span>${escapeHtml(editionText)}${sizeNote}</span> · Điểm khớp: <strong>${
          item.priority_score || 80
        }</strong>
                  </div>
                </div>
              </div>
            </td>
            <td>${escapeHtml(item.author || "Unknown")}</td>
            <td><span class="fmt-badge ${badgeCls}">${escapeHtml(fmtLabel)}</span></td>
            <td>${escapeHtml(item.year || "—")}${
          item.size ? `<div class="text-muted text-xs">${escapeHtml(item.size)}</div>` : ""
        }</td>
            <td>
              <span class="source-badge">${escapeHtml(item.source || "Archive")}</span>
              ${
                item.download_url
                  ? `<div style="margin-top:3px;"><a href="${escapeHtml(
                      safeUrl(item.download_url)
                    )}" target="_blank" rel="noopener noreferrer" style="font-size:0.72rem;color:#60a5fa;text-decoration:none;">🔗 Xem file gốc ↗</a></div>`
                  : ""
              }
            </td>
            <td class="text-right">
              <button type="button" class="btn btn-primary btn-sm btn-pick-book" data-idx="${realIdx}">
                ⚡ Chọn &amp; Dịch bản này
              </button>
            </td>
          </tr>
        `;
      })
      .join("");

    tbody.querySelectorAll(".btn-pick-book").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const idx = Number(btn.getAttribute("data-idx"));
        const chosen = searchResultsCache[idx];
        if (chosen) {
          await startJobFromSearchResult(chosen, btn);
        }
      });
    });
  }

  async function startJobFromSearchResult(bookItem, triggerBtn) {
    if (triggerBtn) triggerBtn.disabled = true;
    const config = getCurrentQuickConfig();
    try {
      showToast(
        `Đang tải & dịch [${(bookItem.format || "").toUpperCase()}] "${bookItem.title}"...`,
        "info"
      );
      const res = await fetch("/api/jobs/from-search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ book: bookItem, config }),
      });
      const data = await readJsonSafe(res);
      if (!res.ok || !data.ok) {
        throw new Error(detailText(data) || "Không thể khởi tạo tiến trình dịch.");
      }

      activeJobId = data.job_id;
      renderedPreviewCount = 0;
      await fetchJobsList();
      selectJob(activeJobId);
      el("studioActiveView")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (err) {
      showToast(err.message || "Lỗi khi bắt đầu dịch phiên bản đã chọn", "error");
    } finally {
      if (triggerBtn) triggerBtn.disabled = false;
    }
  }

  // =========================================================================
  // 3. DRAG & DROP FILE UPLOAD
  // =========================================================================
  function handleFileChosen(file) {
    if (!file) return;
    selectedUploadFile = file;
    if (el("selectedFileName")) el("selectedFileName").textContent = file.name;
    if (el("selectedFileSize"))
      el("selectedFileSize").textContent = `(${formatBytes(file.size)})`;
    el("fileDropzone")?.classList.add("hidden");
    el("selectedFileBar")?.classList.remove("hidden");
  }

  function clearSelectedFile() {
    selectedUploadFile = null;
    if (el("fileUploadInput")) el("fileUploadInput").value = "";
    el("selectedFileBar")?.classList.add("hidden");
    el("fileDropzone")?.classList.remove("hidden");
  }

  async function startUploadTranslation() {
    if (!selectedUploadFile) {
      showToast("Vui lòng chọn một file sách (.epub, .docx, .pdf, .txt) trước!", "warning");
      return;
    }

    const btn = el("btnStartUploadTranslate");
    if (btn) btn.disabled = true;

    try {
      const config = getCurrentQuickConfig();
      const formData = new FormData();
      formData.append("file", selectedUploadFile);
      formData.append("config", JSON.stringify(config));

      showToast(`Đang tải lên & bắt đầu dịch file "${selectedUploadFile.name}"...`, "info");
      const res = await fetch("/api/jobs/upload", {
        method: "POST",
        body: formData,
      });
      const data = await readJsonSafe(res);
      if (!res.ok || !data.ok) {
        throw new Error(detailText(data) || "Không thể tải file lên để dịch.");
      }

      clearSelectedFile();
      activeJobId = data.job_id;
      renderedPreviewCount = 0;
      await fetchJobsList();
      selectJob(activeJobId);
    } catch (err) {
      showToast(err.message || "Lỗi khi dịch file tải lên", "error");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  // =========================================================================
  // 4. JOBS SIDEBAR & LIVE TRANSLATION STUDIO
  // =========================================================================
  async function fetchJobsList() {
    try {
      const res = await fetch(
        activeJobId ? `/api/jobs?active=${encodeURIComponent(activeJobId)}` : "/api/jobs"
      );
      if (!res.ok) return;
      const data = await res.json();
      jobsList = data.jobs || [];

      if (!activeJobId && jobsList.length > 0) {
        activeJobId = jobsList[0].id;
      }

      renderJobsSidebar();

      if (activeJobId) {
        const active = jobsList.find((j) => j.id === activeJobId);
        if (active) {
          renderActiveJobStudio(active);
        }
      }
    } catch (err) {
      console.debug("Polling jobs error:", err);
    }
  }

  function selectJob(jobId) {
    if (activeJobId !== jobId) {
      activeJobId = jobId;
      renderedPreviewCount = 0;
      if (el("livePreviewList")) el("livePreviewList").innerHTML = "";
      // Stop any audio playing from the previous job so it doesn't keep playing invisibly
      const audioEl = el("abAudioElement");
      if (audioEl) {
        try { audioEl.pause(); } catch (_) {}
        audioEl.removeAttribute("data-src-url");
      }
      abPlayingJobId = null;
      abPlayingChapterIdx = 0;
      abRenderedSig = "";
      abPrefsLoadedForJobId = null;
      abVoiceCasting = {};
      abPronDict = [];
      if (window.BTHAudiobookPlayer && window.BTHAudiobookPlayer.onJobSwitched) {
        window.BTHAudiobookPlayer.onJobSwitched();
      }
    }
    renderJobsSidebar();
    const job = jobsList.find((j) => j.id === jobId);
    if (job) {
      renderActiveJobStudio(job);
    }
    fetchJobsList(); // lấy bản đầy đủ (preview, log, glossary) của job vừa chọn
  }

  function renderJobsSidebar() {
    const container = el("jobsListContainer");
    const badge = el("jobsTotalBadge");
    if (badge) badge.textContent = String(jobsList.length);
    if (!container) return;

    if (jobsList.length === 0) {
      container.innerHTML = `
        <div class="empty-jobs-state" id="emptyJobsState">
          <div class="empty-icon">🚀</div>
          <p>Chưa có tiến trình dịch nào.</p>
          <span>Hãy nhập tên sách ở trên và bấm <strong>1-Click Auto</strong> hoặc kéo thả file vào để bắt đầu!</span>
        </div>
      `;
      return;
    }

    container.innerHTML = jobsList
      .map((job) => {
        const isActive = job.id === activeJobId;
        const fmt = String(job.format || "epub").toUpperCase();
        const fmtClass = getFormatBadgeClass(job.format);
        const stMeta = STATUS_LABELS[job.status] || STATUS_LABELS.queued;
        const pct = Math.min(100, Math.max(0, Math.round(job.progress || 0)));

        return `
          <div class="job-card-item ${isActive ? "active" : ""}" data-job-id="${escapeHtml(job.id)}">
            <div class="job-card-top">
              <span class="fmt-badge ${fmtClass}">${escapeHtml(fmt)}</span>
              <span class="job-status-badge ${stMeta.cls}${job.status === "completed" && jobHasWarning(job) ? " status-warn" : ""}">${escapeHtml(stMeta.text)}${job.status === "completed" && jobHasWarning(job) ? " ⚠" : ""}</span>
            </div>
            <div class="job-card-title" title="${escapeHtml(job.title)}">${escapeHtml(job.title)}</div>
            ${jobEngineChip(job) || jobUntranslated(job).n > 0 ? `<div class="job-card-chips">${jobEngineChip(job)}${jobUntranslated(job).n > 0 ? `<span class="engine-chip engine-chip-warn">⚠ ${jobUntranslated(job).n} đoạn chưa dịch</span>` : ""}</div>` : ""}
            <div class="job-card-meta">
              <span>${escapeHtml(job.target_lang || "Tiếng Việt")}</span>
              <strong>${pct}%</strong>
            </div>
            <div class="job-mini-bar">
              <div class="job-mini-fill" style="width: ${pct}%"></div>
            </div>
          </div>
        `;
      })
      .join("");

    container.querySelectorAll(".job-card-item").forEach((card) => {
      card.addEventListener("click", () => {
        const jid = card.getAttribute("data-job-id");
        if (jid) selectJob(jid);
      });
    });
  }

  function renderActiveJobStudio(job) {
    const emptyView = el("studioEmptyView");
    const activeView = el("studioActiveView");
    if (!job) {
      emptyView?.classList.remove("hidden");
      activeView?.classList.add("hidden");
      return;
    }

    emptyView?.classList.add("hidden");
    activeView?.classList.remove("hidden");

    // Header badges & title
    const fmt = String(job.format || "epub").toUpperCase();
    const fmtBadge = el("activeJobFormatBadge");
    if (fmtBadge) {
      fmtBadge.className = `fmt-badge ${getFormatBadgeClass(job.format)}`;
      fmtBadge.textContent = fmt;
    }

    const stMeta = STATUS_LABELS[job.status] || STATUS_LABELS.queued;
    const stBadge = el("activeJobStatusBadge");
    if (stBadge) {
      const warnDone = job.status === "completed" && jobHasWarning(job);
      stBadge.className = `job-status-badge ${stMeta.cls}${warnDone ? " status-warn" : ""}`;
      stBadge.textContent = warnDone ? stMeta.text + " ⚠" : stMeta.text;
    }

    const qBox = el("activeJobQuality");
    if (qBox) {
      const uq = jobUntranslated(job);
      const warns = Array.isArray(job.warnings) ? job.warnings : [];
      const qa = job.layout_qa && typeof job.layout_qa === "object" ? job.layout_qa : null;
      let html = jobEngineChip(job);
      if (uq.n > 0) {
        html += `<span class="engine-chip engine-chip-warn">⚠ ${uq.n} đoạn chưa dịch (${uq.pct.toFixed(1).replace(/\.0$/, "")}%)</span>`;
      }
      if (qa && Number(qa.rendered || 0) > 0) {
        const ov = Number(qa.overflow || 0);
        const hs = Number(qa.heavy_shrunk || 0);
        const sh = Number(qa.shrunk || 0);
        const rev = Array.isArray(qa.review_pages) ? qa.review_pages : [];
        if (ov > 0 || hs > 0) {
          const pagesStr = rev.length
            ? ` · Soát trang: ${rev.slice(0, 12).join(", ")}${rev.length > 12 ? "…" : ""}`
            : "";
          html += `<span class="engine-chip engine-chip-warn" title="Báo cáo chế bản PDF: số khung bị co chữ mạnh (<72%) hoặc tràn khung">📐 Chế bản PDF: ${qa.rendered} khung · ${hs} co mạnh · ${ov} tràn${escapeHtml(pagesStr)}</span>`;
        } else {
          html += `<span class="engine-chip" title="Báo cáo chế bản PDF">📐 Chế bản PDF chuẩn: ${qa.rendered} khung (${sh} co nhẹ · 0 tràn)</span>`;
        }
      }
      if (warns.length) {
        html += `<ul class="job-warn-list">${warns.map((w) => `<li>${escapeHtml(w)}</li>`).join("")}</ul>`;
      }
      qBox.innerHTML = html;
      qBox.classList.toggle("hidden", !html);
      const hasQaWarn = Boolean(qa && (Number(qa.overflow || 0) > 0 || Number(qa.heavy_shrunk || 0) > 0));
      qBox.classList.toggle("has-warn", uq.n > 0 || warns.length > 0 || hasQaWarn || job.effective_provider === "google_free");
    }

    if (el("activeJobLangBadge")) {
      const modeStr = job.bilingual ? "Song ngữ" : "Đơn ngữ";
      el("activeJobLangBadge").textContent = `➔ ${job.target_lang || "Tiếng Việt"} (${modeStr})`;
    }

    if (el("activeJobEditedBadge")) {
      const edCount = job.edited_chunks || 0;
      el("activeJobEditedBadge").textContent =
        job.enable_editor_agent === false
          ? "⚡ Agent 4: Tắt"
          : `✨ Agent 4 đã chuốt: ${edCount} đoạn`;
    }

    if (el("activeJobTitle")) el("activeJobTitle").textContent = job.title || "Sách đang dịch";
    if (el("activeJobMessage")) el("activeJobMessage").textContent = job.message || "";

    // Cancel button visibility
    const isRunning = [
      "queued",
      "searching",
      "downloading",
      "extracting_glossary",
      "awaiting_glossary_approval",
      "translating",
      "editing",
      "packaging",
    ].includes(job.status);
    const cancelBtn = el("btnCancelActiveJob");
    if (cancelBtn) {
      cancelBtn.style.display = isRunning ? "inline-flex" : "none";
    }

    // Resume / Delete buttons (backend supports resuming interrupted, failed, and cancelled)
    const canResume = ["interrupted", "failed", "cancelled"].includes(job.status);
    el("btnResumeActiveJob")?.classList.toggle("hidden", !canResume);
    el("btnDeleteActiveJob")?.classList.toggle("hidden", isRunning);

    // Elapsed time
    if (el("activeJobElapsed")) {
      const t0 = Number(job.started_at || job.created_at || 0);
      const t1 = isRunning ? Date.now() / 1000 : Number(job.finished_at || job.updated_at || 0);
      el("activeJobElapsed").textContent =
        t0 > 0 && t1 >= t0 ? `⏳ Đã chạy: ${formatDuration(t1 - t0)}` : "⏳ Đã chạy: --";
    }

    // BOOK BRIEF (don't clobber while user is typing)
    const briefTa = el("bookBriefTextarea");
    if (briefTa && document.activeElement !== briefTa) {
      const incoming = job.brief || "";
      if (briefTa.dataset.jobId !== job.id || briefTa.dataset.dirty !== "1") {
        if (briefTa.value !== incoming) briefTa.value = incoming;
        briefTa.dataset.jobId = job.id;
        briefTa.dataset.dirty = "0";
      }
    }

    // Glossary Approval Banner & Tab Button
    const isAwaitingGlossary = job.status === "awaiting_glossary_approval";
    el("glossaryApprovalBanner")?.classList.toggle("hidden", !isAwaitingGlossary);
    el("btnApproveGlossaryTab")?.classList.toggle("hidden", !isAwaitingGlossary);

    // Highlight active Agent Node Card in top 5-Agent Pipeline
    const activeAgentNum = Number(job.active_agent || job.stage || 1);
    document.querySelectorAll("#agentPipelineCards .agent-node-card").forEach((node) => {
      const n = Number(node.getAttribute("data-agent-node"));
      node.classList.toggle("agent-running", isRunning && n === activeAgentNum);
    });

    // Live indicator
    const liveBadge = el("liveIndicatorBadge");
    if (liveBadge) {
      liveBadge.textContent = isRunning ? "LIVE" : job.status === "completed" ? "DONE" : "STOPPED";
    }

    // Stepper 5 steps
    const currentStage = Number(job.stage) || 1;
    const stepper = el("jobStepper");
    if (stepper) {
      stepper.querySelectorAll(".step-item").forEach((stepEl) => {
        const sNum = Number(stepEl.getAttribute("data-step"));
        stepEl.classList.remove("active", "completed");
        if (job.status === "completed" || sNum < currentStage) {
          stepEl.classList.add("completed");
        } else if (sNum === currentStage) {
          stepEl.classList.add("active");
        }
      });
    }

    // Progress bar & metrics
    const pct = Math.min(100, Math.max(0, Number(job.progress || 0)));
    if (el("activeJobPercent")) el("activeJobPercent").textContent = `${pct.toFixed(1)}%`;
    if (el("activeJobProgressFill")) el("activeJobProgressFill").style.width = `${pct}%`;

    const doneChunks = job.done_chunks || 0;
    const totalChunks = job.total_chunks || 0;
    if (el("activeJobChunks")) {
      el("activeJobChunks").textContent =
        totalChunks > 0
          ? `(${doneChunks} / ${totalChunks} đoạn văn)`
          : job.status === "completed"
          ? "(Hoàn tất)"
          : "(Đang chuẩn bị...)";
    }

    if (el("activeJobSpeed")) {
      const spd = job.speed_chunks_per_min || 0;
      el("activeJobSpeed").textContent =
        spd > 0 ? `⚡ ${spd} đoạn/phút` : "⚡ Đa luồng Async";
    }
    if (el("activeJobEta")) {
      el("activeJobEta").textContent = `⏱️ ETA: ${formatEta(job.eta_seconds)}`;
    }

    // Download Outputs Bar
    const dlBar = el("downloadOutputsBar");
    const outputs = job.outputs || {};
    if (job.status === "completed" && (outputs.primary || outputs.docx || outputs.bilingual)) {
      dlBar?.classList.remove("hidden");
      const btnPrimary = el("btnDownloadPrimary");
      const btnBi = el("btnDownloadBilingual");
      const btnDocx = el("btnDownloadDocx");

      if (el("primaryExtText")) el("primaryExtText").textContent = `.${fmt}`;

      if (btnPrimary) {
        if (outputs.primary) {
          btnPrimary.href = outputs.primary;
          btnPrimary.classList.remove("hidden");
        } else {
          btnPrimary.classList.add("hidden");
        }
      }
      if (btnBi) {
        if (outputs.bilingual && outputs.bilingual !== outputs.primary) {
          btnBi.href = outputs.bilingual;
          btnBi.classList.remove("hidden");
        } else {
          btnBi.classList.add("hidden");
        }
      }
      if (btnDocx) {
        if (outputs.docx) {
          btnDocx.href = outputs.docx;
          btnDocx.classList.remove("hidden");
        } else {
          btnDocx.classList.add("hidden");
        }
      }
    } else {
      dlBar?.classList.add("hidden");
    }

    // Render Live Preview Stream (with Agent 3 Draft vs Agent 4 Polished + Inline Edit)
    renderLivePreviews(job.previews || []);

    // Render Agent Handoff Logs
    renderAgentLogs(job.agent_logs || []);

    // Render Glossary Table
    renderGlossary(job.glossary || []);

    // Render Audiobook (Sách nói) Studio & Download Bar audio links
    renderAudiobookStudio(job);
  }

  // =========================================================================
  // 4. AUDIOBOOK (SÁCH NÓI) STUDIO, VOICE PREVIEW & CHAPTER PLAYER
  // =========================================================================
  function formatClock(sec) {
    sec = Math.max(0, Math.round(Number(sec) || 0));
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    const pad = (n) => String(n).padStart(2, "0");
    return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
  }

  function getTtsVoicesForProvider(provider) {
    const list = (ttsCatalog.voices && ttsCatalog.voices[provider]) || [];
    if (list.length) return list;
    return provider === "google_tts"
      ? [{ id: "vi", name: "Tiếng Việt (Nữ · Chuẩn rõ ràng, ổn định 100%)" }]
      : [
          { id: "vi-VN-HoaiMyNeural", name: "Hoài My (Nữ · Tiếng Việt)" },
          { id: "vi-VN-NamMinhNeural", name: "Nam Minh (Nam · Tiếng Việt)" },
        ];
  }

  function populateTtsVoiceSelect(selectEl, provider, desiredVoice) {
    if (!selectEl) return;
    const items = getTtsVoicesForProvider(provider);
    selectEl.innerHTML = items
      .map((v) => `<option value="${escapeHtml(v.id)}">${escapeHtml(v.name)}</option>`)
      .join("");
    const ids = new Set(items.map((v) => v.id));
    if (desiredVoice && ids.has(desiredVoice)) {
      selectEl.value = desiredVoice;
    } else if (items.length) {
      selectEl.value = items[0].id;
    }
  }

  function populateCastingSelects(provider, castingOverride = null) {
    const items = getTtsVoicesForProvider(provider);
    const ids = new Set(items.map((v) => v.id));
    const catalogLoaded = Object.keys(ttsCatalog.voices || {}).length > 0;
    const roleLabelMap = new Map(
      (ttsCatalog.casting_roles || []).map((r) => [r.id, r.label])
    );

    AB_CAST_ROLES.forEach((role) => {
      const lblEl = document.querySelector(`[data-cast-label="${role.id}"]`);
      if (lblEl && roleLabelMap.has(role.id)) {
        lblEl.textContent = roleLabelMap.get(role.id);
      }
      const sel = el(`abCast_${role.id}`);
      if (!sel) return;
      const desired =
        castingOverride !== null && castingOverride !== undefined
          ? castingOverride[role.id] || ""
          : sel.value || abVoiceCasting[role.id] || "";
      sel.innerHTML =
        `<option value="">— Dùng giọng chính —</option>` +
        items
          .map((v) => `<option value="${escapeHtml(v.id)}">${escapeHtml(v.name)}</option>`)
          .join("");
      sel.value = desired && ids.has(desired) ? desired : "";
    });
    if (catalogLoaded) {
      abVoiceCasting = collectVoiceCasting();
    }
    updatePhase2Badge();
  }

  function collectVoiceCasting() {
    const out = {};
    AB_CAST_ROLES.forEach((role) => {
      const val = (el(`abCast_${role.id}`)?.value || "").trim();
      if (val) out[role.id] = val;
    });
    return out;
  }

  function updatePhase2Badge() {
    const badge = el("abPhase2Badge");
    if (!badge) return;
    const castCount = Object.keys(collectVoiceCasting()).length;
    const pronCount = Array.isArray(abPronDict) ? abPronDict.length : 0;
    const total = castCount + pronCount;
    badge.textContent = String(total);
    badge.classList.toggle("has-items", total > 0);
  }

  function renderPronDictList() {
    const box = el("abPronList");
    if (!box) return;
    if (!abPronDict.length) {
      box.innerHTML = `<div class="ab-pron-empty text-xs text-muted">Chưa có quy tắc phát âm nào.</div>`;
      updatePhase2Badge();
      return;
    }
    box.innerHTML = abPronDict
      .map(
        (item, idx) => `
          <div class="ab-pron-item">
            <div class="ab-pron-pair">
              <code class="ab-pron-term">${escapeHtml(item.term)}</code>
              <span class="ab-pron-arrow">→</span>
              <span class="ab-pron-spoken">${escapeHtml(item.spoken)}</span>
            </div>
            <button type="button" class="btn-icon-ghost ab-pron-del" data-pron-idx="${idx}" title="Xóa quy tắc phát âm">✕</button>
          </div>
        `
      )
      .join("");

    box.querySelectorAll(".ab-pron-del").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-pron-idx"));
        abPronDict = abPronDict.filter((_, i) => i !== idx);
        renderPronDictList();
        if (el("abPrefsStatus")) el("abPrefsStatus").textContent = "Chưa lưu thay đổi";
      });
    });
    updatePhase2Badge();
  }

  function addPronDictTerm() {
    const termInput = el("abPronTermInput");
    const spokenInput = el("abPronSpokenInput");
    const term = (termInput?.value || "").trim();
    const spoken = (spokenInput?.value || "").trim();
    if (!term || !spoken) {
      showToast("Vui lòng nhập đủ Từ gốc và Cách đọc.", "warning");
      return;
    }
    const existingIdx = abPronDict.findIndex(
      (x) => String(x.term || "").toLowerCase() === term.toLowerCase()
    );
    if (existingIdx >= 0) {
      abPronDict[existingIdx] = { term, spoken };
    } else {
      abPronDict.push({ term, spoken });
    }
    if (termInput) termInput.value = "";
    if (spokenInput) spokenInput.value = "";
    termInput?.focus();
    renderPronDictList();
    if (el("abPrefsStatus")) el("abPrefsStatus").textContent = "Chưa lưu thay đổi";
  }

  async function loadAudiobookPrefsForJob(jobId) {
    if (!jobId) return;
    abPrefsLoadedForJobId = jobId;
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/audiobook/prefs`);
      if (!res.ok) return;
      const data = await res.json();
      if (jobId !== activeJobId) return; // guard stale response
      if (data && data.ok) {
        abVoiceCasting = data.voice_casting && typeof data.voice_casting === "object" ? data.voice_casting : {};
        abPronDict = Array.isArray(data.pronunciation_dict)
          ? data.pronunciation_dict
              .filter((r) => r && r.term && r.spoken)
              .map((r) => ({ term: String(r.term), spoken: String(r.spoken) }))
          : [];
        const prov = el("abProviderSelect")?.value || appSettings.tts_provider || "edge";
        populateCastingSelects(prov, abVoiceCasting);
        renderPronDictList();
        if (el("abPrefsStatus")) {
          const count = Object.keys(abVoiceCasting).length + abPronDict.length;
          el("abPrefsStatus").textContent =
            count > 0 ? `Đã tải ${count} cấu hình của sách này` : "Tự động áp dụng khi thu âm chương mới";
        }
      }
    } catch (err) {
      console.debug("Could not load audiobook prefs:", err);
    }
  }

  async function saveAudiobookPrefsForJob() {
    if (!activeJobId) {
      showToast("Chưa chọn dự án sách nào.", "warning");
      return;
    }
    const btn = el("btnAbSavePrefs");
    const origText = btn ? btn.textContent : "";
    if (btn) {
      btn.disabled = true;
      btn.textContent = "⏳ Đang lưu...";
    }
    const voiceCasting = collectVoiceCasting();
    const pronDict = abPronDict.map((r) => ({ term: r.term, spoken: r.spoken }));
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(activeJobId)}/audiobook/prefs`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          voice_casting: voiceCasting,
          pronunciation_dict: pronDict,
        }),
      });
      const data = await readJsonSafe(res);
      if (!res.ok || !data.ok) {
        throw new Error(detailText(data) || "Không thể lưu cấu hình Đa giọng & Phát âm.");
      }
      abVoiceCasting = data.voice_casting || voiceCasting;
      abPronDict = Array.isArray(data.pronunciation_dict) ? data.pronunciation_dict : pronDict;
      renderPronDictList();
      if (el("abPrefsStatus")) el("abPrefsStatus").textContent = "✅ Đã lưu cho sách này";
      showToast("💾 Đã lưu Đa giọng đọc & Từ điển phát âm!", "success");
    } catch (err) {
      showToast(err.message || "Lỗi khi lưu cấu hình sách nói", "error");
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = origText || "💾 Lưu Đa giọng & Phát âm";
      }
    }
  }

  async function loadTtsCatalog() {
    try {
      const res = await fetch("/api/audiobook/voices");
      if (res.ok) {
        const data = await res.json();
        if (data.ok) {
          ttsCatalog = {
            providers: data.providers || {},
            voices: data.voices || {},
            cloned_voices: Array.isArray(data.cloned_voices) ? data.cloned_voices : [],
            local_clone_engine: data.local_clone_engine || {},
            provider_ready: data.provider_ready || {},
            casting_roles: Array.isArray(data.casting_roles) ? data.casting_roles : [],
            ffmpeg_available: !!data.ffmpeg_available,
          };
        }
      }
    } catch (err) {
      console.warn("Could not load TTS voice catalog:", err);
    }
    const prov = appSettings.tts_provider || "edge";
    const studioProv = el("abProviderSelect")?.value || prov;
    populateTtsVoiceSelect(el("settingTtsVoiceSelect"), prov, appSettings.tts_voice);
    populateTtsVoiceSelect(el("abVoiceSelect"), studioProv, appSettings.tts_voice);
    populateCastingSelects(studioProv, abVoiceCasting);
    updateAbProviderDesc(studioProv);
    renderVoiceClonesList();
  }

  function renderVoiceClonesList() {
    const list = Array.isArray(ttsCatalog.cloned_voices) ? ttsCatalog.cloned_voices : [];
    const badge = el("abVcCountBadge");
    if (badge) badge.textContent = String(list.length);

    const eng = ttsCatalog.local_clone_engine || {};
    const statusBadge = el("vcEngineStatusBadge");
    if (statusBadge) {
      if (eng.installed === false) {
        statusBadge.textContent = "Chưa cài engine";
      } else if (eng.loaded) {
        statusBadge.textContent = `Sẵn sàng · 48kHz (${eng.threads || 4} CPU)`;
      } else {
        statusBadge.textContent = `ONNX 48kHz · 0-Key (${eng.threads || 4} CPU)`;
      }
    }

    const container = el("vcListContainer");
    if (!container) return;
    if (!list.length) {
      container.innerHTML =
        '<div class="text-xs text-muted">Chưa có giọng clone nào. Hãy tải 1 đoạn ghi âm sạch 5–15 giây ở trên để tạo giọng đọc riêng của bạn!</div>';
      return;
    }

    const genderLabel = { female: "Nữ", male: "Nam", neutral: "Trung tính", unknown: "Tùy chỉnh" };
    container.innerHTML = list
      .map((vc) => {
        const vid = escapeHtml(vc.id);
        const vname = escapeHtml(vc.name || vc.id);
        const dur = Number(vc.duration_sec || 0).toFixed(1);
        const g = genderLabel[vc.gender] || "Tùy chỉnh";
        const sampleUrl = escapeHtml(vc.sample_url || `/api/audiobook/voice-clones/${encodeURIComponent(vc.id)}/sample`);
        return `
          <div class="vc-item-row" data-vc-id="${vid}">
            <div class="vc-item-info">
              <strong>🎙️ ${vname}</strong>
              <span class="badge-pill">${dur}s · ${g}</span>
            </div>
            <div class="vc-item-actions">
              <button type="button" class="btn btn-ghost-sm" data-vc-sample="${sampleUrl}" data-vc-name="${vname}" title="Nghe lại file ghi âm gốc đã tải lên">▶ Mẫu gốc</button>
              <button type="button" class="btn btn-secondary btn-sm" data-vc-preview="${vid}" data-vc-name="${vname}" title="AI mô phỏng giọng này đọc thử 1 câu tiếng Việt (lần đầu server sẽ tải model ~30–60s)">🗣️ AI đọc thử</button>
              <button type="button" class="btn btn-primary btn-sm" data-vc-use="${vid}" data-vc-name="${vname}" title="Chọn giọng này làm giọng đọc sách nói">✓ Dùng đọc sách</button>
              <button type="button" class="btn btn-danger-sm" data-vc-del="${vid}" data-vc-name="${vname}" title="Xóa giọng clone này">🗑</button>
            </div>
          </div>
        `;
      })
      .join("");

    container.querySelectorAll("[data-vc-sample]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const url = btn.getAttribute("data-vc-sample");
        const vname = btn.getAttribute("data-vc-name") || "Giọng mẫu";
        const audioEl = el("abPreviewAudio");
        const row = el("abPreviewPlayerRow");
        const lbl = el("abPreviewLabel");
        if (audioEl && url) {
          if (row) row.classList.remove("hidden");
          if (lbl) lbl.textContent = `🎧 File ghi âm gốc: ${vname}`;
          audioEl.src = url;
          audioEl.play().catch(() => {});
        }
      });
    });

    container.querySelectorAll("[data-vc-preview]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const vid = btn.getAttribute("data-vc-preview");
        const vname = btn.getAttribute("data-vc-name") || vid;
        const orig = btn.textContent;
        btn.disabled = true;
        btn.textContent = "⏳ Đang mô phỏng...";
        showToast(`🎙️ AI đang mô phỏng giọng "${vname}" (lần đầu tiên sẽ tải model ~30–60s)...`, "info");
        try {
          const res = await fetch(`/api/audiobook/voice-clones/${encodeURIComponent(vid)}/preview`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ rate: Number(el("abRateRange")?.value || 0.95) }),
          });
          if (!res.ok) {
            const errData = await readJsonSafe(res);
            throw new Error(detailText(errData) || `Lỗi HTTP ${res.status}`);
          }
          const blob = await res.blob();
          const objUrl = URL.createObjectURL(blob);
          const audioEl = el("abPreviewAudio");
          const row = el("abPreviewPlayerRow");
          const lbl = el("abPreviewLabel");
          if (audioEl) {
            if (row) row.classList.remove("hidden");
            if (lbl) lbl.textContent = `🗣️ AI đọc thử bằng giọng "${vname}":`;
            audioEl.src = objUrl;
            audioEl.play().catch(() => {});
          }
          showToast(`✅ Đã tạo mẫu đọc thử bằng giọng "${vname}"!`, "success");
        } catch (err) {
          showToast(err.message || "Không thể tạo mẫu đọc thử giọng clone.", "error");
        } finally {
          btn.disabled = false;
          btn.textContent = orig;
        }
      });
    });

    container.querySelectorAll("[data-vc-use]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const vid = btn.getAttribute("data-vc-use");
        const vname = btn.getAttribute("data-vc-name") || vid;
        const provSel = el("abProviderSelect");
        if (provSel) {
          provSel.value = "vieneu_local";
          provSel.dataset.userTouched = "1";
        }
        populateTtsVoiceSelect(el("abVoiceSelect"), "vieneu_local", vid);
        populateCastingSelects("vieneu_local", collectVoiceCasting());
        updateAbProviderDesc("vieneu_local");
        if (el("abVoiceSelect")) el("abVoiceSelect").value = vid;
        if (el("abCustomVoiceInput")) el("abCustomVoiceInput").value = "";
        showToast(`✅ Đã chọn giọng "${vname}" — bấm "⚡ Tạo Chương 1" để nghe thử trên sách thật!`, "success");
      });
    });

    container.querySelectorAll("[data-vc-del]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const vid = btn.getAttribute("data-vc-del");
        const vname = btn.getAttribute("data-vc-name") || vid;
        if (!window.confirm(`Xóa giọng clone "${vname}" khỏi Kho Giọng Riêng?`)) return;
        try {
          const res = await fetch(`/api/audiobook/voice-clones/${encodeURIComponent(vid)}`, { method: "DELETE" });
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          await loadTtsCatalog();
          showToast(`Đã xóa giọng "${vname}".`, "info");
        } catch (err) {
          showToast("Không thể xóa giọng clone.", "error");
        }
      });
    });
  }

  async function uploadNewVoiceClone() {
    const fileInp = el("vcFileInput");
    const nameInp = el("vcNameInput");
    const genderSel = el("vcGenderSelect");
    const denoiseChk = el("vcDenoiseCheckbox");
    const btn = el("btnVcUpload");

    const file = fileInp?.files?.[0];
    const name = (nameInp?.value || "").trim();
    if (!name) {
      showToast("Vui lòng nhập tên giọng (VD: Giọng TVC - Anh Minh).", "warning");
      nameInp?.focus();
      return;
    }
    if (!file) {
      showToast("Vui lòng chọn file ghi âm mẫu (.WAV, .MP3, .M4A dài 5–15 giây).", "warning");
      fileInp?.click();
      return;
    }

    const orig = btn ? btn.textContent : "";
    if (btn) {
      btn.disabled = true;
      btn.textContent = "⏳ Đang xử lý...";
    }
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("name", name);
      fd.append("gender", genderSel?.value || "unknown");
      fd.append("denoise", denoiseChk?.checked ? "true" : "false");

      const res = await fetch("/api/audiobook/voice-clones", { method: "POST", body: fd });
      const data = await readJsonSafe(res);
      if (!res.ok || !data.ok) {
        throw new Error(detailText(data) || `Lỗi tải giọng mẫu (HTTP ${res.status})`);
      }
      if (nameInp) nameInp.value = "";
      if (fileInp) fileInp.value = "";
      await loadTtsCatalog();

      const newVoice = data.voice;
      if (newVoice && newVoice.id) {
        const provSel = el("abProviderSelect");
        if (provSel) {
          provSel.value = "vieneu_local";
          provSel.dataset.userTouched = "1";
        }
        populateTtsVoiceSelect(el("abVoiceSelect"), "vieneu_local", newVoice.id);
        populateCastingSelects("vieneu_local", collectVoiceCasting());
        updateAbProviderDesc("vieneu_local");
        if (el("abVoiceSelect")) el("abVoiceSelect").value = newVoice.id;
      }
      showToast(`🎙️ Đã lưu giọng clone "${name}"! Bấm "🗣️ AI đọc thử" hoặc "⚡ Tạo Chương 1" ngay.`, "success");
    } catch (err) {
      showToast(err.message || "Không thể lưu giọng clone.", "error");
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = orig || "⬆ Lưu Giọng Clone";
      }
    }
  }

  function updateAbProviderDesc(provider) {
    const descEl = el("abProviderDesc");
    if (!descEl) return;
    const info = ttsCatalog.providers && ttsCatalog.providers[provider];
    const readyMap = ttsCatalog.provider_ready || {};
    const isReady = readyMap[provider] !== false;
    const readyHint = isReady
      ? "✅ Sẵn sàng sử dụng ngay."
      : provider === "gemini"
      ? "⚠️ Chưa có Google Gemini API Key (đặt BTH_GEMINI_API_KEY trên server hoặc nhập ở Cài đặt; hoặc dùng Edge TTS miễn phí bên cạnh)."
      : "⚠️ Nguồn này chưa có TTS API Key riêng (chọn Edge TTS miễn phí để dùng ngay).";
    const ffmpegHint = ttsCatalog.ffmpeg_available
      ? "Xuất đủ MP3 gộp, M4B có mục lục chương & ZIP từng chương."
      : "Xuất MP3 gộp & ZIP từng chương.";
    descEl.textContent = info
      ? `${readyHint} ${info.description} ${ffmpegHint}`
      : `${readyHint} ${ffmpegHint}`;
  }

  async function previewTtsVoice(params, btnEl, target = "studio") {
    const audioEl = target === "modal" ? el("ttsPreviewAudio") : (el("abPreviewAudio") || el("ttsPreviewAudio"));
    if (!audioEl) return;
    const origText = btnEl ? btnEl.textContent : "";
    if (btnEl) {
      btnEl.disabled = true;
      btnEl.textContent = "⏳ Đang tạo mẫu...";
    }
    try {
      const res = await fetch("/api/audiobook/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(params),
      });
      if (!res.ok) {
        const errData = await readJsonSafe(res);
        throw new Error(detailText(errData) || "Không thể tạo mẫu giọng đọc.");
      }
      const blob = await res.blob();
      if (abPreviewBlobUrl) URL.revokeObjectURL(abPreviewBlobUrl);
      abPreviewBlobUrl = URL.createObjectURL(blob);
      audioEl.src = abPreviewBlobUrl;
      if (target === "modal") {
        audioEl.classList.remove("hidden");
      } else {
        el("abPreviewPlayerRow")?.classList.remove("hidden");
        if (el("abPreviewLabel")) {
          el("abPreviewLabel").textContent = `🔊 Mẫu giọng (${params.provider || "edge"} · ${params.voice || ""}):`;
        }
      }
      try {
        await audioEl.play();
        showToast(`Đang phát mẫu giọng: ${params.voice || params.provider}`, "success");
      } catch (_playErr) {
        showToast("Đã tạo xong mẫu giọng — bấm nút ▶ trên trình phát bên dưới để nghe!", "info");
      }
    } catch (err) {
      showToast(err.message || "Lỗi nghe thử giọng đọc", "error");
    } finally {
      if (btnEl) {
        btnEl.disabled = false;
        btnEl.textContent = origText;
      }
    }
  }

  function playAudiobookChapter(job, chapterIdx, autoPlay = true, seekToSec = null) {
    const ab = job && job.audiobook;
    const allChapters = (ab && ab.chapters) || [];
    const readyChapters = allChapters.filter((c) => c.status === "ready" || c.filename);
    const ch =
      readyChapters.find((c) => Number(c.index) === Number(chapterIdx)) ||
      readyChapters[0];
    if (!ch) return;

    abPlayingJobId = job.id;
    abPlayingChapterIdx = Number(ch.index);

    const audioEl = el("abAudioElement");
    if (audioEl) {
      const baseUrl = ch.url || `/api/audio/${encodeURIComponent(job.id)}/chapter/${ch.index}`;
      // Key cache-busting per chapter (ch.built_at || ch.filename) so finishing later chapters NEVER resets playback!
      const cacheVer = encodeURIComponent(String(ch.built_at || ch.filename || ab.voice || ""));
      const targetUrl = cacheVer ? `${baseUrl}?v=${cacheVer}` : baseUrl;
      if (audioEl.getAttribute("data-src-url") !== targetUrl) {
        audioEl.src = targetUrl;
        audioEl.setAttribute("data-src-url", targetUrl);
      }
      const spd = Number(el("abPlaybackSpeedSelect")?.value || 1);
      audioEl.playbackRate = spd;
      if (window.BTHAudiobookPlayer) {
        window.BTHAudiobookPlayer.onChapterLoaded(job, ch, seekToSec);
      }
      if (autoPlay) {
        audioEl.play().catch(() => {});
      }
    }

    if (el("abNowPlayingTitle")) {
      el("abNowPlayingTitle").textContent = `Chương ${ch.index}: ${ch.title}`;
    }

    document.querySelectorAll("#abChapterList .ab-chapter-item").forEach((btn) => {
      btn.classList.toggle("is-playing", Number(btn.getAttribute("data-ch-idx")) === Number(ch.index));
    });
  }

  function renderAudiobookStudio(job) {
    if (job && job.id && abPrefsLoadedForJobId !== job.id) {
      loadAudiobookPrefsForJob(job.id);
    }
    const ab = job && job.audiobook;
    const abStatus = (ab && ab.status) || "";
    const abRunning = ["queued", "extracting", "synthesizing", "packaging"].includes(abStatus);
    const chapters = (ab && Array.isArray(ab.chapters)) ? ab.chapters : [];
    const readyChapters = chapters.filter((c) => c.status === "ready" || c.filename);
    const abOutputs = (ab && ab.outputs) || {};

    // Download Bar quick audio buttons
    const mp3Url = abOutputs.mp3 || (job.outputs && job.outputs.audiobook_mp3);
    const m4bUrl = abOutputs.m4b || (job.outputs && job.outputs.audiobook_m4b);
    const zipUrl = abOutputs.chapters_zip || (job.outputs && job.outputs.audiobook_zip);

    const btnDlMp3 = el("btnDownloadAudioMp3");
    const btnDlM4b = el("btnDownloadAudioM4b");
    const btnDlZip = el("btnDownloadAudioZip");
    if (btnDlMp3) {
      if (mp3Url) { btnDlMp3.href = mp3Url; btnDlMp3.classList.remove("hidden"); }
      else btnDlMp3.classList.add("hidden");
    }
    if (btnDlM4b) {
      if (m4bUrl) { btnDlM4b.href = m4bUrl; btnDlM4b.classList.remove("hidden"); }
      else btnDlM4b.classList.add("hidden");
    }
    if (btnDlZip) {
      if (zipUrl) { btnDlZip.href = zipUrl; btnDlZip.classList.remove("hidden"); }
      else btnDlZip.classList.add("hidden");
    }

    // Tab badge
    const badge = el("audiobookTabBadge");
    if (badge) {
      if (abRunning) badge.textContent = `${Math.round(Number(ab.progress || 0))}%`;
      else if (abStatus === "completed") badge.textContent = `${readyChapters.length} ch`;
      else if (abStatus === "partial") badge.textContent = `${readyChapters.length}/${chapters.length} ch`;
      else if (abStatus === "failed") badge.textContent = "Lỗi";
      else badge.textContent = "--";
    }

    // Start / Test Ch1 / Cancel buttons
    const btnStart = el("btnAbStart");
    const btnTestCh1 = el("btnAbTestCh1");
    const btnCancel = el("btnAbCancel");
    if (btnCancel) btnCancel.classList.toggle("hidden", !abRunning);
    if (btnTestCh1) {
      btnTestCh1.disabled = abRunning || job.status !== "completed";
    }
    if (btnStart) {
      btnStart.disabled = abRunning || job.status !== "completed";
      btnStart.textContent =
        abStatus === "partial"
          ? `▶ Tạo tiếp ${(ab.remaining_chapters || []).length || ""} chương còn lại`
          : abStatus === "completed"
          ? "🔄 Tạo lại Sách nói (Giọng mới)"
          : abStatus === "interrupted" || abStatus === "cancelled" || abStatus === "failed"
          ? "▶ Tiếp tục / Tạo lại Sách nói"
          : "🎧 Tạo Toàn Bộ Sách Nói";
    }

    // Progress card
    const progCard = el("abProgressCard");
    if (progCard) {
      const showProg = Boolean(ab && (abRunning || abStatus === "failed" || abStatus === "cancelled" || abStatus === "interrupted" || abStatus === "completed" || abStatus === "partial"));
      progCard.classList.toggle("hidden", !showProg);
      if (showProg) {
        const stBadge = el("abStatusBadge");
        if (stBadge) {
          const stMap = {
            queued: { t: "Đang xếp hàng", c: "status-running" },
            extracting: { t: "Chuẩn bị kịch bản", c: "status-running" },
            synthesizing: { t: "Đang thu âm", c: "status-running" },
            packaging: { t: "Đóng gói MP3/M4B", c: "status-running" },
            partial: { t: "Đã xong thử nghiệm", c: "status-completed" },
            completed: { t: "Hoàn tất", c: "status-completed" },
            failed: { t: "Thất bại", c: "status-failed" },
            cancelled: { t: "Đã dừng", c: "status-cancelled" },
            interrupted: { t: "Bị gián đoạn", c: "status-cancelled" },
          };
          const meta = stMap[abStatus] || { t: abStatus, c: "status-running" };
          stBadge.textContent = meta.t;
          stBadge.className = `job-status-badge ${meta.c}`;
        }
        if (el("abStatusMessage")) el("abStatusMessage").textContent = ab.message || ab.error || "";
        const pct = Math.min(100, Math.max(0, Number(ab.progress || 0)));
        if (el("abPercentText")) el("abPercentText").textContent = `${pct.toFixed(0)}%`;
        if (el("abProgressFill")) el("abProgressFill").style.width = `${pct}%`;
        if (el("abChunksText")) {
          el("abChunksText").textContent = ab.total_chunks
            ? `(${ab.done_chunks || 0}/${ab.total_chunks} nhịp · ${ab.chapters_done || 0}/${ab.total_chapters || 0} chương)`
            : "";
        }
        if (el("abEtaText")) {
          el("abEtaText").textContent = abRunning && ab.eta_seconds ? `· ETA ${formatEta(ab.eta_seconds)}` : "";
        }
      }
    }

    // Built-in Player, Listener Delivery Banner & Progressive Playlist
    const deliveryBar = el("abDeliveryBar");
    const playerCard = el("abPlayerCard");
    const emptyState = el("abEmptyState");
    const hasPlayable = readyChapters.length > 0;
    if (deliveryBar) {
      deliveryBar.classList.toggle("hidden", !hasPlayable);
      if (hasPlayable && el("btnAbOpenFonos")) {
        el("btnAbOpenFonos").href = `/listen/${encodeURIComponent(job.id)}`;
      }
    }
    if (playerCard) playerCard.classList.toggle("hidden", !hasPlayable);
    if (emptyState) emptyState.classList.toggle("hidden", hasPlayable || abRunning);

    if (hasPlayable) {
      if (el("abTotalDurationBadge")) {
        el("abTotalDurationBadge").textContent = `Tổng: ${formatClock(ab.total_duration_sec || 0)}`;
      }
      if (el("abVoiceUsedText")) {
        const moodLbl = ab.narration_mood ? ` · ${ab.narration_mood}` : "";
        el("abVoiceUsedText").textContent = `${ab.provider || "edge"} · ${ab.voice || ""} · ${ab.rate || 0.95}x${moodLbl}`;
      }
      if (el("abChaptersCount")) el("abChaptersCount").textContent = `${readyChapters.length}/${chapters.length}`;

      const lkMp3 = el("abLinkMp3");
      const lkM4b = el("abLinkM4b");
      const lkZip = el("abLinkZip");
      if (lkMp3) {
        if (mp3Url) { lkMp3.href = mp3Url; lkMp3.classList.remove("hidden"); }
        else lkMp3.classList.add("hidden");
      }
      if (lkM4b) {
        if (m4bUrl) { lkM4b.href = m4bUrl; lkM4b.classList.remove("hidden"); }
        else lkM4b.classList.add("hidden");
      }
      if (lkZip) {
        if (zipUrl) { lkZip.href = zipUrl; lkZip.classList.remove("hidden"); }
        else lkZip.classList.add("hidden");
      }

      const completedSet = window.BTHAudiobookPlayer ? window.BTHAudiobookPlayer.getCompletedSet(job.id) : new Set();
      const sig = `${job.id}|${ab.voice}|${chapters.map((c) => `${c.index}:${c.status || "ready"}:${c.duration_sec}:${c.built_at || c.filename}`).join(",")}`;
      if (sig !== abRenderedSig) {
        abRenderedSig = sig;
        const listEl = el("abChapterList");
        if (listEl) {
          listEl.innerHTML = chapters
            .map((c) => {
              const isReady = c.status === "ready" || Boolean(c.filename);
              const isSynth = c.status === "synthesizing";
              const isDonePlayed = completedSet.has(Number(c.index));
              const isCur = abPlayingJobId === job.id && abPlayingChapterIdx === Number(c.index);
              const statusTag = isSynth
                ? "⏳ Đang thu..."
                : !isReady
                ? `○ ~${formatClock(c.est_duration_sec || 0)}`
                : `${isDonePlayed ? "✓ " : ""}${formatClock(c.duration_sec || 0)}`;
              return `
                <button type="button" class="ab-chapter-item${isCur ? " is-playing" : ""}${!isReady ? " is-pending" : ""}${isSynth ? " is-synthesizing" : ""}${isDonePlayed ? " is-completed-played" : ""}" data-ch-idx="${c.index}" data-ready="${isReady ? "1" : "0"}">
                  <span class="ab-chapter-left">
                    <span class="ab-chapter-num">${String(c.index).padStart(2, "0")}</span>
                    <span class="ab-chapter-title" title="${escapeHtml(c.title)}">${escapeHtml(c.title)}</span>
                  </span>
                  <span class="ab-chapter-dur">${statusTag}</span>
                </button>
              `;
            })
            .join("");

          listEl.querySelectorAll(".ab-chapter-item").forEach((btn) => {
            btn.addEventListener("click", () => {
              const curJob = jobsList.find((j) => j.id === activeJobId);
              if (!curJob) return;
              const idx = Number(btn.getAttribute("data-ch-idx"));
              if (btn.getAttribute("data-ready") === "1") {
                playAudiobookChapter(curJob, idx, true);
              } else {
                startAudiobookForActiveJob({ chapter_indices: [idx], resume: true });
              }
            });
          });
        }

        const audioEl = el("abAudioElement");
        const savedCh = window.BTHAudiobookPlayer ? window.BTHAudiobookPlayer.getSavedChapter(job.id) : 0;
        const desiredCh =
          abPlayingJobId === job.id && abPlayingChapterIdx > 0
            ? abPlayingChapterIdx
            : readyChapters.some((c) => Number(c.index) === savedCh)
            ? savedCh
            : readyChapters[0].index;
        const wasPlaying = audioEl && !audioEl.paused;
        if (abPlayingJobId !== job.id || !wasPlaying) {
          playAudiobookChapter(job, desiredCh, false);
        }
      }
    }
  }

  function collectAudiobookConfig(extraOpts = {}) {
    const provider = el("abProviderSelect")?.value || appSettings.tts_provider || "edge";
    const customVoice = (el("abCustomVoiceInput")?.value || "").trim();
    const voice = customVoice || el("abVoiceSelect")?.value || appSettings.tts_voice || "vi-VN-HoaiMyNeural";
    const rate = Number(el("abRateRange")?.value || appSettings.tts_rate || 0.95);
    const narrationMood = el("abMoodSelect")?.value || appSettings.tts_narration_mood || "storytelling";
    const pacing = el("abPacingSelect")?.value || appSettings.tts_pacing || "standard";
    const mastering = el("abMasteringSelect")?.value || appSettings.tts_mastering || "studio";
    const chapterChime = el("abChapterChimeCheckbox") ? !!el("abChapterChimeCheckbox").checked : true;
    const introOutro = !!el("abIntroOutroCheckbox")?.checked;
    const cleanScript = el("abCleanScriptCheckbox") ? !!el("abCleanScriptCheckbox").checked : true;
    const stripCitations = !!el("abStripCitationsCheckbox")?.checked;
    const stripEnglishGloss = !!el("abStripEnGlossCheckbox")?.checked;
    const voiceCasting = collectVoiceCasting();
    const pronDict = abPronDict
      .filter((r) => r && r.term && r.spoken)
      .map((r) => ({ term: r.term, spoken: r.spoken }));

    const cfg = {
      provider,
      voice,
      rate,
      narration_mood: narrationMood,
      pacing,
      mastering,
      chapter_chime: chapterChime,
      intro_outro: introOutro,
      clean_script: cleanScript,
      strip_citations: stripCitations,
      strip_english_gloss: stripEnglishGloss,
      resume: extraOpts.resume !== false,
      ...(extraOpts.chapter_indices ? { chapter_indices: extraOpts.chapter_indices } : {}),
    };
    if (Object.keys(voiceCasting).length > 0) {
      cfg.voice_casting = voiceCasting;
    }
    if (pronDict.length > 0) {
      cfg.pronunciation_dict = pronDict;
    }
    return cfg;
  }

  async function startAudiobookForActiveJob(extraOpts = {}) {
    if (!activeJobId) return;
    const cfg = collectAudiobookConfig(extraOpts);

    const btn = el("btnAbStart");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "⏳ Đang khởi chạy...";
    }
    el("abProgressCard")?.classList.remove("hidden");
    el("abEmptyState")?.classList.add("hidden");
    if (el("abStatusMessage")) el("abStatusMessage").textContent = "Đang gửi lệnh thu âm sách nói tới máy chủ...";
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(activeJobId)}/audiobook`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(cfg),
      });
      const data = await readJsonSafe(res);
      if (!res.ok || !data.ok) {
        throw new Error(detailText(data) || "Không thể bắt đầu tạo sách nói.");
      }
      abRenderedSig = "";
      const scopeLabel = extraOpts.chapter_indices ? `Chương ${extraOpts.chapter_indices.join(", ")}` : "toàn bộ sách";
      showToast(`Đã khởi chạy thu âm ${scopeLabel} (${cfg.provider} · ${cfg.voice})!`, "success");
      await fetchJobsList();
    } catch (err) {
      showToast(err.message || "Lỗi khi tạo sách nói", "error");
      if (btn) {
        btn.disabled = false;
        btn.textContent = "🎧 Tạo Toàn Bộ Sách Nói";
      }
    }
  }

  async function cancelAudiobookForActiveJob() {
    if (!activeJobId) return;
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(activeJobId)}/audiobook/cancel`, {
        method: "POST",
      });
      if (res.ok) {
        showToast("Đã gửi lệnh dừng tạo sách nói.", "warning");
        await fetchJobsList();
      }
    } catch (err) {
      showToast("Không thể dừng tạo sách nói: " + err.message, "error");
    }
  }

  function renderLivePreviews(previews) {
    const stream = el("livePreviewList");
    if (!stream) return;

    // Do not overwrite DOM if user is currently editing a segment inline
    if (stream.querySelector(".inline-edit-area")) {
      return;
    }

    if (!previews || previews.length === 0) {
      stream.innerHTML = `
        <div class="preview-empty-hint">
          Đang chờ những đoạn văn đầu tiên từ Agent 3 (Dịch thuật) &amp; Agent 4 (Biên tập)...
        </div>
      `;
      renderedPreviewCount = 0;
      return;
    }

    if (previews.length !== renderedPreviewCount) {
      renderedPreviewCount = previews.length;
      stream.innerHTML = previews
        .map((p, i) => {
          const segIndex = p.index || i + 1;
          const untranslated = normSeg(p.src).length > 3 && normSeg(p.src) === normSeg(p.dst);
          const warnBadge = untranslated
            ? `<span class="preview-untranslated-badge" title="Bản dịch giống hệt bản gốc">⚠ chưa dịch</span>`
            : "";
          const editedHtml =
            p.was_edited && p.draft
              ? `
                <div class="preview-editor-badge">✨ Agent 4 đã chuốt văn phong (${escapeHtml(
                  p.editor_model || "Editor"
                )})</div>
                <div class="preview-dst-text">${escapeHtml(p.dst)}</div>
                <div class="preview-draft-box">
                  <strong>Bản dịch thô (Agent 3):</strong> ${escapeHtml(p.draft)}
                </div>
              `
              : `<div class="preview-dst-text">${escapeHtml(p.dst)}</div>`;

          return `
          <div class="preview-pair-card${untranslated ? " is-untranslated" : ""}" data-preview-idx="${i}" data-seg-index="${segIndex}">
            <div class="preview-col-source">
              <div class="preview-top-bar">
                <span class="preview-chunk-badge">#Đoạn ${segIndex} · Gốc</span>
              </div>
              <div class="preview-src-text">${escapeHtml(p.src)}</div>
            </div>
            <div class="preview-col-target">
              <div class="preview-top-bar">
                <span class="preview-chunk-badge">#Đoạn ${segIndex} · Xuất bản</span>
                ${warnBadge}
                <div class="preview-card-actions">
                  <button type="button" class="btn-xs btn-inline-edit" data-preview-idx="${i}" title="Sửa trực tiếp đoạn dịch này">✏️ Sửa tay</button>
                  <button type="button" class="btn-xs btn-repolish-seg" data-preview-idx="${i}" title="Yêu cầu Agent 4 (Tổng Biên Tập) chuốt lại đoạn văn này">✨ Agent 4 chuốt lại</button>
                </div>
              </div>
              <div class="preview-target-body">
                ${editedHtml}
              </div>
            </div>
          </div>
        `;
        })
        .join("");

      bindPreviewCardActions(stream, previews);

      if (el("autoScrollPreviewCheckbox")?.checked) {
        stream.scrollTop = stream.scrollHeight;
      }
    }
  }

  function bindPreviewCardActions(stream, previews) {
    stream.querySelectorAll(".btn-inline-edit").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-preview-idx"));
        const p = previews[idx];
        const card = btn.closest(".preview-pair-card");
        const body = card?.querySelector(".preview-target-body");
        if (!p || !body) return;

        body.innerHTML = `
          <textarea class="inline-edit-area">${escapeHtml(p.dst || "")}</textarea>
          <div class="inline-edit-btns">
            <button type="button" class="btn btn-ghost-sm btn-cancel-inline">Hủy</button>
            <button type="button" class="btn btn-primary btn-sm btn-save-inline">💾 Lưu vào bản xuất bản</button>
          </div>
        `;
        const area = body.querySelector(".inline-edit-area");
        area?.focus();

        body.querySelector(".btn-cancel-inline")?.addEventListener("click", () => {
          renderedPreviewCount = -1;
          renderLivePreviews(previews);
        });

        body.querySelector(".btn-save-inline")?.addEventListener("click", async () => {
          const newDst = (area?.value || "").trim();
          if (!newDst || !activeJobId) return;
          try {
            const res = await fetch(`/api/jobs/${encodeURIComponent(activeJobId)}/previews/update`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                index: p.index || idx + 1,
                src: p.src,
                dst: newDst,
              }),
            });
            const data = await res.json();
            if (!res.ok || !data.ok) throw new Error(data.detail || "Không thể lưu bản sửa.");
            p.dst = newDst;
            p.was_edited = true;
            p.editor_model = "Sửa thủ công (Inline Edit)";
            renderedPreviewCount = -1;
            renderLivePreviews(previews);
            showToast(
              "Đã lưu đoạn sửa vào Bộ nhớ đệm! Bạn có thể bấm 'Đóng gói lại file (Agent 5)' khi hoàn tất.",
              "success"
            );
          } catch (err) {
            showToast(err.message || "Lỗi khi lưu đoạn sửa", "error");
          }
        });
      });
    });

    stream.querySelectorAll(".btn-repolish-seg").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const idx = Number(btn.getAttribute("data-preview-idx"));
        const p = previews[idx];
        if (!p || !activeJobId) return;
        const origText = btn.textContent;
        btn.disabled = true;
        btn.textContent = "⏳ Agent 4 đang chuốt...";
        try {
          const res = await fetch(`/api/jobs/${encodeURIComponent(activeJobId)}/previews/repolish`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              index: p.index || idx + 1,
              src: p.src,
              draft: p.dst || p.draft || "",
            }),
          });
          const data = await res.json();
          if (!res.ok || !data.ok) throw new Error(data.detail || "Agent 4 không thể chuốt lại đoạn này.");
          p.draft = p.draft || p.dst;
          p.dst = data.polished;
          p.was_edited = true;
          p.editor_model = data.preview?.editor_model || "Agent 4 · Critic";
          renderedPreviewCount = -1;
          renderLivePreviews(previews);
          showToast(`Agent 4 đã chuốt lại đoạn #${p.index || idx + 1}!`, "success");
        } catch (err) {
          showToast(err.message || "Lỗi khi gọi Agent 4", "error");
          btn.disabled = false;
          btn.textContent = origText;
        }
      });
    });
  }

  function renderAgentLogs(logs) {
    const badge = el("agentLogsCountBadge");
    const listEl = el("agentLogsList");
    if (badge) badge.textContent = String(logs.length || 0);
    if (!listEl) return;

    if (!logs || logs.length === 0) {
      listEl.innerHTML = `
        <div class="preview-empty-hint">
          Chưa có sự kiện bàn giao nào giữa các Agent.
        </div>
      `;
      return;
    }

    listEl.innerHTML = logs
      .slice()
      .reverse()
      .map((item) => {
        const dt = item.ts
          ? new Date(item.ts * 1000).toLocaleTimeString("vi-VN")
          : "";
        return `
          <div class="agent-log-item">
            <div class="agent-log-left">
              <span class="agent-log-title">${escapeHtml(item.agent_name || `Agent ${item.agent_id}`)}</span>
              <span class="agent-log-detail">${escapeHtml(item.detail || "")}</span>
            </div>
            <div class="agent-log-meta">
              <span>${escapeHtml(item.model || "")}</span>
              <span>${escapeHtml(dt)}</span>
            </div>
          </div>
        `;
      })
      .join("");
  }

  function renderGlossary(glossary) {
    const badge = el("glossaryCountBadge");
    const tbody = el("glossaryTbody");
    if (badge) badge.textContent = String(glossary.length || 0);
    if (!tbody) return;

    // Avoid clobbering user's focus while typing inside glossary inputs
    if (document.activeElement && tbody.contains(document.activeElement)) {
      return;
    }

    if (!glossary || glossary.length === 0) {
      tbody.innerHTML = `
        <tr>
          <td colspan="5" class="text-center text-muted" style="padding: 1.5rem;">
            Chưa có thuật ngữ nào. Bạn có thể tự thêm thuật ngữ ở thanh công cụ phía trên hoặc để Agent 2 tự động trích xuất.
          </td>
        </tr>
      `;
      return;
    }

    tbody.innerHTML = glossary
      .map(
        (g, idx) => `
        <tr data-glossary-row="${idx}">
          <td>${idx + 1}</td>
          <td>
            <input type="text" class="glossary-inline-input gl-src" value="${escapeHtml(g.src)}" />
          </td>
          <td>
            <input type="text" class="glossary-inline-input gl-dst" value="${escapeHtml(g.dst)}" />
          </td>
          <td>
            <input type="text" class="glossary-inline-input gl-note" value="${escapeHtml(
              g.note || g.category || ""
            )}" placeholder="Thuật ngữ / Xưng hô" />
          </td>
          <td class="text-right">
            <button type="button" class="btn-xs btn-del-glossary" data-idx="${idx}" title="Xóa thuật ngữ này">🗑️</button>
          </td>
        </tr>
      `
      )
      .join("");

    tbody.querySelectorAll(".btn-del-glossary").forEach((btn) => {
      btn.addEventListener("click", () => {
        btn.closest("tr")?.remove();
      });
    });
  }

  function collectGlossaryFromTable() {
    const tbody = el("glossaryTbody");
    if (!tbody) return [];
    const items = [];
    tbody.querySelectorAll("tr[data-glossary-row]").forEach((tr) => {
      const src = (tr.querySelector(".gl-src")?.value || "").trim();
      const dst = (tr.querySelector(".gl-dst")?.value || "").trim();
      const note = (tr.querySelector(".gl-note")?.value || "").trim();
      if (src && dst) {
        items.push({ src, dst, note });
      }
    });
    return items;
  }

  async function saveActiveJobGlossary(silent = false) {
    if (!activeJobId) {
      showToast("Hãy chọn một chiến dịch sách trước khi lưu từ điển.", "warning");
      return null;
    }
    const items = collectGlossaryFromTable();
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(activeJobId)}/glossary`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ glossary: items }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.detail || "Không thể lưu từ điển.");
      const job = jobsList.find((j) => j.id === activeJobId);
      if (job) job.glossary = data.glossary;
      renderGlossary(data.glossary);
      if (!silent) {
        showToast(`Đã lưu ${data.glossary.length} thuật ngữ cho chiến dịch hiện tại!`, "success");
      }
      return data.glossary;
    } catch (err) {
      if (!silent) showToast(err.message || "Lỗi khi lưu từ điển", "error");
      return null;
    }
  }

  async function approveGlossaryAndResume() {
    if (!activeJobId) return;
    const items = collectGlossaryFromTable();
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(activeJobId)}/glossary/approve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ glossary: items }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.detail || "Không thể duyệt từ điển.");
      showToast(
        "Đã duyệt Từ điển Agent 2! Hệ thống đã bàn giao cho Agent 3 & Agent 4 bắt đầu dịch.",
        "success"
      );
      await fetchJobsList();
    } catch (err) {
      showToast(err.message || "Lỗi khi duyệt từ điển", "error");
    }
  }

  async function repackageActiveJob() {
    if (!activeJobId) return;
    const btn = el("btnRepackageOutputs");
    if (btn) btn.disabled = true;
    try {
      showToast(
        "Agent 5 đang đóng gói lại các file xuất bản (.EPUB/.PDF/.DOCX) với bản hiệu đính mới nhất...",
        "info"
      );
      const res = await fetch(`/api/jobs/${encodeURIComponent(activeJobId)}/repackage`, {
        method: "POST",
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.detail || "Không thể đóng gói lại file.");
      renderedPreviewCount = 0;
      await fetchJobsList();
    } catch (err) {
      showToast(err.message || "Lỗi khi đóng gói lại file", "error");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function runQuickSandboxTranslate() {
    const srcArea = el("quickSourceTextarea");
    const resultBox = el("quickResultContainer");
    const metaBox = el("quickTranslateMetaText");
    const btn = el("btnRunQuickTranslate");
    const text = (srcArea?.value || "").trim();
    if (!text) {
      showToast("Vui lòng dán đoạn văn hoặc chương cần dịch thử vào ô bên trái!", "warning");
      srcArea?.focus();
      return;
    }

    if (btn) btn.disabled = true;
    if (metaBox) metaBox.textContent = "⏳ Agent 3 đang dịch thô & Agent 4 đang chuốt văn phong...";
    if (resultBox) {
      resultBox.innerHTML = `<div class="text-muted text-xs">Đang xử lý qua dây chuyền Agent 3 ➔ Agent 4...</div>`;
    }

    try {
      const config = getCurrentQuickConfig();
      const res = await fetch("/api/translate/quick", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, config }),
      });
      const data = await readJsonSafe(res);
      if (!res.ok || !data.ok) throw new Error(detailText(data) || "Lỗi khi dịch nhanh văn bản.");

      if (metaBox) {
        metaBox.textContent = `✅ Hoàn tất ${data.paragraphs_count || 1} đoạn trong ${data.elapsed_seconds}s (${data.translator_model}${data.editor_model ? " ➔ " + data.editor_model : ""})`;
      }
      if (resultBox) {
        const diffHtml =
          data.editor_model && data.draft && data.draft.trim() !== data.polished.trim()
            ? `<div class="preview-draft-box" style="margin-top:0.65rem;"><strong>Bản dịch thô ban đầu (Agent 3):</strong>\n${escapeHtml(
                data.draft
              )}</div>`
            : "";
        resultBox.innerHTML = `<div id="quickPolishedTextOutput">${escapeHtml(
          data.polished
        )}</div>${diffHtml}`;
      }
    } catch (err) {
      if (metaBox) metaBox.textContent = "";
      if (resultBox) {
        resultBox.innerHTML = `<div style="color:#fda4af;">❌ Lỗi: ${escapeHtml(err.message)}</div>`;
      }
      showToast(err.message || "Lỗi khi dịch nhanh", "error");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function clearTranslationCache() {
    try {
      const res = await fetch("/api/cache/clear", { method: "POST" });
      const data = await res.json();
      if (res.ok && data.ok) {
        if (el("headerCacheCountText")) el("headerCacheCountText").textContent = "0";
        showToast(data.message || "Đã xóa sạch Bộ nhớ đệm dịch thuật!", "success");
      }
    } catch (err) {
      showToast("Không thể xóa Cache: " + err.message, "error");
    }
  }

  async function cancelActiveJob() {
    if (!activeJobId) return;
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(activeJobId)}/cancel`, {
        method: "POST",
      });
      if (res.ok) {
        showToast("Đã gửi lệnh dừng tiến trình dịch.", "warning");
        await fetchJobsList();
      }
    } catch (err) {
      showToast("Không thể hủy tiến trình: " + err.message, "error");
    }
  }

  async function resumeActiveJob() {
    if (!activeJobId) return;
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(activeJobId)}/resume`, {
        method: "POST",
      });
      if (res.status === 404 || res.status === 405) {
        showToast("Máy chủ chưa hỗ trợ tiếp tục tiến trình này.", "warning");
        return;
      }
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        showToast(d.detail || "Không thể tiếp tục tiến trình.", "error");
        return;
      }
      showToast("Đang tiếp tục tiến trình dịch...", "success");
      await fetchJobsList();
    } catch (err) {
      showToast("Không thể tiếp tục: " + err.message, "error");
    }
  }

  async function deleteActiveJob() {
    if (!activeJobId) return;
    if (!window.confirm("Xóa tiến trình này và các file kết quả? Không thể hoàn tác.")) return;
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(activeJobId)}`, {
        method: "DELETE",
      });
      if (res.status === 404 || res.status === 405) {
        showToast("Máy chủ chưa hỗ trợ xóa tiến trình.", "warning");
        return;
      }
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        showToast(d.detail || "Không thể xóa tiến trình.", "error");
        return;
      }
      showToast("Đã xóa tiến trình.", "success");
      jobsList = jobsList.filter((j) => j.id !== activeJobId);
      activeJobId = null;
      renderedPreviewCount = 0;
      abPrefsLoadedForJobId = null;
      abVoiceCasting = {};
      abPronDict = [];
      if (window.BTHAudiobookPlayer && window.BTHAudiobookPlayer.onJobSwitched) {
        window.BTHAudiobookPlayer.onJobSwitched();
      }
      renderActiveJobStudio(null);
      await fetchJobsList();
      if (!activeJobId) renderJobsSidebar();
    } catch (err) {
      showToast("Không thể xóa: " + err.message, "error");
    }
  }

  async function saveActiveJobBrief() {
    if (!activeJobId) return;
    const ta = el("bookBriefTextarea");
    const status = el("bookBriefStatus");
    if (!ta) return;
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(activeJobId)}/brief`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ brief: ta.value }),
      });
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        showToast(d.detail || "Không thể lưu BOOK BRIEF.", "error");
        return;
      }
      ta.dataset.dirty = "0";
      const job = jobsList.find((j) => j.id === activeJobId);
      if (job) job.brief = ta.value;
      if (status) status.textContent = "Đã lưu.";
      showToast("Đã lưu BOOK BRIEF. Bấm 'Đóng gói lại' để áp dụng cho file xuất.", "success");
    } catch (err) {
      showToast("Không thể lưu BOOK BRIEF: " + err.message, "error");
    }
  }

  // =========================================================================
  // 5. EVENT LISTENERS & INITIALIZATION
  // =========================================================================
  function bindEvents() {
    // Mode Switcher (Search vs Upload vs Quick Text Sandbox)
    const tabSearch = el("tabSearchMode");
    const tabUpload = el("tabUploadMode");
    const tabQuickText = el("tabQuickTextMode");
    const paneSearch = el("searchModePane");
    const paneUpload = el("uploadModePane");
    const paneQuickText = el("quickTextModePane");

    function switchDispatcherTab(mode) {
      el("composerSection")?.classList.remove("hidden");
      tabSearch?.classList.toggle("active", mode === "search");
      tabUpload?.classList.toggle("active", mode === "upload");
      tabQuickText?.classList.toggle("active", mode === "quicktext");

      document.querySelectorAll(".sidebar-nav-item[data-nav-mode]").forEach((navBtn) => {
        navBtn.classList.toggle("active", navBtn.getAttribute("data-nav-mode") === mode);
      });

      paneSearch?.classList.toggle("hidden", mode !== "search");
      paneUpload?.classList.toggle("hidden", mode !== "upload");
      paneQuickText?.classList.toggle("hidden", mode !== "quicktext");

      if (mode === "search") {
        setTimeout(() => el("bookQueryInput")?.focus(), 40);
      } else if (mode === "quicktext") {
        setTimeout(() => el("quickSourceTextarea")?.focus(), 40);
      }
    }

    tabSearch?.addEventListener("click", () => switchDispatcherTab("search"));
    tabUpload?.addEventListener("click", () => switchDispatcherTab("upload"));
    tabQuickText?.addEventListener("click", () => switchDispatcherTab("quicktext"));

    document.querySelectorAll(".sidebar-nav-item[data-nav-mode]").forEach((navBtn) => {
      navBtn.addEventListener("click", () => {
        const m = navBtn.getAttribute("data-nav-mode") || "search";
        switchDispatcherTab(m);
        el("composerSection")?.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });

    el("btnNewCampaignSidebar")?.addEventListener("click", () => {
      switchDispatcherTab("search");
      el("composerSection")?.scrollIntoView({ behavior: "smooth", block: "start" });
      if (el("bookQueryInput")) {
        el("bookQueryInput").select();
      }
    });

    // Collapsible 5-Agent Composer Workbench Toggle
    el("btnToggleComposer")?.addEventListener("click", () => {
      const comp = el("composerSection");
      if (!comp) return;
      const isHidden = comp.classList.toggle("hidden");
      const lbl = el("toggleComposerLabel");
      if (lbl) {
        lbl.textContent = isHidden ? "Hiện Trạm Điều Phối 5 Agent" : "Trạm Điều Phối 5 Agent";
      }
    });

    // Progressive Disclosure: 5-Agent Pipeline Strip Toggle (collapsed by default)
    el("btnToggleAgentPipeline")?.addEventListener("click", (e) => {
      const cards = el("agentPipelineCards");
      if (!cards) return;
      const nowOpen = cards.classList.toggle("hidden") === false;
      const btn = e.currentTarget;
      btn.setAttribute("aria-expanded", nowOpen ? "true" : "false");
      btn.classList.toggle("active-tool", nowOpen);
      btn.textContent = nowOpen ? "✕ Thu gọn 5 Agent" : "⚙ Tùy chỉnh 5 Agent";
    });

    // Progressive Disclosure: Advanced Dispatch Options Toggle (collapsed by default)
    el("btnToggleAdvDispatch")?.addEventListener("click", (e) => {
      const bar = el("advancedDispatchBar");
      if (!bar) return;
      const nowOpen = bar.classList.toggle("hidden") === false;
      const btn = e.currentTarget;
      btn.setAttribute("aria-expanded", nowOpen ? "true" : "false");
      btn.classList.toggle("active-tool", nowOpen);
      btn.textContent = nowOpen ? "✕ Ẩn tùy chọn nâng cao" : "⚙ Tùy chọn dịch nâng cao";
    });

    // Reader Typography Toggle (Literary Serif vs Modern Sans)
    el("btnToggleSerifFont")?.addEventListener("click", (e) => {
      const btn = e.currentTarget;
      const isSerif = document.body.classList.toggle("serif-preview");
      btn.classList.toggle("active-tool", isSerif);
      showToast(
        isSerif
          ? "Đã bật phông chữ Văn học (Lora Serif) cho Bàn Hiệu Đính Song Ngữ."
          : "Đã chuyển sang phông chữ Hiện đại (Plus Jakarta Sans).",
        "info"
      );
    });

    // Theme Toggle (Warm Charcoal Dark vs Warm Cream Paper Light)
    const syncThemeColorMeta = (themeName) => {
      const meta = document.querySelector('meta[name="theme-color"]');
      if (meta) meta.setAttribute("content", themeName === "light" ? "#f7f3eb" : "#101114");
    };
    el("btnToggleTheme")?.addEventListener("click", () => {
      const root = document.documentElement;
      const current = root.getAttribute("data-theme") || "dark";
      const next = current === "dark" ? "light" : "dark";
      root.setAttribute("data-theme", next);
      root.classList.toggle("dark", next === "dark");
      syncThemeColorMeta(next);
      try {
        localStorage.setItem("bth_theme", next);
      } catch (_) {}
      showToast(
        next === "light"
          ? "Đã chuyển sang giao diện Sáng (Giấy Kem Văn Học)."
          : "Đã chuyển sang giao diện Tối (Warm Charcoal Studio).",
        "info"
      );
    });

    // Restore saved theme on load
    try {
      const savedTheme = localStorage.getItem("bth_theme");
      if (savedTheme === "light" || savedTheme === "dark") {
        document.documentElement.setAttribute("data-theme", savedTheme);
        document.documentElement.classList.toggle("dark", savedTheme === "dark");
        syncThemeColorMeta(savedTheme);
      }
    } catch (_) {}

    // Quick Sandbox & Cache buttons
    el("btnRunQuickTranslate")?.addEventListener("click", runQuickSandboxTranslate);
    el("btnClearQuickText")?.addEventListener("click", () => {
      if (el("quickSourceTextarea")) el("quickSourceTextarea").value = "";
      if (el("quickResultContainer")) {
        el("quickResultContainer").innerHTML = `<div class="text-muted text-xs">Bản dịch chuẩn xuất bản của Agent 4 và bản dịch thô của Agent 3 sẽ hiển thị đối chiếu tại đây...</div>`;
      }
      if (el("quickTranslateMetaText")) el("quickTranslateMetaText").textContent = "";
    });
    el("btnCopyQuickResult")?.addEventListener("click", () => {
      const out = el("quickPolishedTextOutput")?.textContent || "";
      if (!out.trim()) {
        showToast("Chưa có nội dung bản dịch để copy.", "warning");
        return;
      }
      navigator.clipboard.writeText(out).then(() => {
        showToast("Đã copy bản dịch đã chuốt vào Clipboard!", "success");
      });
    });
    el("btnClearCacheQuick")?.addEventListener("click", clearTranslationCache);

    // Glossary Editor & Approval actions
    el("btnAddGlossaryTerm")?.addEventListener("click", () => {
      const srcIn = el("newGlossarySrcInput");
      const dstIn = el("newGlossaryDstInput");
      const noteIn = el("newGlossaryNoteInput");
      const src = (srcIn?.value || "").trim();
      const dst = (dstIn?.value || "").trim();
      const note = (noteIn?.value || "").trim();
      if (!src || !dst) {
        showToast("Vui lòng nhập cả Thuật ngữ gốc và Bản dịch chuẩn!", "warning");
        return;
      }
      const current = collectGlossaryFromTable();
      current.unshift({ src, dst, note });
      renderGlossary(current);
      if (srcIn) srcIn.value = "";
      if (dstIn) dstIn.value = "";
      if (noteIn) noteIn.value = "";
      if (activeJobId) saveActiveJobGlossary(false);
    });

    el("btnSaveGlossaryChanges")?.addEventListener("click", () => saveActiveJobGlossary(false));
    el("btnApproveGlossaryBanner")?.addEventListener("click", approveGlossaryAndResume);
    el("btnApproveGlossaryTab")?.addEventListener("click", approveGlossaryAndResume);
    el("btnRepackageOutputs")?.addEventListener("click", repackageActiveJob);

    el("btnExportGlossary")?.addEventListener("click", () => {
      const items = collectGlossaryFromTable();
      if (!items.length) {
        showToast("Bảng từ điển đang trống, chưa có dữ liệu để xuất.", "warning");
        return;
      }
      const blob = new Blob([JSON.stringify(items, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `glossary_${activeJobId || "book"}.json`;
      a.click();
      URL.revokeObjectURL(url);
    });

    el("btnImportGlossary")?.addEventListener("click", () => {
      el("importGlossaryFileInput")?.click();
    });
    el("importGlossaryFileInput")?.addEventListener("change", async (e) => {
      const f = e.target.files?.[0];
      if (!f) return;
      try {
        const text = await f.text();
        let imported = [];
        if (f.name.toLowerCase().endsWith(".json")) {
          const parsed = JSON.parse(text);
          if (Array.isArray(parsed)) imported = parsed;
        } else {
          // CSV parser (src,dst,note)
          text.split(/\r?\n/).forEach((line) => {
            const parts = line.split(",");
            if (parts.length >= 2) {
              const s = parts[0].trim().replace(/^"|"$/g, "");
              const d = parts[1].trim().replace(/^"|"$/g, "");
              const n = (parts.slice(2).join(",") || "").trim().replace(/^"|"$/g, "");
              if (s && d && s.toLowerCase() !== "src") {
                imported.push({ src: s, dst: d, note: n });
              }
            }
          });
        }
        if (imported.length > 0) {
          const merged = [...imported, ...collectGlossaryFromTable()];
          renderGlossary(merged);
          if (activeJobId) await saveActiveJobGlossary(false);
          else showToast(`Đã nhập ${imported.length} thuật ngữ vào bảng!`, "success");
        }
      } catch (err) {
        showToast("File từ điển không đúng định dạng JSON/CSV.", "error");
      }
      e.target.value = "";
    });

    // Agent 2 & Agent 4 On/Off visual toggle
    const ag2Check = el("autoGlossaryCheckbox");
    const ag4Check = el("enableEditorAgentCheckbox");
    ag2Check?.addEventListener("change", () => {
      document
        .querySelector('.agent-node-card[data-agent-node="2"]')
        ?.classList.toggle("agent-disabled", !ag2Check.checked);
      updateCompactPipelineBar();
    });
    // 3-level translation mode selector
    let savedMode = "balanced";
    try {
      savedMode = localStorage.getItem(MODE_STORAGE_KEY) || "balanced";
    } catch (e) {
      /* ignore */
    }
    applyTranslateMode(savedMode, false);
    el("translateModeSelect")?.addEventListener("change", () =>
      applyTranslateMode(getTranslateMode(), true)
    );

    ag4Check?.addEventListener("change", () => {
      document
        .querySelector('.agent-node-card[data-agent-node="4"]')
        ?.classList.toggle("agent-disabled", !ag4Check.checked);
      updateCompactPipelineBar();
    });

    // Search Input & Quick Chips
    const qInput = el("bookQueryInput");
    const clearBtn = el("clearQueryBtn");
    qInput?.addEventListener("input", () => {
      if (qInput.value.trim()) {
        clearBtn?.classList.remove("hidden");
      } else {
        clearBtn?.classList.add("hidden");
      }
    });
    qInput?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        searchAndShowVersions();
      }
    });
    clearBtn?.addEventListener("click", () => {
      if (qInput) {
        qInput.value = "";
        qInput.focus();
      }
      clearBtn.classList.add("hidden");
    });

    document.querySelectorAll(".quick-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        const sample = chip.getAttribute("data-sample") || chip.textContent;
        if (qInput) {
          qInput.value = sample;
          clearBtn?.classList.remove("hidden");
          searchAndShowVersions();
        }
      });
    });

    // Edition Filter Pills inside Search Results Drawer
    document.querySelectorAll("#editionFilterPills [data-fmt-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        applyEditionFilter(btn.getAttribute("data-fmt-filter") || "all");
      });
    });

    // Hero Main Buttons
    el("btnOneClickAuto")?.addEventListener("click", startOneClickAutoJob);
    el("btnSearchAndPick")?.addEventListener("click", searchAndShowVersions);
    el("btnBookInfo")?.addEventListener("click", discoverBookInfo);
    el("closeSearchResultsBtn")?.addEventListener("click", () => {
      el("searchResultsSection")?.classList.add("hidden");
    });

    // Upload Dropzone
    const dropzone = el("fileDropzone");
    const fileInput = el("fileUploadInput");
    dropzone?.addEventListener("click", () => fileInput?.click());
    fileInput?.addEventListener("change", (e) => {
      const f = e.target.files?.[0];
      if (f) handleFileChosen(f);
    });
    dropzone?.addEventListener("dragover", (e) => {
      e.preventDefault();
      dropzone.classList.add("drag-over");
    });
    dropzone?.addEventListener("dragleave", () => {
      dropzone.classList.remove("drag-over");
    });
    dropzone?.addEventListener("drop", (e) => {
      e.preventDefault();
      dropzone.classList.remove("drag-over");
      const f = e.dataTransfer?.files?.[0];
      if (f) handleFileChosen(f);
    });
    el("btnCancelFile")?.addEventListener("click", clearSelectedFile);
    el("btnStartUploadTranslate")?.addEventListener("click", startUploadTranslation);

    // Studio Subtabs (Live Preview vs Agent Logs vs Glossary vs Brief vs Audiobook)
    const subPreviewBtn = el("subtabPreviewBtn");
    const subAgentLogsBtn = el("subtabAgentLogsBtn");
    const subGlossaryBtn = el("subtabGlossaryBtn");
    const subBriefBtn = el("subtabBriefBtn");
    const subAudiobookBtn = el("subtabAudiobookBtn");

    subBriefBtn?.addEventListener("click", () => activateSubtab("brief"));
    subAudiobookBtn?.addEventListener("click", () => activateSubtab("audiobook"));
    el("btnQuickOpenAudiobook")?.addEventListener("click", () => {
      activateSubtab("audiobook");
      el("subtabAudiobookPane")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });

    if (window.BTHAudiobookPlayer) {
      window.BTHAudiobookPlayer.init({
        onToast: showToast,
        onOpenAudiobookTab: () => {
          activateSubtab("audiobook");
          el("subtabAudiobookPane")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
        },
        onPlayChapter: (job, chIdx, autoPlay, seekSec) => {
          playAudiobookChapter(job, chIdx, autoPlay, seekSec);
        },
        getCurrentVoices: () => {
          const prov = el("abProviderSelect")?.value || appSettings.tts_provider || "edge";
          return getTtsVoicesForProvider(prov);
        },
        onJobAudiobookUpdated: (jobId, updatedAb, updatedCh) => {
          const targetJob = jobsList.find((j) => j.id === jobId);
          if (!targetJob) return;
          if (updatedAb) {
            targetJob.audiobook = updatedAb;
          } else if (updatedCh && targetJob.audiobook && Array.isArray(targetJob.audiobook.chapters)) {
            const pos = targetJob.audiobook.chapters.findIndex(
              (c) => Number(c.index) === Number(updatedCh.index)
            );
            if (pos >= 0) targetJob.audiobook.chapters[pos] = updatedCh;
          }
          if (targetJob.id === activeJobId && targetJob.audiobook) {
            if (el("abTotalDurationBadge")) {
              el("abTotalDurationBadge").textContent = `Tổng: ${formatClock(
                targetJob.audiobook.total_duration_sec || 0
              )}`;
            }
            if (updatedCh) {
              const rowDur = document.querySelector(
                `#abChapterList .ab-chapter-item[data-ch-idx="${updatedCh.index}"] .ab-chapter-dur`
              );
              if (rowDur && updatedCh.duration_sec !== undefined) {
                rowDur.textContent = formatClock(updatedCh.duration_sec);
              }
            }
          }
        },
      });
    }

    // Audiobook Studio Controls & Player events
    el("btnAbToggleStudioTuning")?.addEventListener("click", (e) => {
      const panel = el("abStudioTuningPanel");
      if (!panel) return;
      const nowOpen = panel.classList.toggle("hidden") === false;
      const btn = e.currentTarget;
      btn.setAttribute("aria-expanded", nowOpen ? "true" : "false");
      btn.classList.toggle("active-tool", nowOpen);
    });

    el("btnAbCopyShareLink")?.addEventListener("click", async () => {
      if (!activeJobId) return;
      const url = `${window.location.origin}/listen/${encodeURIComponent(activeJobId)}`;
      try {
        await copyTextToClipboard(url);
        showToast("🔗 Đã copy Link nghe Fonos (gửi qua Zalo hoặc mở trên điện thoại ngay)!", "success");
      } catch (_) {
        showToast(`Link nghe: ${url}`, "info");
      }
    });

    el("btnAbCopyRssLink")?.addEventListener("click", async () => {
      if (!activeJobId) return;
      const url = `${window.location.origin}/api/podcast/${encodeURIComponent(activeJobId)}/feed.xml`;
      try {
        await copyTextToClipboard(url);
        showToast("📡 Đã copy Podcast RSS! Dán vào Apple Podcasts / AntennaPod / Pocket Casts.", "success");
      } catch (_) {
        showToast(`Podcast RSS: ${url}`, "info");
      }
    });

    el("abProviderSelect")?.addEventListener("change", (e) => {
      e.target.dataset.userTouched = "1";
      const prov = e.target.value;
      populateTtsVoiceSelect(el("abVoiceSelect"), prov, "");
      populateCastingSelects(prov, collectVoiceCasting());
      updateAbProviderDesc(prov);
      if (prov === "vieneu_local") {
        const vcPanel = el("abVoiceClonePanel");
        const vcBtn = el("btnAbToggleVoiceClone");
        if (vcPanel && vcPanel.classList.contains("hidden")) {
          vcPanel.classList.remove("hidden");
          vcBtn?.setAttribute("aria-expanded", "true");
          vcBtn?.classList.add("active-tool");
        }
      }
    });

    el("btnAbToggleVoiceClone")?.addEventListener("click", (e) => {
      const panel = el("abVoiceClonePanel");
      if (!panel) return;
      const nowOpen = panel.classList.toggle("hidden") === false;
      e.currentTarget.setAttribute("aria-expanded", nowOpen ? "true" : "false");
      e.currentTarget.classList.toggle("active-tool", nowOpen);
    });
    el("btnVcUpload")?.addEventListener("click", uploadNewVoiceClone);

    // Phase 2: Collapsible Multi-Voice Casting & Pronunciation Dictionary events
    el("btnAbTogglePhase2")?.addEventListener("click", (e) => {
      const panel = el("abPhase2Panel");
      if (!panel) return;
      const nowOpen = panel.classList.toggle("hidden") === false;
      e.currentTarget.setAttribute("aria-expanded", nowOpen ? "true" : "false");
      e.currentTarget.classList.toggle("active-tool", nowOpen);
    });
    AB_CAST_ROLES.forEach((role) => {
      el(`abCast_${role.id}`)?.addEventListener("change", () => {
        abVoiceCasting = collectVoiceCasting();
        updatePhase2Badge();
        if (el("abPrefsStatus")) el("abPrefsStatus").textContent = "Chưa lưu thay đổi";
      });
    });
    el("btnAbAddPronTerm")?.addEventListener("click", addPronDictTerm);
    [el("abPronTermInput"), el("abPronSpokenInput")].forEach((inp) => {
      inp?.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          addPronDictTerm();
        }
      });
    });
    el("btnAbSavePrefs")?.addEventListener("click", saveAudiobookPrefsForJob);
    el("abRateRange")?.addEventListener("input", (e) => {
      e.target.dataset.userTouched = "1";
      if (el("abRateVal")) {
        el("abRateVal").textContent = `${Number(e.target.value).toFixed(2).replace(/\.00$/, ".0")}x`;
      }
    });
    ["abMoodSelect", "abPacingSelect", "abMasteringSelect", "abChapterChimeCheckbox", "abIntroOutroCheckbox", "abCleanScriptCheckbox", "abStripCitationsCheckbox", "abStripEnGlossCheckbox"].forEach((id) => {
      el(id)?.addEventListener("change", (e) => {
        e.target.dataset.userTouched = "1";
      });
    });
    el("btnAbStart")?.addEventListener("click", () => startAudiobookForActiveJob({ resume: true }));
    el("btnAbTestCh1")?.addEventListener("click", () => startAudiobookForActiveJob({ chapter_indices: [1], resume: true }));
    el("btnAbCancel")?.addEventListener("click", cancelAudiobookForActiveJob);
    el("btnAbPreviewVoice")?.addEventListener("click", (e) => {
      const customVoice = (el("abCustomVoiceInput")?.value || "").trim();
      previewTtsVoice(
        {
          provider: el("abProviderSelect")?.value || "edge",
          voice: customVoice || el("abVoiceSelect")?.value || "vi-VN-HoaiMyNeural",
          rate: Number(el("abRateRange")?.value || 0.95),
          narration_mood: el("abMoodSelect")?.value || "storytelling",
          pacing: el("abPacingSelect")?.value || "standard",
          target_lang_code: el("targetLangSelect")?.value || "vi",
          job_id: activeJobId || undefined,
        },
        e.currentTarget,
        "studio"
      );
    });

    el("abPlaybackSpeedSelect")?.addEventListener("change", (e) => {
      const audioEl = el("abAudioElement");
      if (audioEl) audioEl.playbackRate = Number(e.target.value || 1);
    });
    el("btnAbPrevChapter")?.addEventListener("click", () => {
      const curJob = jobsList.find((j) => j.id === activeJobId);
      const chs = ((curJob && curJob.audiobook && curJob.audiobook.chapters) || []).filter((c) => c.status === "ready" || c.filename);
      if (!chs.length) return;
      const curPos = chs.findIndex((c) => Number(c.index) === Number(abPlayingChapterIdx));
      if (curPos > 0) playAudiobookChapter(curJob, chs[curPos - 1].index, true, 0);
    });
    el("btnAbNextChapter")?.addEventListener("click", () => {
      const curJob = jobsList.find((j) => j.id === activeJobId);
      const chs = ((curJob && curJob.audiobook && curJob.audiobook.chapters) || []).filter((c) => c.status === "ready" || c.filename);
      if (!chs.length) return;
      const curPos = chs.findIndex((c) => Number(c.index) === Number(abPlayingChapterIdx));
      if (curPos >= 0 && curPos + 1 < chs.length) {
        playAudiobookChapter(curJob, chs[curPos + 1].index, true, 0);
      }
    });
    el("abAudioElement")?.addEventListener("ended", () => {
      if (window.BTHAudiobookPlayer && window.BTHAudiobookPlayer.shouldStopAfterChapter()) {
        return;
      }
      const curJob = jobsList.find((j) => j.id === activeJobId);
      const chs = ((curJob && curJob.audiobook && curJob.audiobook.chapters) || []).filter((c) => c.status === "ready" || c.filename);
      if (!chs.length) return;
      const curPos = chs.findIndex((c) => Number(c.index) === Number(abPlayingChapterIdx));
      if (curPos >= 0 && curPos + 1 < chs.length) {
        playAudiobookChapter(curJob, chs[curPos + 1].index, true, 0);
      }
    });

    // Settings Modal TTS controls
    el("settingTtsProviderSelect")?.addEventListener("change", (e) => {
      const prov = e.target.value;
      populateTtsVoiceSelect(el("settingTtsVoiceSelect"), prov, "");
      el("ttsStudioApiRow")?.classList.toggle("hidden", prov === "edge" || prov === "google_tts");
      el("ttsAzureRegionField")?.classList.toggle("hidden", prov !== "azure");
      el("ttsVbeeAppIdField")?.classList.toggle("hidden", prov !== "vbee");
    });
    el("settingTtsRateRange")?.addEventListener("input", (e) => {
      if (el("settingTtsRateVal")) {
        el("settingTtsRateVal").textContent = `${Number(e.target.value).toFixed(2).replace(/\.00$/, ".0")}x`;
      }
    });
    el("btnTestTtsVoiceModal")?.addEventListener("click", (e) => {
      previewTtsVoice(
        {
          provider: el("settingTtsProviderSelect")?.value || "edge",
          voice: el("settingTtsVoiceSelect")?.value || "vi-VN-HoaiMyNeural",
          model: (el("settingTtsModelInput")?.value || "").trim(),
          api_key: (el("settingTtsApiKeyInput")?.value || "").trim(),
          base_url: (el("settingTtsBaseUrlInput")?.value || "").trim(),
          rate: Number(el("settingTtsRateRange")?.value || 1.0),
          target_lang_code: el("targetLangSelect")?.value || "vi",
        },
        e.currentTarget,
        "modal"
      );
    });
    el("bookBriefTextarea")?.addEventListener("input", (e) => {
      e.target.dataset.dirty = "1";
      if (el("bookBriefStatus")) el("bookBriefStatus").textContent = "Chưa lưu";
    });
    el("btnSaveBrief")?.addEventListener("click", saveActiveJobBrief);
    el("btnResumeActiveJob")?.addEventListener("click", resumeActiveJob);
    el("btnDeleteActiveJob")?.addEventListener("click", deleteActiveJob);

    subPreviewBtn?.addEventListener("click", () => activateSubtab("preview"));
    subAgentLogsBtn?.addEventListener("click", () => activateSubtab("agentlogs"));
    subGlossaryBtn?.addEventListener("click", () => activateSubtab("glossary"));

    // Jobs Controls
    el("refreshJobsBtn")?.addEventListener("click", fetchJobsList);
    el("btnCancelActiveJob")?.addEventListener("click", cancelActiveJob);

    // Settings Modal & Header Pills
    el("openSettingsBtn")?.addEventListener("click", () => openSettingsModal(false));
    el("headerProviderPill")?.addEventListener("click", () => openSettingsModal(false));
    el("closeSettingsBtn")?.addEventListener("click", closeSettingsModal);
    el("btnCancelSettings")?.addEventListener("click", closeSettingsModal);
    el("btnSaveSettings")?.addEventListener("click", saveSettingsFromModal);
    el("btnTestConnection")?.addEventListener("click", testApiConnection);

    // Quick Model Discovery buttons
    el("btnRefreshModelsQuick")?.addEventListener("click", () => discoverModelsFromServer(true));
    el("btnDiscoverModelsModal")?.addEventListener("click", () => discoverModelsFromServer(true));

    // Quick Engine Mode Pills on main Hero Command Bar
    document.querySelectorAll("#quickEngineModePills .engine-pill").forEach((pill) => {
      pill.addEventListener("click", async () => {
        const prov = pill.getAttribute("data-provider") || "openai";
        appSettings.provider = prov;
        if (prov === "gemini") {
          if (!appSettings.gemini_api_keys || appSettings.gemini_api_keys.length === 0) {
            // If gateway exposes ag/gemini-* models, switch directly to gateway Gemini instead of failing
            const gwGemini = Array.from(discoveredGatewayModels).find((m) =>
              m.toLowerCase().includes("gemini")
            );
            if (gwGemini && appSettings.api_keys && appSettings.api_keys.length > 0) {
              appSettings.provider = "openai";
              appSettings.model = gwGemini;
              syncSettingsToModal();
              updateHeaderPills();
              showToast(`Đã chuyển sang Gemini qua Gateway: ${gwGemini}`, "success");
              return;
            }
            if (settingsLocked) {
              showToast(
                "Chưa đặt BTH_GEMINI_API_KEY trên server. Hãy chọn model ag/gemini-* từ Gateway ở ô Model!",
                "warning"
              );
              return;
            }
            showToast(
              "Hãy dán API Key Gemini Ultra / AI Studio vào Kho 2 để kích hoạt Gemini!",
              "info"
            );
            openSettingsModal(true);
            return;
          }
          appSettings.model = appSettings.gemini_model || "gemini-2.5-pro";
        } else if (prov === "openai") {
          if (!appSettings.model || appSettings.model.startsWith("gemini") || appSettings.model === "gtx-free") {
            appSettings.model = "cc/claude-opus-5-5";
          }
        } else if (prov === "gtx") {
          appSettings.model = "gtx-free";
        }
        syncSettingsToModal();
        await persistSettingsToBackend(true);
        showToast(
          `Đã chuyển sang chế độ: ${PROVIDER_DEFAULTS[prov]?.label || prov.toUpperCase()}`,
          "success"
        );
      });
    });

    // Quick Model Selector on main Hero Command Bar
    el("quickModelSelect")?.addEventListener("change", async (e) => {
      const val = e.target.value;
      if (val === "hybrid:claude+gemini") {
        appSettings.provider = "hybrid";
      } else if (val === "gtx-free") {
        appSettings.provider = "gtx";
        appSettings.model = "gtx-free";
      } else if (val.startsWith("gemini")) {
        appSettings.provider = "gemini";
        appSettings.gemini_model = val;
        appSettings.model = val;
        if (!appSettings.gemini_api_keys || appSettings.gemini_api_keys.length === 0) {
          showToast(
            `Đã chọn ${val} — Hãy dán API Key Gemini Ultra vào Kho 2!`,
            "info"
          );
          openSettingsModal(true);
          return;
        }
      } else if (val.startsWith("deepseek")) {
        appSettings.provider = "openai";
        appSettings.model = val;
      } else if (
        discoveredGatewayModels.has(val) ||
        /^(cc|ag|mmf|oc)\//i.test(val)
      ) {
        appSettings.provider = "openai";
        appSettings.model = val;
      } else if (val.includes("/")) {
        appSettings.provider = "openrouter";
        appSettings.model = val;
      } else if (val.includes(":")) {
        appSettings.provider = "ollama";
        appSettings.model = val;
      } else {
        appSettings.provider = "openai";
        appSettings.model = val;
      }
      syncSettingsToModal();
      await persistSettingsToBackend(true);
      showToast(`Đã chọn Model dịch sách: ${val}`, "success");
    });

    // Modal Provider Select
    el("settingProviderSelect")?.addEventListener("change", (e) => {
      const val = e.target.value;
      const def = PROVIDER_DEFAULTS[val] || PROVIDER_DEFAULTS.openai;
      if (el("providerHelpText")) el("providerHelpText").innerHTML = def.help;
      el("vaultCardGateway")?.classList.toggle(
        "active-vault",
        val === "openai" || val === "claude" || val === "hybrid"
      );
      el("vaultCardGemini")?.classList.toggle(
        "active-vault",
        val === "gemini" || val === "hybrid"
      );
    });

    // Modal Vault 1 & Vault 2 Model Pickers
    el("settingModelSelectGateway")?.addEventListener("change", (e) => {
      if (el("settingModelInput")) el("settingModelInput").value = e.target.value;
    });
    el("settingGeminiModelSelect")?.addEventListener("change", (e) => {
      if (el("settingGeminiModelInput")) el("settingGeminiModelInput").value = e.target.value;
    });

    // Live Key Count Badges inside Modal
    el("settingApiKeysTextarea")?.addEventListener("input", (e) => {
      const count = e.target.value
        .split(/[\r\n,;]+/)
        .map((k) => k.trim())
        .filter(Boolean).length;
      if (el("gatewayKeyCountBadge")) el("gatewayKeyCountBadge").textContent = `${count} Key`;
    });
    el("settingGeminiApiKeysTextarea")?.addEventListener("input", (e) => {
      const count = e.target.value
        .split(/[\r\n,;]+/)
        .map((k) => k.trim())
        .filter(Boolean).length;
      if (el("geminiKeyCountBadge")) el("geminiKeyCountBadge").textContent = `${count} Key`;
    });

    el("settingConcurrencyRange")?.addEventListener("input", (e) => {
      if (el("concurrencyValueText")) {
        el("concurrencyValueText").textContent = e.target.value;
      }
    });
  }

  async function init() {
    bindEvents();
    checkLlmHealth();
    setInterval(checkLlmHealth, 60000);

    // Support deep-linking: /?job={id}&tab=audiobook (or preview|glossary|brief|agentlogs)
    const urlParams = new URLSearchParams(window.location.search || "");
    const deepJobId = (urlParams.get("job") || "").trim();
    const deepTab = (urlParams.get("tab") || "").trim().toLowerCase();
    if (deepJobId) {
      activeJobId = deepJobId;
    }

    await loadSettings();
    await loadTtsCatalog();
    await fetchJobsList();

    if (deepJobId && jobsList.some((j) => j.id === deepJobId)) {
      selectJob(deepJobId);
    }
    if (["preview", "glossary", "brief", "agentlogs", "audiobook"].includes(deepTab)) {
      activateSubtab(deepTab);
      if (deepTab === "audiobook") {
        setTimeout(() => {
          el("subtabAudiobookPane")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }, 120);
      }
    }

    pollTimer = setInterval(fetchJobsList, 1500);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
