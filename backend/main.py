from __future__ import annotations

import asyncio
import base64
from contextlib import asynccontextmanager
import hmac
import json
import logging
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from . import jobs_store
from .audiobook import (
    AudiobookConfig,
    AudioChunkCache,
    CASTING_ROLES as TTS_CASTING_ROLES,
    LocalVieNeuEngine,
    MOOD_STYLE_PRESETS as TTS_MOOD_PRESETS,
    PROVIDER_INFO as TTS_PROVIDER_INFO,
    VOICE_CATALOG as TTS_VOICE_CATALOG,
    build_audiobook,
    build_chapter_outline,
    build_library_catalog,
    build_podcast_rss_xml,
    create_cloned_voice,
    cues_to_srt,
    cues_to_vtt,
    delete_cloned_voice,
    extract_book_chapters,
    extract_opening_excerpt,
    ffmpeg_available,
    generate_catchup_recap,
    get_cloned_voice,
    get_cloned_voice_audio_path,
    get_or_create_book_cover,
    list_cloned_voices,
    normalize_pronunciation_dict,
    regenerate_chapter_segment,
    synthesize_sample,
)
from .llm import LLMConfig, TranslationLLMClient, default_cache
from .search import (
    BookSearchResult,
    auto_search_and_download,
    discover_book,
    download_book,
    search_books,
)
from .translators import (
    convert_to_docx,
    describe_book_layout,
    # extract_book_spread_sample imported from .translators.glossary_extractor below
    translate_docx_file,
    translate_epub_file,
    translate_pdf_file,
    translate_txt_file,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
from .translators.glossary_extractor import extract_book_spread_sample
logger = logging.getLogger("BookTranslatorHub")

BASE_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR / "frontend"
STORAGE_DIR = Path(os.environ.get("BTH_DATA_DIR") or (BACKEND_DIR / "storage"))  # dữ liệu runtime (có thể mount volume)
DOWNLOADS_DIR = STORAGE_DIR / "downloads"
OUTPUTS_DIR = STORAGE_DIR / "outputs"
FONTS_DIR = BACKEND_DIR / "storage" / "fonts"  # font đi kèm repo
SETTINGS_FILE = STORAGE_DIR / "settings.json"
MAX_UPLOAD_BYTES = 200 * 1024 * 1024

for d in (STORAGE_DIR, DOWNLOADS_DIR, OUTPUTS_DIR, FONTS_DIR):
    d.mkdir(parents=True, exist_ok=True)


def _load_saved_settings() -> LLMConfig:
    if SETTINGS_FILE.exists():
        try:
            raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if raw.get("provider") == "gtx":
                raw["provider"] = "google_free"
            raw.setdefault("editor_selective", True)
            if raw.get("provider") in (None, "openai", "claude") and raw.get("model") in (None, "", "cc/claude-sonnet-5-5"):
                raw["model"] = "cc/claude-opus-5-5"
            if os.environ.get("BTH_DISABLE_EDITOR") != "1":
                raw["enable_editor_agent"] = True
                if not raw.get("agent_editor_model") or raw.get("agent_editor_model") == "cc/claude-sonnet-5-5":
                    raw["agent_editor_model"] = (
                        raw.get("model")
                        or (os.environ.get("BTH_MODEL") or "").strip()
                        or "cc/claude-opus-5-5"
                    )
            total_saved_keys = len(raw.get("api_keys") or []) + len(raw.get("gemini_api_keys") or [])
            if total_saved_keys <= 1 and raw.get("provider") not in ("google_free",) and int(raw.get("concurrency") or 4) > 4:
                raw["concurrency"] = 4
            return LLMConfig(**raw)
        except Exception as exc:
            logger.warning("Could not load settings.json: %s", exc)
    model_env = (os.environ.get("BTH_MODEL") or "").strip() or "cc/claude-opus-5-5"
    try:
        concurrency_env = max(1, min(32, int(os.environ.get("BTH_CONCURRENCY", "4"))))
    except ValueError:
        concurrency_env = 4
    gemini_keys_raw = (
        os.environ.get("BTH_GEMINI_API_KEY")
        or os.environ.get("GEMINI_API_KEY")
        or os.environ.get("GOOGLE_GENERATIVE_AI_API_KEY")
        or ""
    ).strip()
    gemini_keys_env = [k.strip() for k in re.split(r"[,;\r\n]+", gemini_keys_raw) if k.strip()]
    gemini_model_env = (os.environ.get("BTH_GEMINI_MODEL") or "").strip() or "gemini-2.5-pro"
    gemini_base_env = (os.environ.get("BTH_GEMINI_BASE_URL") or "").strip() or None
    return LLMConfig(
        provider="openai",
        base_url=os.environ.get("BTH_BASE_URL", "https://api.openai.com/v1"),
        api_keys=[os.environ["BTH_API_KEY"]] if os.environ.get("BTH_API_KEY") else [],
        gemini_api_keys=gemini_keys_env,
        gemini_model=gemini_model_env,
        gemini_base_url=gemini_base_env,
        model=model_env,
        agent_glossary_model=model_env,
        agent_translator_model=model_env,
        agent_editor_model=model_env,
        concurrency=concurrency_env,
        target_lang="Tiếng Việt",
        target_lang_code="vi",
        auto_glossary=True,
        enable_editor_agent=(os.environ.get("BTH_DISABLE_EDITOR") != "1"),
        editor_selective=True,
        tts_provider=(
            os.environ.get("BTH_TTS_PROVIDER")
            or ("google_tts" if (os.environ.get("BTH_ALLOWED_HOSTS") or os.environ.get("BTH_ALLOW_REMOTE")) else "edge")
        ).strip().lower(),
        tts_voice=(
            os.environ.get("BTH_TTS_VOICE")
            or ("vi" if (os.environ.get("BTH_ALLOWED_HOSTS") or os.environ.get("BTH_ALLOW_REMOTE")) else "vi-VN-HoaiMyNeural")
        ).strip(),
        tts_model=(os.environ.get("BTH_TTS_MODEL") or "").strip(),
        tts_api_key=(os.environ.get("BTH_TTS_API_KEY") or "").strip(),
        tts_azure_region=(os.environ.get("BTH_AZURE_SPEECH_REGION") or "eastasia").strip(),
        tts_vbee_app_id=(os.environ.get("BTH_VBEE_APP_ID") or "").strip(),
    )


def _save_settings(cfg: LLMConfig) -> None:
    try:
        SETTINGS_FILE.write_text(
            json.dumps(cfg.model_dump(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as exc:
        logger.warning("Could not save settings.json: %s", exc)


GLOBAL_SETTINGS: LLMConfig = _load_saved_settings()

# In-memory job registry & cancellation events
JOBS: Dict[str, Dict[str, Any]] = {}
JOB_CANCEL_EVENTS: Dict[str, asyncio.Event] = {}
JOB_GLOSSARY_EVENTS: Dict[str, asyncio.Event] = {}
JOB_TASKS: Dict[str, asyncio.Task] = {}
AUDIOBOOK_TASKS: Dict[str, asyncio.Task] = {}
AUDIOBOOK_CANCEL_EVENTS: Dict[str, asyncio.Event] = {}

# ---------------------------------------------------------------------------
# Job persistence (SQLite) — survives restarts / uvicorn --reload
# ---------------------------------------------------------------------------
TERMINAL_STATUSES = ("completed", "failed", "cancelled")
FINISHED_STATUSES = TERMINAL_STATUSES + ("interrupted",)
PERSIST_MIN_INTERVAL = 2.0
MAX_LISTED_JOBS = 100
_JOB_LAST_SAVE: Dict[str, float] = {}
_JOB_LAST_STATUS: Dict[str, str] = {}


def _slim_job_for_storage(job: Dict[str, Any]) -> Dict[str, Any]:
    slim = dict(job)
    slim["previews"] = list(job.get("previews") or [])[-30:]
    slim["agent_logs"] = list(job.get("agent_logs") or [])[-40:]
    cfg = job.get("config_dump")
    if isinstance(cfg, dict):
        cfg = dict(cfg)
        for secret in ("api_keys", "gemini_api_keys"):
            if secret in cfg:
                cfg[secret] = []
        if "tts_api_key" in cfg:
            cfg["tts_api_key"] = ""
        slim["config_dump"] = cfg
    return slim


def _persist_job(job: Dict[str, Any], force: bool = False) -> None:
    """Save a job; throttled to once per PERSIST_MIN_INTERVAL unless status changed/forced."""
    job_id = job.get("id")
    if not job_id:
        return
    now = time.time()
    status = job.get("status")
    changed = _JOB_LAST_STATUS.get(job_id) != status
    if not (force or changed or now - _JOB_LAST_SAVE.get(job_id, 0.0) >= PERSIST_MIN_INTERVAL):
        return
    try:
        jobs_store.save_job(_slim_job_for_storage(job))
        _JOB_LAST_SAVE[job_id] = now
        _JOB_LAST_STATUS[job_id] = status
    except Exception as exc:  # never break the pipeline because of persistence
        logger.warning("Could not persist job %s: %s", job_id, exc)


def _restore_jobs_from_store() -> None:
    try:
        stored = jobs_store.load_all_jobs()
    except Exception as exc:
        logger.warning("Could not load persisted jobs: %s", exc)
        return
    for job in stored:
        job_id = job["id"]
        if job.get("status") not in TERMINAL_STATUSES and job.get("status") != "interrupted":
            job["status"] = "interrupted"
            job["finished_at"] = time.time()
            job["message"] = (
                "Máy chủ đã khởi động lại khi tiến trình đang chạy. "
                "Bấm 'Tiếp tục' (resume) để chạy tiếp — các đoạn đã dịch được lấy từ bộ nhớ đệm."
            )
            try:
                jobs_store.save_job(job)
            except Exception:
                pass
        ab = job.get("audiobook")
        if isinstance(ab, dict) and ab.get("status") in ("queued", "extracting", "synthesizing", "packaging"):
            ab["status"] = "interrupted"
            ab["message"] = "Quá trình tạo sách nói bị gián đoạn khi máy chủ khởi động lại. Bấm 'Tạo sách nói' để chạy tiếp (các đoạn đã đọc được lấy từ bộ nhớ đệm)."
            try:
                jobs_store.save_job(job)
            except Exception:
                pass
        JOBS[job_id] = job
        _JOB_LAST_STATUS[job_id] = job["status"]


async def _job_persister_loop() -> None:
    while True:
        await asyncio.sleep(1.0)
        for job in list(JOBS.values()):
            if job.get("status") in TERMINAL_STATUSES and _JOB_LAST_STATUS.get(job["id"]) == job["status"]:
                continue
            _persist_job(job)

LANG_LABELS = {
    "vi": "Tiếng Việt",
    "en": "English",
    "zh": "中文 (Giản thể)",
    "ja": "日本語",
    "ko": "한국어",
    "fr": "Français",
    "de": "Deutsch",
    "es": "Español",
}


def _sanitize_slug(name: str, max_len: int = 80) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "book")
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._")
    return (cleaned or "book")[:max_len]


MASK_PREFIX = "••••"


def _mask_key(key: str) -> str:
    return f"{MASK_PREFIX}{key[-4:]}" if key else key


def _mask_settings(data: Dict[str, Any]) -> Dict[str, Any]:
    for field in ("api_keys", "gemini_api_keys"):
        data[field] = [_mask_key(k) for k in data.get(field) or []]
    if data.get("tts_api_key"):
        data["tts_api_key"] = _mask_key(str(data["tts_api_key"]))
    return data


def _unmask_single_key(incoming: Any, existing: str) -> str:
    val = str(incoming or "").strip()
    if not val:
        return ""
    if val.startswith(MASK_PREFIX):
        tail = val[len(MASK_PREFIX):]
        if existing and existing.endswith(tail):
            return existing
        return ""
    return val


def _unmask_keys(incoming: Any, existing: List[str]) -> Any:
    """Thay các key đã che (••••abcd) bằng key thật đang lưu trên server."""
    if isinstance(incoming, str):
        incoming = [p for p in re.split(r"[,;\r\n]+", incoming) if p.strip()]
    if not isinstance(incoming, list):
        return incoming
    out: List[str] = []
    for item in incoming:
        item = str(item).strip()
        if item.startswith(MASK_PREFIX):
            tail = item[len(MASK_PREFIX):]
            match = next((k for k in existing if k.endswith(tail)), None)
            if match:
                out.append(match)
        elif item:
            out.append(item)
    return out


def _public_config_dump(cfg: LLMConfig) -> Dict[str, Any]:
    """config_dump lưu trong job: KHÔNG chứa API key (key lấy từ cài đặt toàn cục khi cần)."""
    data = cfg.model_dump()
    data["api_keys"] = []
    data["gemini_api_keys"] = []
    data["tts_api_key"] = ""
    return data


def _ensure_llm_configured(cfg: LLMConfig) -> None:
    """Chưa có API key cho nhà cung cấp LLM đã chọn thì KHÔNG được âm thầm rơi về Google Translate miễn phí
    (bản dịch rất kém, hay trả nguyên tiếng gốc) mà phải báo lỗi rõ ràng ngay."""
    if cfg.provider in ("google_free", "ollama") or (cfg.model or "").strip().lower() == "gtx-free":
        return
    if TranslationLLMClient(config=cfg, cache=default_cache)._effective_provider() == "google_free":
        raise HTTPException(
            status_code=400,
            detail=(
                f"Chưa có API key cho '{cfg.provider}' nên chưa dịch bằng AI được. "
                "Server: đặt BTH_API_KEY (kèm BTH_BASE_URL, BTH_MODEL nếu dùng gateway) trong bảng điều khiển rồi Redeploy. "
                "Máy cá nhân: nhập key ở Cài đặt."
            ),
        )


def _llm_effective_info(cfg: LLMConfig) -> Dict[str, Any]:
    """Nhà cung cấp/model THỰC SỰ được dùng (sau khi xét key) — không bao giờ chứa key."""
    try:
        client = TranslationLLMClient(config=cfg, cache=default_cache)
        provider = client._effective_provider()
        model = client._effective_model()
    except Exception:  # pragma: no cover - defensive
        provider, model = cfg.provider, cfg.model
    return {"provider": provider, "model": model}


def _empty_quality() -> Dict[str, Any]:
    return {
        "total": 0,
        "untranslated_found": 0,
        "retried_fixed": 0,
        "still_untranslated": 0,
        "percent_untranslated": 0.0,
    }


def _update_job_quality(job: Dict[str, Any], llm_client: Any) -> Dict[str, Any]:
    """Chép llm_client.quality_stats vào job["quality"] và cập nhật cảnh báo (idempotent)."""
    stats = getattr(llm_client, "quality_stats", None)
    q = _empty_quality()
    if isinstance(stats, dict):
        for k in ("total", "untranslated_found", "retried_fixed", "still_untranslated"):
            try:
                q[k] = int(stats.get(k) or 0)
            except (TypeError, ValueError):
                q[k] = 0
    q["percent_untranslated"] = (
        round(q["still_untranslated"] / q["total"] * 100.0, 1) if q["total"] > 0 else 0.0
    )
    job["quality"] = q

    warnings: List[str] = []
    if job.get("effective_provider") == "google_free":
        warnings.append(
            "Đang dùng Google Translate miễn phí (chất lượng thấp, có thể trả nguyên văn)"
        )
    if q["still_untranslated"] > 0:
        warnings.append(
            f"⚠ {q['still_untranslated']}/{q['total']} đoạn chưa dịch được ({q['percent_untranslated']}%) — "
            "kiểm tra API key/model rồi bấm 'Tiếp tục' hoặc dịch lại"
        )
    job["warnings"] = warnings
    return q


def _cfg_from_job(job: Dict[str, Any], **updates: Any) -> LLMConfig:
    data = dict(job.get("config_dump") or GLOBAL_SETTINGS.model_dump())
    for field in ("api_keys", "gemini_api_keys"):
        if not data.get(field):
            data[field] = list(getattr(GLOBAL_SETTINGS, field))
    if not data.get("tts_api_key"):
        data["tts_api_key"] = str(getattr(GLOBAL_SETTINGS, "tts_api_key", "") or "")
    if not data.get("tts_base_url") and data.get("tts_provider") == getattr(GLOBAL_SETTINGS, "tts_provider", "edge"):
        data["tts_base_url"] = str(getattr(GLOBAL_SETTINGS, "tts_base_url", "") or "")
    if not data.get("tts_model") and data.get("tts_provider") == getattr(GLOBAL_SETTINGS, "tts_provider", "edge"):
        data["tts_model"] = str(getattr(GLOBAL_SETTINGS, "tts_model", "") or "")
    data.update(updates)
    return LLMConfig(**data)


def _merge_job_config(override: Optional[Dict[str, Any]]) -> LLMConfig:
    base_dict = GLOBAL_SETTINGS.model_dump()
    if override and isinstance(override, dict):
        override = dict(override)
        if _settings_locked():
            for field in LOCKED_CONFIG_FIELDS:
                override.pop(field, None)
        for field in ("api_keys", "gemini_api_keys"):
            if field in override:
                override[field] = _unmask_keys(override[field], base_dict.get(field) or [])
        if "tts_api_key" in override:
            override["tts_api_key"] = _unmask_single_key(
                override["tts_api_key"], str(base_dict.get("tts_api_key") or "")
            )
        for k, v in override.items():
            if v is not None and k in base_dict:
                base_dict[k] = v
        # Map UI aliases
        if override.get("provider") == "gtx":
            base_dict["provider"] = "google_free"
        if "target_lang_code" in override and override["target_lang_code"]:
            code = str(override["target_lang_code"]).strip().lower()
            base_dict["target_lang_code"] = code
            if not override.get("target_lang") and code in LANG_LABELS:
                base_dict["target_lang"] = LANG_LABELS[code]
        if "bilingual_mode" in override:
            base_dict["bilingual"] = override["bilingual_mode"] in (
                "bilingual",
                True,
                "true",
            )
    if base_dict.get("provider") == "gtx":
        base_dict["provider"] = "google_free"
    try:
        return LLMConfig(**base_dict)
    except ValidationError as exc:
        first = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(x) for x in first.get("loc", ()))
        raise HTTPException(
            status_code=422, detail=f"Cấu hình không hợp lệ ({loc}): {first.get('msg', exc)}"
        )


def _append_agent_log(
    job: Dict[str, Any],
    agent_id: int,
    agent_name: str,
    detail: str,
    model: str = "",
) -> None:
    logs = job.setdefault("agent_logs", [])
    logs.append(
        {
            "agent_id": agent_id,
            "agent_name": agent_name,
            "detail": detail,
            "model": model,
            "ts": round(time.time(), 1),
        }
    )
    if len(logs) > 80:
        del logs[:-80]


def _create_job_record(
    title: str,
    fmt: str,
    config: LLMConfig,
    source_type: str = "auto",
    query: str = "",
) -> Dict[str, Any]:
    job_id = uuid.uuid4().hex[:10]
    now = time.time()
    job = {
        "id": job_id,
        "title": title,
        "query": query or title,
        "format": (fmt or "auto").lower().lstrip("."),
        "source_type": source_type,
        "status": "queued",  # queued | searching | downloading | extracting_glossary | translating | editing | packaging | completed | failed | cancelled
        "stage": 1,  # 1: Agent 1 (Tìm & Giải mã), 2: Agent 2 (Từ điển), 3: Agent 3 (Dịch đa luồng), 4: Agent 4 (Biên tập), 5: Agent 5 (Xuất bản)
        "active_agent": 1,
        "progress": 0.0,
        "done_chunks": 0,
        "total_chunks": 0,
        "edited_chunks": 0,
        "speed_chunks_per_min": 0.0,
        "eta_seconds": None,
        "message": "Agent 1 đang khởi tạo tiến trình...",
        "target_lang": config.target_lang,
        "target_lang_code": config.target_lang_code,
        "bilingual": config.bilingual,
        "auto_glossary": config.auto_glossary,
        "enable_editor_agent": config.enable_editor_agent,
        "provider": config.provider,
        "model": config.model,
        "effective_provider": _llm_effective_info(config)["provider"],
        "effective_model": _llm_effective_info(config)["model"],
        "quality": _empty_quality(),
        "warnings": [],
        "agent_models": {
            "glossary": config.agent_glossary_model or config.model,
            "translator": config.agent_translator_model or config.model,
            "editor": config.agent_editor_model or config.model,
        },
        "genre_preset": config.genre_preset,
        "custom_prompt": config.custom_prompt,
        "chapter_limit": config.chapter_limit,
        "page_range": config.page_range,
        "pause_for_glossary": config.pause_for_glossary,
        "input_file_path": None,
        "config_dump": _public_config_dump(config),
        "glossary": list(config.custom_glossary or []),
        "previews": [],  # list of {"src": ..., "draft": ..., "dst": ..., "was_edited": ..., "ts": ...}
        "agent_logs": [],
        "outputs": {},  # {"primary": "/api/download/...", "bilingual": "...", "docx": "..."}
        "output_files": {},  # filename labels
        "layout_qa": None,  # PDF layout QA report (rendered / shrunk / heavy_shrunk / overflow / review_pages)
        "auto_audiobook": bool(config.auto_audiobook),
        "audiobook": None,
        "book_meta": None,
        "brief": "",
        "created_at": now,
        "started_at": now,
        "finished_at": None,
        "error": None,
    }
    JOBS[job_id] = job
    JOB_CANCEL_EVENTS[job_id] = asyncio.Event()
    JOB_GLOSSARY_EVENTS[job_id] = asyncio.Event()
    _persist_job(job, force=True)
    return job


async def _execute_translation_pipeline(
    job_id: str,
    input_file_path: Optional[str],
    config: LLMConfig,
    book_candidate: Optional[BookSearchResult] = None,
    auto_query: Optional[str] = None,
    preferred_format: str = "auto",
) -> None:
    job = JOBS.get(job_id)
    if not job:
        return
    cancel_event = JOB_CANCEL_EVENTS[job_id]

    def on_agent_event(ev: Dict[str, Any]) -> None:
        ag_id = int(ev.get("agent_id") or 3)
        job["active_agent"] = ag_id
        if ag_id == 4:
            job["stage"] = 4
        elif ag_id == 3 and job.get("stage", 1) < 3:
            job["stage"] = 3
        _append_agent_log(
            job,
            agent_id=ag_id,
            agent_name=str(ev.get("agent_name") or f"Agent {ag_id}"),
            detail=str(ev.get("detail") or ""),
            model=str(ev.get("model") or ""),
        )

    llm_client = TranslationLLMClient(
        config=config, cache=default_cache, agent_event_cb=on_agent_event
    )
    # Mỗi lượt chạy (kể cả resume) bắt đầu với chất lượng/cảnh báo sạch.
    _eff = _llm_effective_info(config)
    job["effective_provider"] = _eff["provider"]
    job["effective_model"] = _eff["model"]
    _update_job_quality(job, None)

    try:
        # =====================================================================
        # AGENT 1: SCOUT & PARSER AGENT (TÌM SÁCH & BÓC TÁCH CẤU TRÚC)
        # =====================================================================
        job["stage"] = 1
        job["active_agent"] = 1
        if not input_file_path:
            if auto_query:
                job["status"] = "searching"
                job["progress"] = 3.0
                job["message"] = (
                    f"[Agent 1 · Scout] Đang quét Anna's Archive, LibGen, Gutenberg cho '{auto_query}'..."
                )
                _append_agent_log(
                    job,
                    1,
                    "Agent 1 · Săn Sách & Giải Mã",
                    f"Quét đa nguồn tìm ấn bản tốt nhất cho '{auto_query}'",
                    "Multi-Source Crawler",
                )

                if preferred_format == "epub":
                    pref_list = ["epub", "docx", "pdf", "txt"]
                elif preferred_format == "pdf":
                    pref_list = ["pdf", "epub", "docx", "txt"]
                else:
                    pref_list = ["epub", "docx", "pdf", "txt"]

                async def dl_progress_cb(payload: dict) -> None:
                    st = payload.get("stage")
                    if st == "searching":
                        job["status"] = "searching"
                        job["message"] = f"[Agent 1 · Scout] Đang tìm kiếm sách '{auto_query}'..."
                    elif st == "trying_candidate":
                        job["status"] = "downloading"
                        c_title = payload.get("title", "")
                        c_fmt = str(payload.get("format", "")).upper()
                        c_src = payload.get("source", "")
                        job["message"] = (
                            f"[Agent 1 · Scout] Đã tìm thấy [{c_fmt}] '{c_title}' từ {c_src} — Đang tải..."
                        )
                        job["progress"] = 7.0
                    elif st == "downloading":
                        pct = payload.get("percent")
                        if pct is not None:
                            job["progress"] = min(14.0, 7.0 + (pct * 0.07))

                chosen_book, downloaded_path = await auto_search_and_download(
                    query=auto_query,
                    dest_dir=str(DOWNLOADS_DIR),
                    preferred_formats=pref_list,
                    progress_cb=dl_progress_cb,
                    target_lang=(config.target_lang_code or "vi").split("-")[0].lower(),
                )
                input_file_path = downloaded_path
                job["title"] = chosen_book.title
                job["format"] = chosen_book.format.lower().lstrip(".")
                job["book_meta"] = chosen_book.model_dump()

            elif book_candidate:
                job["status"] = "downloading"
                job["progress"] = 5.0
                job["message"] = (
                    f"[Agent 1 · Scout] Đang tải [{book_candidate.format.upper()}] '{book_candidate.title}' từ {book_candidate.source}..."
                )
                _append_agent_log(
                    job,
                    1,
                    "Agent 1 · Săn Sách & Giải Mã",
                    f"Tải ấn bản [{book_candidate.format.upper()}] '{book_candidate.title}' từ {book_candidate.source}",
                    "Direct Mirror",
                )

                async def single_dl_cb(payload: dict) -> None:
                    pct = payload.get("percent")
                    if pct is not None:
                        job["progress"] = min(14.0, 5.0 + (pct * 0.09))

                input_file_path = await download_book(
                    book_candidate,
                    dest_dir=str(DOWNLOADS_DIR),
                    progress_cb=single_dl_cb,
                )
                job["title"] = book_candidate.title
                job["format"] = book_candidate.format.lower().lstrip(".")
                job["book_meta"] = book_candidate.model_dump()
            else:
                raise ValueError("Không có nguồn file sách đầu vào hợp lệ.")

        if cancel_event.is_set():
            job["status"] = "cancelled"
            job["message"] = "Tiến trình đã bị hủy bởi người dùng."
            return

        input_path_obj = Path(input_file_path)
        if not input_path_obj.exists():
            raise FileNotFoundError(f"Không tìm thấy file sách: {input_file_path}")
        job["input_file_path"] = str(input_path_obj)

        ext = input_path_obj.suffix.lower().lstrip(".")
        if ext not in ("epub", "docx", "pdf", "txt", "md"):
            ext = job["format"] if job["format"] in ("epub", "docx", "pdf", "txt", "md") else "txt"
        job["format"] = ext
        job["progress"] = 15.0
        scope_note = ""
        if config.page_range:
            scope_note = f" · Phạm vi trang/chương: {config.page_range}"
        elif config.chapter_limit and config.chapter_limit > 0:
            scope_note = f" · Chế độ dịch thử: {config.chapter_limit} chương đầu"
        job["message"] = f"[Agent 1 · Parser] Đã bóc tách cấu trúc file ({ext.upper()}){scope_note}. Bàn giao cho Agent 2..."
        _append_agent_log(
            job,
            1,
            "Agent 1 · Săn Sách & Giải Mã",
            f"Giải mã hoàn tất cấu trúc sách ({ext.upper()}){scope_note} — bàn giao dữ liệu cho Agent 2",
            "DOM/Layout Parser",
        )

        # =====================================================================
        # AGENT 2: TERMINOLOGIST & CONTEXT AGENT (LẬP TỪ ĐIỂN THUẬT NGỮ)
        # =====================================================================
        job["stage"] = 2
        job["active_agent"] = 2
        glossary_list: List[Dict[str, str]] = list(config.custom_glossary or [])
        if config.auto_glossary:
            job["status"] = "extracting_glossary"
            job["progress"] = 18.0
            job["message"] = "[Agent 2 · Terminologist] Đang đọc mẫu sách & lập Bảng từ điển thuật ngữ chuẩn hóa..."
            try:
                sample_text = await asyncio.to_thread(
                    extract_book_spread_sample, str(input_path_obj), 25000
                )
                if sample_text and len(sample_text.strip()) > 80:
                    layout_hint = await asyncio.to_thread(describe_book_layout, str(input_path_obj))
                    profile = await llm_client.extract_book_profile(
                        sample_text, max_terms=55, layout_hint=layout_hint
                    )
                    extracted_terms = profile["glossary"]
                    if profile["brief"]:
                        llm_client.book_brief = profile["brief"]
                        job["brief"] = profile["brief"]
                    existing_srcs = {
                        str(g.get("src", "")).strip().lower() for g in glossary_list if g.get("src")
                    }
                    for item in extracted_terms:
                        s_key = str(item.get("src", "")).strip().lower()
                        if s_key and s_key not in existing_srcs:
                            glossary_list.append(item)
                            existing_srcs.add(s_key)
                    job["glossary"] = glossary_list
                    job["message"] = (
                        f"[Agent 2 · Terminologist] Đã lập xong {len(glossary_list)} thuật ngữ & quy tắc xưng hô. Bàn giao cho Agent 3..."
                    )
            except Exception as g_exc:
                logger.warning("Glossary extraction skipped for job %s: %s", job_id, g_exc)
        else:
            job["glossary"] = glossary_list
            llm_client.book_brief = str(job.get("brief") or "")
            _append_agent_log(
                job,
                2,
                "Agent 2 · Kỹ Sư Thuật Ngữ",
                f"Sử dụng {len(glossary_list)} thuật ngữ thủ công (bỏ qua trích xuất tự động)",
                "Custom Glossary",
            )

        if config.pause_for_glossary:
            glossary_ev = JOB_GLOSSARY_EVENTS.get(job_id)
            if glossary_ev and not glossary_ev.is_set():
                job["status"] = "awaiting_glossary_approval"
                job["progress"] = 20.0
                job["message"] = (
                    f"[Agent 2 · Chờ duyệt Từ điển] Đã trích xuất {len(job['glossary'])} thuật ngữ. Hãy kiểm tra/chỉnh sửa ở tab 'Từ điển Agent 2' rồi bấm 'Duyệt & Dịch tiếp'!"
                )
                _append_agent_log(
                    job,
                    2,
                    "Agent 2 · Kỹ Sư Thuật Ngữ",
                    f"Tạm dừng chờ người dùng duyệt {len(job['glossary'])} thuật ngữ trước khi giao cho Agent 3",
                    "Human-in-the-Loop",
                )
                while not glossary_ev.is_set() and not cancel_event.is_set():
                    await asyncio.sleep(0.4)

        if cancel_event.is_set():
            job["status"] = "cancelled"
            job["message"] = "Tiến trình đã bị hủy bởi người dùng."
            return

        # Cập nhật lại glossary mới nhất (nếu người dùng vừa sửa trên giao diện)
        glossary_list = list(job.get("glossary") or [])

        # =====================================================================
        # AGENT 3 (TRANSLATOR SWARM) + AGENT 4 (CHIEF EDITOR & CRITIC)
        # =====================================================================
        job["stage"] = 3
        job["active_agent"] = 3
        job["status"] = "translating"
        job["progress"] = 22.0
        translate_start_time = time.time()

        slug = _sanitize_slug(job["title"])
        lang_tag = config.target_lang_code or "vi"
        mode_tag = "bilingual" if config.bilingual else "mono"

        async def translation_progress_cb(
            done_items: int,
            total_items: int,
            latest_src: str = "",
            latest_dst: str = "",
        ) -> None:
            job["done_chunks"] = int(done_items)
            job["learned_terms"] = list(getattr(llm_client, "learned_terms", []) or [])[:200]
            job["total_chunks"] = int(total_items)
            _update_job_quality(job, llm_client)
            if total_items > 0:
                ratio = min(1.0, max(0.0, done_items / total_items))
                # Map translation + editing progress from 22% to 92%
                job["progress"] = round(22.0 + ratio * 70.0, 1)
                elapsed = max(0.5, time.time() - translate_start_time)
                speed_per_min = (done_items / elapsed) * 60.0
                job["speed_chunks_per_min"] = round(speed_per_min, 1)
                remaining_items = max(0, total_items - done_items)
                if done_items > 0:
                    job["eta_seconds"] = int((remaining_items / done_items) * elapsed)

            if config.enable_editor_agent:
                job["message"] = (
                    f"[Agent 3 Dịch + Agent 4 Biên Tập] ({config.concurrency} luồng): {done_items}/{total_items} đoạn ({job['progress']}%)..."
                )
            else:
                job["message"] = (
                    f"[Agent 3 · Dịch Đa Luồng] ({config.concurrency} luồng): {done_items}/{total_items} đoạn ({job['progress']}%)..."
                )

            if latest_src and latest_dst:
                src_snip = latest_src.strip()
                dst_snip = latest_dst.strip()
                if src_snip and dst_snip:
                    previews = job["previews"]
                    if not previews or previews[-1].get("src") != src_snip:
                        diff_info = llm_client.last_editor_diffs.get(src_snip)
                        draft_text = diff_info["draft"] if diff_info else ""
                        was_edited = bool(
                            diff_info and draft_text and draft_text.strip() != dst_snip
                        )
                        if was_edited:
                            job["edited_chunks"] = int(job.get("edited_chunks", 0)) + 1
                        previews.append(
                            {
                                "index": done_items,
                                "src": src_snip[:600],
                                "draft": draft_text[:600] if was_edited else "",
                                "dst": dst_snip[:600],
                                "was_edited": was_edited,
                                "editor_model": diff_info.get("editor_model", "") if diff_info else "",
                                "ts": round(time.time(), 1),
                            }
                        )
                        if len(previews) > 60:
                            del previews[:-60]

        outputs_map: Dict[str, str] = {}

        if ext == "epub":
            primary_filename = f"{slug}_{lang_tag}_{mode_tag}_{job_id}.epub"
            primary_out_path = OUTPUTS_DIR / primary_filename
            res = await translate_epub_file(
                input_path=str(input_path_obj),
                output_path=str(primary_out_path),
                llm_client=llm_client,
                bilingual=config.bilingual,
                glossary=glossary_list,
                progress_cb=translation_progress_cb,
                cancel_event=cancel_event,
            )
            if res.get("status") == "cancelled" or cancel_event.is_set():
                job["status"] = "cancelled"
                job["message"] = "Đã dừng tiến trình dịch theo yêu cầu."
                return

            outputs_map["primary"] = f"/api/download/{primary_filename}"
            job["output_files"]["primary"] = primary_filename

            # AGENT 5: TYPESETTER & PUBLISHER AGENT
            job["stage"] = 5
            job["active_agent"] = 5
            job["status"] = "packaging"
            job["progress"] = 94.0
            job["message"] = "[Agent 5 · Publisher] Đang chế bản ấn phẩm Song ngữ & xuất file Microsoft Word (.DOCX)..."
            _append_agent_log(
                job,
                5,
                "Agent 5 · Chế Bản & Xuất Bản",
                "Đang đóng gói cấu trúc EPUB gốc, xuất bản Song ngữ & chuyển đổi DOCX",
                "EPUB/DOCX Typesetter",
            )

            if not config.bilingual:
                try:
                    bi_filename = f"{slug}_{lang_tag}_bilingual_{job_id}.epub"
                    bi_out_path = OUTPUTS_DIR / bi_filename
                    await translate_epub_file(
                        input_path=str(input_path_obj),
                        output_path=str(bi_out_path),
                        llm_client=llm_client,
                        bilingual=True,
                        glossary=glossary_list,
                        progress_cb=None,
                        cancel_event=cancel_event,
                    )
                    outputs_map["bilingual"] = f"/api/download/{bi_filename}"
                    job["output_files"]["bilingual"] = bi_filename
                except Exception as bi_exc:
                    logger.warning("Could not create secondary bilingual EPUB: %s", bi_exc)
            else:
                outputs_map["bilingual"] = outputs_map["primary"]
                job["output_files"]["bilingual"] = primary_filename

            try:
                docx_filename = f"{slug}_{lang_tag}_{job_id}.docx"
                docx_out_path = OUTPUTS_DIR / docx_filename
                await asyncio.to_thread(
                    convert_to_docx, str(primary_out_path), str(docx_out_path)
                )
                if docx_out_path.exists():
                    outputs_map["docx"] = f"/api/download/{docx_filename}"
                    job["output_files"]["docx"] = docx_filename
            except Exception as docx_exc:
                logger.warning("Could not convert EPUB to DOCX: %s", docx_exc)

        elif ext == "docx":
            primary_filename = f"{slug}_{lang_tag}_{mode_tag}_{job_id}.docx"
            primary_out_path = OUTPUTS_DIR / primary_filename
            res = await translate_docx_file(
                input_path=str(input_path_obj),
                output_path=str(primary_out_path),
                llm_client=llm_client,
                bilingual=config.bilingual,
                glossary=glossary_list,
                progress_cb=translation_progress_cb,
                cancel_event=cancel_event,
            )
            if res.get("status") == "cancelled" or cancel_event.is_set():
                job["status"] = "cancelled"
                job["message"] = "Đã dừng tiến trình dịch theo yêu cầu."
                return

            job["stage"] = 5
            job["active_agent"] = 5
            job["status"] = "packaging"
            job["progress"] = 95.0
            _append_agent_log(
                job,
                5,
                "Agent 5 · Chế Bản & Xuất Bản",
                "Đang đóng gói ấn phẩm Word (.DOCX) giữ nguyên định dạng gốc & bản Song ngữ",
                "DOCX Typesetter",
            )
            outputs_map["primary"] = f"/api/download/{primary_filename}"
            outputs_map["docx"] = f"/api/download/{primary_filename}"
            job["output_files"]["primary"] = primary_filename
            job["output_files"]["docx"] = primary_filename

            if not config.bilingual:
                try:
                    bi_filename = f"{slug}_{lang_tag}_bilingual_{job_id}.docx"
                    bi_out_path = OUTPUTS_DIR / bi_filename
                    await translate_docx_file(
                        input_path=str(input_path_obj),
                        output_path=str(bi_out_path),
                        llm_client=llm_client,
                        bilingual=True,
                        glossary=glossary_list,
                        progress_cb=None,
                        cancel_event=cancel_event,
                    )
                    outputs_map["bilingual"] = f"/api/download/{bi_filename}"
                    job["output_files"]["bilingual"] = bi_filename
                except Exception as bi_exc:
                    logger.warning("Could not create secondary bilingual DOCX: %s", bi_exc)
            else:
                outputs_map["bilingual"] = outputs_map["primary"]

        elif ext == "pdf":
            base_name = f"{slug}_{lang_tag}_{job_id}"
            res = await translate_pdf_file(
                input_path=str(input_path_obj),
                output_dir=str(OUTPUTS_DIR),
                base_name=base_name,
                llm_client=llm_client,
                bilingual=config.bilingual,
                glossary=glossary_list,
                engine_mode="auto",
                progress_cb=translation_progress_cb,
                cancel_event=cancel_event,
            )
            if res.get("status") == "cancelled" or cancel_event.is_set():
                job["status"] = "cancelled"
                job["message"] = "Đã dừng tiến trình dịch theo yêu cầu."
                return

            job["stage"] = 5
            job["active_agent"] = 5
            job["status"] = "packaging"
            job["progress"] = 96.0
            layout_qa = res.get("layout_qa")
            if isinstance(layout_qa, dict):
                job["layout_qa"] = layout_qa
                rev_pages = layout_qa.get("review_pages") or []
                qa_note = (
                    f" — QA chế bản: {layout_qa.get('rendered', 0)} khung, "
                    f"{layout_qa.get('heavy_shrunk', 0)} co chữ mạnh, {layout_qa.get('overflow', 0)} tràn"
                    + (f" (cần soát trang: {', '.join(str(p) for p in rev_pages[:15])})" if rev_pages else " (không tràn lề)")
                )
            else:
                qa_note = ""
            _append_agent_log(
                job,
                5,
                "Agent 5 · Chế Bản & Xuất Bản",
                f"Hoàn tất tái tạo bố cục PDF (nhúng font Tiếng Việt) & xuất kèm file Word (.DOCX){qa_note}",
                "PDF Layout Engine",
            )

            primary_path = res.get("primary_output") or res.get("mono_pdf")
            mono_path = res.get("mono_pdf")
            bi_path = res.get("bilingual_pdf")
            docx_path = res.get("docx_output")

            if mono_path and Path(mono_path).exists():
                job["output_files"]["mono"] = Path(mono_path).name

            if primary_path and Path(primary_path).exists():
                fn = Path(primary_path).name
                outputs_map["primary"] = f"/api/download/{fn}"
                job["output_files"]["primary"] = fn
            elif mono_path and Path(mono_path).exists():
                fn = Path(mono_path).name
                outputs_map["primary"] = f"/api/download/{fn}"
                job["output_files"]["primary"] = fn

            if bi_path and Path(bi_path).exists():
                fn = Path(bi_path).name
                outputs_map["bilingual"] = f"/api/download/{fn}"
                job["output_files"]["bilingual"] = fn

            if docx_path and Path(docx_path).exists():
                fn = Path(docx_path).name
                outputs_map["docx"] = f"/api/download/{fn}"
                job["output_files"]["docx"] = fn

        else:
            # .txt or .md
            out_ext = "md" if ext == "md" else "txt"
            primary_filename = f"{slug}_{lang_tag}_{mode_tag}_{job_id}.{out_ext}"
            primary_out_path = OUTPUTS_DIR / primary_filename
            res = await translate_txt_file(
                input_path=str(input_path_obj),
                output_path=str(primary_out_path),
                llm_client=llm_client,
                bilingual=config.bilingual,
                glossary=glossary_list,
                progress_cb=translation_progress_cb,
                cancel_event=cancel_event,
            )
            if res.get("status") == "cancelled" or cancel_event.is_set():
                job["status"] = "cancelled"
                job["message"] = "Đã dừng tiến trình dịch theo yêu cầu."
                return

            job["stage"] = 5
            job["active_agent"] = 5
            job["status"] = "packaging"
            job["progress"] = 95.0
            _append_agent_log(
                job,
                5,
                "Agent 5 · Chế Bản & Xuất Bản",
                "Đóng gói bản dịch TXT/Markdown & chuyển đổi sang Microsoft Word (.DOCX)",
                "Document Builder",
            )
            outputs_map["primary"] = f"/api/download/{primary_filename}"
            job["output_files"]["primary"] = primary_filename

            try:
                docx_filename = f"{slug}_{lang_tag}_{job_id}.docx"
                docx_out_path = OUTPUTS_DIR / docx_filename
                await asyncio.to_thread(
                    convert_to_docx, str(primary_out_path), str(docx_out_path)
                )
                if docx_out_path.exists():
                    outputs_map["docx"] = f"/api/download/{docx_filename}"
                    job["output_files"]["docx"] = docx_filename
            except Exception as docx_exc:
                logger.warning("Could not convert TXT/MD to DOCX: %s", docx_exc)

        job["outputs"] = outputs_map

        # Optional: Automatic Audiobook Synthesis right after translation finishes
        if config.auto_audiobook and not cancel_event.is_set():
            job["stage"] = 5
            job["active_agent"] = 5
            job["status"] = "packaging"
            job["progress"] = 97.0
            job["message"] = (
                f"[Sách nói · TTS] Đang tự động thu âm sách nói ({config.tts_provider}/{config.tts_voice})..."
            )
            _persist_job(job, force=True)
            ab_cfg = _build_audiobook_config_from_llm(config)
            try:
                await _run_audiobook_for_job(job_id, ab_cfg, cancel_event=cancel_event)
            except asyncio.CancelledError:
                raise
            except Exception as ab_exc:
                logger.warning("Auto-audiobook failed for job %s (translation preserved): %s", job_id, ab_exc)
                job["audiobook"] = {
                    "status": "failed",
                    "provider": ab_cfg.provider,
                    "voice": ab_cfg.effective_voice(),
                    "rate": ab_cfg.rate,
                    "progress": 0.0,
                    "error": str(ab_exc),
                    "message": f"Tạo sách nói thất bại (bản dịch chữ vẫn an toàn): {ab_exc}",
                    "ffmpeg_available": ffmpeg_available(),
                    "chapters": [],
                    "outputs": {},
                    "output_files": {},
                }
                _append_agent_log(
                    job,
                    5,
                    "Agent 5 · Sách Nói (TTS)",
                    f"Không thể tạo sách nói tự động: {ab_exc}",
                    ab_cfg.effective_voice(),
                )

        if cancel_event.is_set():
            job["status"] = "cancelled"
            job["message"] = "Đã dừng tiến trình theo yêu cầu."
            return

        job["progress"] = 100.0
        job["eta_seconds"] = 0
        job["status"] = "completed"
        job["stage"] = 5
        job["active_agent"] = 5
        job["finished_at"] = time.time()
        elapsed_total = round(job["finished_at"] - job["started_at"], 1)
        job["message"] = (
            f"Hệ thống 5 Agent đã hoàn tất xuất bản '{job['title']}' ({job['format'].upper()}) sang {config.target_lang} trong {elapsed_total}s!"
        )
        _final_q = _update_job_quality(job, llm_client)
        if _final_q["still_untranslated"] > 0 and _final_q["percent_untranslated"] >= 15:
            _qwarn = next((w for w in job["warnings"] if w.startswith("⚠")), "")
            job["message"] = f"{_qwarn} | {job['message']}" if _qwarn else job["message"]
        _append_agent_log(
            job,
            5,
            "Agent 5 · Chế Bản & Xuất Bản",
            f"Hoàn tất toàn bộ dây chuyền xuất bản trong {elapsed_total}s — Sẵn sàng tải về!",
            "Completed",
        )

    except asyncio.CancelledError:
        if cancel_event.is_set() or job.get("status") == "cancelled":
            job["status"] = "cancelled"
        else:
            # Server shutdown / reload killed the task: keep it resumable.
            job["status"] = "interrupted"
            job["message"] = (
                "Tiến trình bị gián đoạn do máy chủ dừng/khởi động lại. "
                "Bấm 'Tiếp tục' (resume) để chạy tiếp."
            )
        job["finished_at"] = time.time()
        raise
    except Exception as exc:
        logger.exception("Job %s failed: %s", job_id, exc)
        job["status"] = "failed"
        job["error"] = str(exc)
        job["message"] = f"Lỗi: {exc}"
        job["finished_at"] = time.time()
    finally:
        _persist_job(job, force=True)


# ============================================================================
# FASTAPI APP & ENDPOINTS
# ============================================================================


@asynccontextmanager
async def _lifespan(app_instance: FastAPI):
    _restore_jobs_from_store()
    persister_task = asyncio.create_task(_job_persister_loop())
    app_instance.state.job_persister = persister_task
    try:
        yield
    finally:
        persister_task.cancel()
        for t in list(JOB_TASKS.values()) + list(AUDIOBOOK_TASKS.values()):
            if not t.done():
                t.cancel()
        # Let cancelled pipelines mark themselves 'interrupted' and persist.
        pending = [t for t in list(JOB_TASKS.values()) + list(AUDIOBOOK_TASKS.values())]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        for job in list(JOBS.values()):
            _persist_job(job, force=True)


app = FastAPI(
    title="AI Book Translator Hub API",
    version="2.6.0",
    description="1-Click Book Search, Auto-Download & Multi-Agent/Multi-Thread AI Book Translation + Audiobook Hub",
    lifespan=_lifespan,
)


ALLOWED_ORIGIN_RE = r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$"

# --- Triển khai trên server -------------------------------------------------
# BTH_ALLOWED_HOSTS: domain được phép truy cập, phân tách bằng dấu phẩy (VD: books.example.com)
# BTH_AUTH_USER / BTH_AUTH_PASSWORD: đăng nhập HTTP Basic cho toàn bộ app (BẮT BUỘC khi mở ra ngoài)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
ALLOWED_HOSTS = {
    h.strip().lower() for h in os.environ.get("BTH_ALLOWED_HOSTS", "").split(",") if h.strip()
}
ALLOW_ANY_HOST = bool(os.environ.get("BTH_ALLOW_REMOTE"))
AUTH_USER = os.environ.get("BTH_AUTH_USER", "admin")
AUTH_PASSWORD = os.environ.get("BTH_AUTH_PASSWORD", "")
PUBLIC_EXEMPT_PATHS = ("/api/ping",)
# Cố ý tắt đăng nhập khi mở ra ngoài (ai có link đều dùng được app). Khi đó cấu hình key/URL bị KHÓA.
DISABLE_AUTH = os.environ.get("BTH_DISABLE_AUTH", "").strip().lower() in ("1", "true", "yes")
# Các trường cho phép đổi key/endpoint LLM & TTS: nếu cho khách ẩn danh đổi, họ chuyển key sang server của họ.
LOCKED_CONFIG_FIELDS = ("api_keys", "gemini_api_keys", "base_url", "gemini_base_url", "tts_api_key", "tts_base_url")

if (ALLOWED_HOSTS or ALLOW_ANY_HOST) and not AUTH_PASSWORD and not DISABLE_AUTH:
    raise RuntimeError(
        "Mở app ra ngoài localhost (BTH_ALLOWED_HOSTS / BTH_ALLOW_REMOTE) bắt buộc phải đặt BTH_AUTH_PASSWORD "
        "(hoặc cố ý đặt BTH_DISABLE_AUTH=1 và truyền key qua BTH_API_KEY)."
    )
if (ALLOWED_HOSTS or ALLOW_ANY_HOST) and not AUTH_PASSWORD:
    logger.warning(
        "App công khai KHÔNG đăng nhập: ai có link cũng tạo job và tốn credit LLM. "
        "Cài đặt key/URL bị khóa, hãy đặt BTH_API_KEY / BTH_BASE_URL bằng biến môi trường."
    )


def _settings_locked() -> bool:
    """Công khai + không đăng nhập => cấm đổi key/endpoint qua API."""
    return bool(ALLOWED_HOSTS or os.environ.get("BTH_ALLOW_REMOTE")) and not AUTH_PASSWORD

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=ALLOWED_ORIGIN_RE,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _host_of(value: str) -> str:
    value = (value or "").strip().lower()
    if value.startswith("["):  # IPv6 dạng [::1]:8088
        return value[1:].split("]")[0]
    return value.split(":")[0]


def _basic_auth_ok(header: str) -> bool:
    if not header.lower().startswith("basic "):
        return False
    try:
        user, _, password = base64.b64decode(header[6:].strip()).decode("utf-8").partition(":")
    except Exception:
        return False
    ok_user = hmac.compare_digest(user.encode(), AUTH_USER.encode())
    ok_pass = hmac.compare_digest(password.encode(), AUTH_PASSWORD.encode())
    return ok_user and ok_pass


@app.get("/api/ping")
async def api_ping() -> Dict[str, Any]:
    return {"ok": True}


@app.middleware("http")
async def block_foreign_origins(request: Request, call_next):
    """Chặn trang web lạ (CSRF / DNS rebinding) và yêu cầu đăng nhập khi chạy trên server."""
    host = _host_of(request.headers.get("host") or "")
    if not os.environ.get("BTH_ALLOW_REMOTE") and host not in LOCAL_HOSTS and host not in ALLOWED_HOSTS:
        return JSONResponse({"detail": "Host không được phép."}, status_code=403)

    if request.method not in ("GET", "HEAD", "OPTIONS") or request.url.path == "/api/settings":
        origin = request.headers.get("origin")
        if origin:
            origin_host = _host_of(origin.split("://", 1)[-1])
            if not re.match(ALLOWED_ORIGIN_RE, origin) and origin_host not in ALLOWED_HOSTS and not (
                os.environ.get("BTH_ALLOW_REMOTE") and origin_host == host
            ):
                return JSONResponse({"detail": "Origin không được phép."}, status_code=403)

    if AUTH_PASSWORD and request.url.path not in PUBLIC_EXEMPT_PATHS and request.method != "OPTIONS":
        if not _basic_auth_ok(request.headers.get("authorization", "")):
            return JSONResponse(
                {"detail": "Cần đăng nhập."},
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="BookTranslatorHub"'},
            )
    return await call_next(request)


class AutoJobRequest(BaseModel):
    query: str
    preferred_format: str = "auto"
    config: Optional[Dict[str, Any]] = None


class FromSearchJobRequest(BaseModel):
    book: Dict[str, Any]
    config: Optional[Dict[str, Any]] = None


@app.get("/api/health")
async def api_health() -> Dict[str, Any]:
    info = _llm_effective_info(GLOBAL_SETTINGS)
    ready, hint = True, ""
    try:
        _ensure_llm_configured(GLOBAL_SETTINGS)
    except HTTPException:
        ready = False
        hint = (
            f"Chưa cấu hình API key cho '{GLOBAL_SETTINGS.provider}': dịch sẽ bị từ chối. "
            "Đặt BTH_API_KEY (và BTH_BASE_URL, BTH_MODEL nếu cần) rồi Redeploy, hoặc nhập key trong Cài đặt."
        )
    if ready and info["provider"] == "google_free":
        hint = "Đang dùng Google Translate miễn phí: chất lượng thấp, có thể trả nguyên văn."
    return {
        "ok": True,
        "llm": {
            "ready": ready,
            "provider": info["provider"],
            "configured_provider": GLOBAL_SETTINGS.provider,
            "model": info["model"],
            "message": hint,
        },
        "service": "AI Book Translator Hub",
        "cache_stats": default_cache.get_stats(),
        "active_jobs": sum(
            1
            for j in JOBS.values()
            if j["status"]
            in ("queued", "searching", "downloading", "extracting_glossary", "translating", "packaging")
        ),
    }


@app.get("/api/settings")
async def api_get_settings() -> Dict[str, Any]:
    data = _mask_settings(GLOBAL_SETTINGS.model_dump())
    # Provide UI friendly alias as well
    data["ui_provider"] = "gtx" if data["provider"] == "google_free" else data["provider"]
    data["settings_locked"] = _settings_locked()
    data["cache_stats"] = default_cache.get_stats()
    return {"ok": True, "settings": data}


@app.post("/api/settings")
async def api_save_settings(payload: Dict[str, Any]) -> Dict[str, Any]:
    global GLOBAL_SETTINGS
    if _settings_locked():
        raise HTTPException(
            status_code=403,
            detail="Cài đặt key/endpoint đang bị khóa trên server công khai không đăng nhập. "
            "Đặt BTH_API_KEY / BTH_BASE_URL bằng biến môi trường.",
        )
    merged = _merge_job_config(payload)
    GLOBAL_SETTINGS = merged
    _save_settings(GLOBAL_SETTINGS)
    data = _mask_settings(GLOBAL_SETTINGS.model_dump())
    data["ui_provider"] = "gtx" if data["provider"] == "google_free" else data["provider"]
    return {
        "ok": True,
        "message": "Đã lưu cấu hình AI & API Key thành công!",
        "settings": data,
    }


@app.post("/api/settings/test")
async def api_test_settings(payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cfg = _merge_job_config(payload) if payload else GLOBAL_SETTINGS
    client = TranslationLLMClient(config=cfg, cache=default_cache)
    res = await client.test_connection()
    return res


@app.get("/api/settings/models")
async def api_get_models() -> Dict[str, Any]:
    client = TranslationLLMClient(config=GLOBAL_SETTINGS, cache=default_cache)
    return await client.discover_available_models()


@app.post("/api/settings/models")
async def api_discover_models(payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cfg = _merge_job_config(payload) if payload else GLOBAL_SETTINGS
    client = TranslationLLMClient(config=cfg, cache=default_cache)
    return await client.discover_available_models()



@app.get("/api/search")
async def api_search_books(
    q: str = Query(..., min_length=1, description="Tên sách hoặc tác giả cần tìm"),
    limit: int = Query(25, ge=1, le=50),
) -> Dict[str, Any]:
    results = await search_books(q.strip(), limit=limit)
    return {
        "ok": True,
        "query": q.strip(),
        "count": len(results),
        "results": [r.model_dump() for r in results],
    }


@app.get("/api/discover")
async def api_discover_book(
    q: str = Query(..., min_length=2, max_length=200, description="Tên sách / tác giả / ISBN"),
    lang: str = Query("vi", max_length=8),
    country: str = Query("VN", min_length=2, max_length=2),
) -> Dict[str, Any]:
    """Tra cứu THÔNG TIN sách (ấn bản, bản dịch, cách kiếm hợp pháp: mua/mượn/bản mở)."""
    result = await discover_book(q.strip(), target_lang=lang.split("-")[0].lower(), country=country.upper())
    return {"ok": True, **result}


@app.post("/api/jobs/auto")
async def api_start_auto_job(req: AutoJobRequest) -> Dict[str, Any]:
    query = req.query.strip()
    if not query:
        raise HTTPException(status_code=400, detail="Vui lòng nhập tên sách cần tìm và dịch.")

    cfg = _merge_job_config(req.config)
    _ensure_llm_configured(cfg)
    job = _create_job_record(
        title=query,
        fmt=req.preferred_format,
        config=cfg,
        source_type="auto_search",
        query=query,
    )
    task = asyncio.create_task(
        _execute_translation_pipeline(
            job_id=job["id"],
            input_file_path=None,
            config=cfg,
            auto_query=query,
            preferred_format=req.preferred_format,
        )
    )
    JOB_TASKS[job["id"]] = task
    return {"ok": True, "job_id": job["id"], "job": job}


@app.post("/api/jobs/from-search")
async def api_start_from_search_job(req: FromSearchJobRequest) -> Dict[str, Any]:
    try:
        book = BookSearchResult(**req.book)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Dữ liệu sách không hợp lệ: {exc}")

    cfg = _merge_job_config(req.config)
    _ensure_llm_configured(cfg)
    job = _create_job_record(
        title=book.title,
        fmt=book.format,
        config=cfg,
        source_type="selected_search",
        query=book.title,
    )
    task = asyncio.create_task(
        _execute_translation_pipeline(
            job_id=job["id"],
            input_file_path=None,
            config=cfg,
            book_candidate=book,
        )
    )
    JOB_TASKS[job["id"]] = task
    return {"ok": True, "job_id": job["id"], "job": job}


@app.post("/api/jobs/upload")
async def api_start_upload_job(
    file: UploadFile = File(...),
    config: Optional[str] = Form(default=None),
) -> Dict[str, Any]:
    if not file.filename:
        raise HTTPException(status_code=400, detail="File tải lên không hợp lệ.")

    ext = Path(file.filename).suffix.lower().lstrip(".")
    if ext not in ("epub", "docx", "pdf", "txt", "md"):
        raise HTTPException(
            status_code=400,
            detail=f"Định dạng .{ext} chưa được hỗ trợ. Hãy chọn file .epub, .docx, .pdf, .txt hoặc .md.",
        )

    cfg_override = {}
    if config:
        try:
            cfg_override = json.loads(config)
        except Exception:
            pass
    cfg = _merge_job_config(cfg_override)
    _ensure_llm_configured(cfg)

    safe_name = f"{_sanitize_slug(Path(file.filename).stem)}_{uuid.uuid4().hex[:6]}.{ext}"
    saved_path = DOWNLOADS_DIR / safe_name
    written = 0
    try:
        with open(saved_path, "wb") as f_out:
            while chunk := await file.read(1024 * 1024):
                written += len(chunk)
                if written > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="File vượt quá giới hạn 200MB.")
                f_out.write(chunk)
    except HTTPException:
        saved_path.unlink(missing_ok=True)
        raise

    job = _create_job_record(
        title=Path(file.filename).stem,
        fmt=ext,
        config=cfg,
        source_type="upload",
        query=file.filename,
    )
    task = asyncio.create_task(
        _execute_translation_pipeline(
            job_id=job["id"],
            input_file_path=str(saved_path),
            config=cfg,
        )
    )
    JOB_TASKS[job["id"]] = task
    return {"ok": True, "job_id": job["id"], "job": job}


HEAVY_JOB_FIELDS = ("previews", "agent_logs", "glossary", "brief", "learned_terms", "config_dump")


@app.get("/api/jobs")
async def api_list_jobs(active: Optional[str] = Query(default=None)) -> Dict[str, Any]:
    """Danh sách job (rút gọn). Job `active` được trả đầy đủ để giao diện không phải tải cả MB mỗi lần poll."""
    sorted_jobs = sorted(
        JOBS.values(), key=lambda x: x.get("created_at", 0), reverse=True
    )[:MAX_LISTED_JOBS]
    result = [
        j if j.get("id") == active else {k: v for k, v in j.items() if k not in HEAVY_JOB_FIELDS}
        for j in sorted_jobs
    ]
    return {"ok": True, "jobs": result}


@app.get("/api/jobs/{job_id}")
async def api_get_job(job_id: str) -> Dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình dịch này.")
    return {"ok": True, "job": job}


@app.post("/api/jobs/{job_id}/cancel")
async def api_cancel_job(job_id: str) -> Dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình dịch này.")
    if job["status"] in ("completed", "failed", "cancelled", "interrupted"):
        return {"ok": True, "job": job}
    ev = JOB_CANCEL_EVENTS.get(job_id)
    if ev:
        ev.set()
    task = JOB_TASKS.get(job_id)
    if task and not task.done():
        task.cancel()
    job["status"] = "cancelled"
    job["finished_at"] = time.time()
    job["message"] = "Đã dừng tiến trình dịch theo yêu cầu."
    _persist_job(job, force=True)
    return {"ok": True, "job": job}


@app.post("/api/jobs/{job_id}/resume")
async def api_resume_job(job_id: str) -> Dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình dịch này.")
    if job["status"] not in ("interrupted", "failed", "cancelled"):
        raise HTTPException(
            status_code=409,
            detail="Chỉ có thể tiếp tục tiến trình bị gián đoạn, thất bại hoặc đã hủy.",
        )
    task = JOB_TASKS.get(job_id)
    if task and not task.done():
        raise HTTPException(status_code=409, detail="Tiến trình vẫn đang chạy.")
    input_file_path = job.get("input_file_path")
    if not input_file_path or not Path(input_file_path).is_file():
        raise HTTPException(
            status_code=400,
            detail="Không tìm thấy file sách gốc (có thể chưa tải xong hoặc đã bị xóa). "
            "Hãy tạo tiến trình mới.",
        )

    cfg = _cfg_from_job(job)
    _ensure_llm_configured(cfg)
    cfg.pause_for_glossary = False
    saved_glossary = list(job.get("glossary") or [])
    untranslated_heuristic_count = sum(
        1
        for g in saved_glossary
        if isinstance(g, dict)
        and (g.get("src") or "").strip().lower() == (g.get("dst") or "").strip().lower()
        and not re.fullmatch(r"[A-Z0-9&\-\/\.]{2,15}s?", (g.get("src") or "").strip())
    )
    if saved_glossary and untranslated_heuristic_count >= max(3, len(saved_glossary) // 3):
        logger.info(
            "Discarding polluted heuristic glossary (%d/%d untranslated entries) on resume for job %s; re-running Agent 2.",
            untranslated_heuristic_count,
            len(saved_glossary),
            job_id,
        )
        saved_glossary = []
        job["glossary"] = []
    if saved_glossary:
        cfg.auto_glossary = False
        cfg.custom_glossary = saved_glossary
    else:
        cfg.auto_glossary = True

    JOB_CANCEL_EVENTS[job_id] = asyncio.Event()
    JOB_GLOSSARY_EVENTS[job_id] = asyncio.Event()
    now = time.time()
    job["status"] = "translating"
    job["stage"] = max(1, min(int(job.get("stage") or 1), 3))
    job["error"] = None
    job["finished_at"] = None
    job["started_at"] = now
    job["message"] = "[Resume] Đang tiếp tục tiến trình — các đoạn đã dịch sẽ lấy từ bộ nhớ đệm..."
    _append_agent_log(
        job,
        3,
        "Agent 3 · Dịch Đa Luồng",
        "Tiếp tục tiến trình từ file gốc đã lưu (đoạn đã dịch lấy từ cache)",
        "Resume",
    )
    _persist_job(job, force=True)
    JOB_TASKS[job_id] = asyncio.create_task(
        _execute_translation_pipeline(
            job_id=job_id,
            input_file_path=input_file_path,
            config=cfg,
        )
    )
    return {"ok": True, "job": job}


@app.delete("/api/jobs/{job_id}")
async def api_delete_job(job_id: str) -> Dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình dịch này.")
    if job["status"] not in FINISHED_STATUSES:
        raise HTTPException(status_code=409, detail="Tiến trình đang chạy, hãy hủy trước khi xóa.")
    task = JOB_TASKS.get(job_id)
    if task and not task.done():
        raise HTTPException(status_code=409, detail="Tiến trình vẫn đang chạy.")
    ab_task = AUDIOBOOK_TASKS.get(job_id)
    if ab_task and not ab_task.done():
        raise HTTPException(status_code=409, detail="Tiến trình tạo sách nói đang chạy, hãy dừng trước khi xóa.")

    removed_files: List[str] = []
    outputs_root = OUTPUTS_DIR.resolve()
    all_output_names = list((job.get("output_files") or {}).values())
    ab_data = job.get("audiobook")
    if isinstance(ab_data, dict):
        all_output_names.extend(list((ab_data.get("output_files") or {}).values()))
    for fname in all_output_names:
        try:
            target = (OUTPUTS_DIR / str(fname)).resolve()
            if target.parent == outputs_root and target.is_file():
                target.unlink()
                removed_files.append(target.name)
        except Exception as exc:
            logger.warning("Could not remove output %s: %s", fname, exc)
    try:
        ab_dir = (OUTPUTS_DIR / "audiobooks" / job_id).resolve()
        if ab_dir.parent == (outputs_root / "audiobooks") and ab_dir.is_dir():
            shutil.rmtree(ab_dir, ignore_errors=True)
    except Exception as exc:
        logger.warning("Could not remove audiobook dir for %s: %s", job_id, exc)

    JOBS.pop(job_id, None)
    JOB_TASKS.pop(job_id, None)
    JOB_CANCEL_EVENTS.pop(job_id, None)
    JOB_GLOSSARY_EVENTS.pop(job_id, None)
    AUDIOBOOK_TASKS.pop(job_id, None)
    AUDIOBOOK_CANCEL_EVENTS.pop(job_id, None)
    _JOB_LAST_SAVE.pop(job_id, None)
    _JOB_LAST_STATUS.pop(job_id, None)
    try:
        jobs_store.delete_job(job_id)
    except Exception as exc:
        logger.warning("Could not delete job %s from store: %s", job_id, exc)
    return {"ok": True, "deleted": job_id, "removed_files": removed_files}


@app.get("/api/download/{filename}")
async def api_download_output(filename: str) -> FileResponse:
    safe_fn = Path(filename).name
    file_path = OUTPUTS_DIR / safe_fn
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File kết quả không tồn tại hoặc đã bị xóa.")
    return FileResponse(
        path=str(file_path),
        filename=safe_fn,
        media_type="application/octet-stream",
    )


class GlossaryUpdateRequest(BaseModel):
    glossary: List[Dict[str, str]] = Field(default_factory=list)


class PreviewSegmentUpdateRequest(BaseModel):
    index: Optional[int] = None
    src: str
    dst: str


class PreviewSegmentRepolishRequest(BaseModel):
    index: Optional[int] = None
    src: str
    draft: str = ""
    instruction: str = ""


class QuickTranslateRequest(BaseModel):
    text: str
    config: Optional[Dict[str, Any]] = None


def _store_segment_override_in_cache(
    job: Dict[str, Any], src_text: str, dst_text: str
) -> None:
    cfg = _cfg_from_job(job)
    client = TranslationLLMClient(config=cfg, cache=default_cache)
    tr_override = cfg.agent_translator_model or None
    provider = client._effective_provider(model_override=tr_override)
    model = client._effective_model(model_override=tr_override)
    ed_tag = f"+ed:{cfg.agent_editor_model or model}" if cfg.enable_editor_agent else ""
    cache_model_key = f"{model}{ed_tag}"
    default_cache.set(
        src_text=src_text,
        dst_text=dst_text,
        target_lang=cfg.target_lang,
        provider=provider,
        model=cache_model_key,
    )
    default_cache.set(
        src_text=src_text,
        dst_text=dst_text,
        target_lang=cfg.target_lang,
        provider="manual_override",
        model="editor_override",
    )


@app.put("/api/jobs/{job_id}/glossary")
async def api_update_job_glossary(
    job_id: str, req: GlossaryUpdateRequest
) -> Dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình dịch này.")
    cleaned: List[Dict[str, str]] = []
    for item in req.glossary or []:
        s = str(item.get("src") or "").strip()
        d = str(item.get("dst") or "").strip()
        n = str(item.get("note") or "").strip()
        if s and d:
            cleaned.append({"src": s, "dst": d, "note": n})
    job["glossary"] = cleaned
    _append_agent_log(
        job,
        2,
        "Agent 2 · Kỹ Sư Thuật Ngữ",
        f"Đã cập nhật bảng thuật ngữ ({len(cleaned)} mục)",
        "Glossary Editor",
    )
    return {"ok": True, "glossary": cleaned, "job": job}


@app.post("/api/jobs/{job_id}/glossary/approve")
async def api_approve_job_glossary(
    job_id: str, req: Optional[GlossaryUpdateRequest] = None
) -> Dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình dịch này.")
    if req and req.glossary is not None:
        cleaned = [
            {
                "src": str(it.get("src") or "").strip(),
                "dst": str(it.get("dst") or "").strip(),
                "note": str(it.get("note") or "").strip(),
            }
            for it in req.glossary
            if str(it.get("src") or "").strip() and str(it.get("dst") or "").strip()
        ]
        job["glossary"] = cleaned

    ev = JOB_GLOSSARY_EVENTS.get(job_id)
    if ev:
        ev.set()
    _append_agent_log(
        job,
        2,
        "Agent 2 · Kỹ Sư Thuật Ngữ",
        f"Người dùng đã duyệt {len(job.get('glossary') or [])} thuật ngữ — Bàn giao cho Agent 3 bắt đầu dịch!",
        "Approved",
    )
    return {"ok": True, "job": job}


class BriefUpdateRequest(BaseModel):
    brief: str = ""


@app.put("/api/jobs/{job_id}/brief")
async def api_update_job_brief(job_id: str, req: BriefUpdateRequest) -> Dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình dịch này.")
    job["brief"] = (req.brief or "").strip()
    _append_agent_log(
        job,
        2,
        "Agent 2 · Kỹ Sư Thuật Ngữ",
        f"Người dùng đã cập nhật BOOK BRIEF ({len(job['brief'])} ký tự) — sẽ áp dụng cho các đoạn dịch/đóng gói tiếp theo.",
        "Updated",
    )
    return {"ok": True, "brief": job["brief"], "job": job}


@app.post("/api/jobs/{job_id}/previews/update")
async def api_update_preview_segment(
    job_id: str, req: PreviewSegmentUpdateRequest
) -> Dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình dịch này.")
    src_clean = (req.src or "").strip()
    dst_clean = (req.dst or "").strip()
    if not src_clean or not dst_clean:
        raise HTTPException(status_code=400, detail="Nội dung đoạn văn không được để trống.")

    updated_item = None
    for p in job.get("previews") or []:
        if (req.index is not None and p.get("index") == req.index) or p.get("src") == src_clean:
            if not p.get("draft"):
                p["draft"] = p.get("dst", "")
            p["dst"] = dst_clean
            p["was_edited"] = True
            p["editor_model"] = "Sửa thủ công (Inline Edit)"
            updated_item = p
            break

    _store_segment_override_in_cache(job, src_clean, dst_clean)
    _append_agent_log(
        job,
        4,
        "Agent 4 · Hiệu Đính Trực Tiếp",
        f"Đã lưu bản sửa tay cho đoạn #{req.index or '?'} vào Bộ nhớ đệm xuất bản",
        "Inline Editor",
    )
    return {"ok": True, "preview": updated_item, "job": job}


@app.post("/api/jobs/{job_id}/previews/repolish")
async def api_repolish_preview_segment(
    job_id: str, req: PreviewSegmentRepolishRequest
) -> Dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình dịch này.")
    src_clean = (req.src or "").strip()
    if not src_clean:
        raise HTTPException(status_code=400, detail="Không tìm thấy đoạn văn gốc.")

    cfg = _cfg_from_job(job)
    client = TranslationLLMClient(config=cfg, cache=default_cache)
    client.book_brief = str(job.get("brief") or "")
    polished = await client.polish_single_segment(
        src_text=src_clean,
        draft_text=req.draft or "",
        instruction=req.instruction or "",
        glossary=job.get("glossary") or [],
    )
    ed_model = cfg.agent_editor_model or cfg.model

    updated_item = None
    for p in job.get("previews") or []:
        if (req.index is not None and p.get("index") == req.index) or p.get("src") == src_clean:
            if not p.get("draft"):
                p["draft"] = req.draft or p.get("dst", "")
            p["dst"] = polished
            p["was_edited"] = True
            p["editor_model"] = ed_model
            updated_item = p
            break

    job["edited_chunks"] = int(job.get("edited_chunks", 0)) + 1
    _store_segment_override_in_cache(job, src_clean, polished)
    _append_agent_log(
        job,
        4,
        "Agent 4 · Tổng Biên Tập",
        f"Đã chuốt lại đoạn #{req.index or '?'} theo yêu cầu trực tiếp",
        ed_model,
    )
    return {"ok": True, "polished": polished, "preview": updated_item, "job": job}


@app.post("/api/jobs/{job_id}/repackage")
async def api_repackage_job(job_id: str) -> Dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình dịch này.")
    if job["status"] not in ("completed", "failed", "cancelled"):
        raise HTTPException(status_code=409, detail="Tiến trình đang chạy, chưa thể đóng gói lại.")
    input_file_path = job.get("input_file_path")
    if not input_file_path or not Path(input_file_path).exists():
        raise HTTPException(
            status_code=400,
            detail="Không tìm thấy file sách gốc để đóng gói lại.",
        )

    cfg = _cfg_from_job(
        job,
        pause_for_glossary=False,
        auto_glossary=False,
        custom_glossary=list(job.get("glossary") or []),
    )

    JOB_CANCEL_EVENTS[job_id] = asyncio.Event()
    job["status"] = "packaging"
    job["stage"] = 5
    job["active_agent"] = 5
    job["message"] = "[Agent 5 · Re-export] Đang đóng gói lại ấn phẩm với các đoạn văn vừa hiệu đính..."
    _append_agent_log(
        job,
        5,
        "Agent 5 · Chế Bản & Xuất Bản",
        "Đang kết xuất lại toàn bộ file xuất bản từ Bộ nhớ đệm & bản hiệu đính mới nhất",
        "Re-Packager",
    )

    task = asyncio.create_task(
        _execute_translation_pipeline(
            job_id=job_id,
            input_file_path=input_file_path,
            config=cfg,
        )
    )
    JOB_TASKS[job_id] = task
    return {"ok": True, "job": job}


@app.post("/api/translate/quick")
async def api_quick_translate(req: QuickTranslateRequest) -> Dict[str, Any]:
    raw_text = (req.text or "").strip()
    if not raw_text:
        raise HTTPException(status_code=400, detail="Vui lòng nhập đoạn văn hoặc chương cần dịch.")

    t0 = time.perf_counter()
    cfg = _merge_job_config(req.config)
    _ensure_llm_configured(cfg)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", raw_text) if p.strip()]
    if not paragraphs:
        paragraphs = [raw_text]

    # Step 1: Extract mini glossary if auto_glossary is enabled and text is long enough
    client_no_ed = TranslationLLMClient(
        config=cfg.model_copy(update={"enable_editor_agent": False}),
        cache=default_cache,
    )
    glossary = list(cfg.custom_glossary or [])
    if cfg.auto_glossary and len(raw_text) > 250:
        try:
            extracted = await client_no_ed.extract_glossary(raw_text[:8000], max_terms=15)
            existing = {g.get("src", "").lower() for g in glossary}
            for item in extracted:
                if item.get("src", "").lower() not in existing:
                    glossary.append(item)
        except Exception:
            pass

    # Step 2: Agent 3 draft translation
    draft_paragraphs = await client_no_ed.translate_batch(paragraphs, glossary=glossary)
    draft_text = "\n\n".join(draft_paragraphs)

    # Step 3: Agent 4 literary refinement (if enabled)
    polished_paragraphs = draft_paragraphs
    if cfg.enable_editor_agent:
        client_ed = TranslationLLMClient(config=cfg, cache=default_cache)
        polished_paragraphs = await client_ed.refine_batch_with_editor(
            paragraphs, draft_paragraphs, glossary
        )
    polished_text = "\n\n".join(polished_paragraphs)
    elapsed_s = round(time.perf_counter() - t0, 2)

    return {
        "ok": True,
        "draft": draft_text,
        "polished": polished_text,
        "glossary": glossary,
        "paragraphs_count": len(paragraphs),
        "translator_model": cfg.agent_translator_model or cfg.model,
        "editor_model": cfg.agent_editor_model or cfg.model if cfg.enable_editor_agent else None,
        "elapsed_seconds": elapsed_s,
    }


# ============================================================================
# AUDIOBOOK (SÁCH NÓI) ENGINE & ENDPOINTS
# ============================================================================


def _build_audiobook_config_from_llm(
    cfg: LLMConfig, override: Optional[Dict[str, Any]] = None
) -> AudiobookConfig:
    data: Dict[str, Any] = {
        "provider": cfg.tts_provider or "edge",
        "voice": cfg.tts_voice or "vi-VN-HoaiMyNeural",
        "model": cfg.tts_model or "",
        "api_key": cfg.tts_api_key or "",
        "base_url": cfg.tts_base_url or "",
        "azure_region": getattr(cfg, "tts_azure_region", "eastasia") or "eastasia",
        "vbee_app_id": getattr(cfg, "tts_vbee_app_id", "") or "",
        "rate": cfg.tts_rate or 0.95,
        "target_lang_code": cfg.target_lang_code or "vi",
        "clean_script": cfg.tts_clean_script,
        "strip_citations": cfg.tts_strip_citations,
        "strip_english_gloss": getattr(cfg, "tts_strip_english_gloss", False),
        "narration_mood": getattr(cfg, "tts_narration_mood", "storytelling") or "storytelling",
        "pacing": getattr(cfg, "tts_pacing", "standard") or "standard",
        "mastering": getattr(cfg, "tts_mastering", "studio") or "studio",
        "chapter_chime": getattr(cfg, "tts_chapter_chime", True),
    }
    if override and isinstance(override, dict):
        ov = dict(override)
        if _settings_locked():
            ov.pop("api_key", None)
            ov.pop("base_url", None)
        if "api_key" in ov:
            ov["api_key"] = _unmask_single_key(
                ov["api_key"], str(GLOBAL_SETTINGS.tts_api_key or "")
            )
        # If switching to a different TTS provider without explicit model/base_url/voice,
        # clear stale fields from the previous provider so the new provider uses its own defaults.
        new_prov = str(ov.get("provider") or "").strip().lower()
        old_prov = str(data.get("provider") or "edge").strip().lower()
        if new_prov and new_prov != old_prov:
            if not ov.get("model"):
                data["model"] = ""
            if not ov.get("base_url"):
                data["base_url"] = ""
            if not ov.get("voice"):
                data["voice"] = ""
        for k in (
            "provider",
            "voice",
            "model",
            "api_key",
            "base_url",
            "azure_region",
            "vbee_app_id",
            "rate",
            "pitch",
            "target_lang_code",
            "clean_script",
            "strip_citations",
            "strip_english_gloss",
            "announce_chapters",
            "narration_mood",
            "pacing",
            "mastering",
            "chapter_chime",
            "export_m4b",
            "export_chapter_zip",
            "chapter_indices",
            "resume",
            "generate_sync",
            "concurrency",
            "style_instruction",
            "voice_casting",
            "pronunciation_dict",
            "intro_outro",
        ):
            if k in ov and ov[k] is not None:
                data[k] = ov[k]
    return AudiobookConfig(**data)


def _pick_audiobook_source_paths(job: Dict[str, Any]) -> List[Path]:
    """Return ordered list of existing translated output files suitable for audiobook narration."""
    out_files = job.get("output_files") or {}
    candidates: List[str] = []
    mono_fn = out_files.get("mono")
    primary_fn = out_files.get("primary")
    docx_fn = out_files.get("docx")
    bi_fn = out_files.get("bilingual")
    # Prefer dedicated mono (target-language-only) output when present (critical for bilingual PDFs)
    if mono_fn:
        candidates.append(mono_fn)
    if job.get("bilingual") and str(job.get("format") or "").lower() == "pdf" and docx_fn:
        candidates.extend([docx_fn, primary_fn, bi_fn])
    else:
        candidates.extend([primary_fn, docx_fn, bi_fn])

    outputs_root = OUTPUTS_DIR.resolve()
    found: List[Path] = []
    seen = set()
    for fn in candidates:
        if not fn:
            continue
        p = (OUTPUTS_DIR / Path(str(fn)).name).resolve()
        if p.parent == outputs_root and p.is_file() and str(p) not in seen:
            seen.add(str(p))
            found.append(p)
    return found


def _pick_audiobook_source_path(job: Dict[str, Any]) -> Optional[Path]:
    """Select the cleanest target-language-only translated file for audiobook narration."""
    paths = _pick_audiobook_source_paths(job)
    return paths[0] if paths else None


async def _run_audiobook_for_job(
    job_id: str,
    ab_cfg: AudiobookConfig,
    *,
    cancel_event: Optional[asyncio.Event] = None,
) -> Dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        raise RuntimeError("Không tìm thấy tiến trình dịch.")

    src_paths = _pick_audiobook_source_paths(job)
    if not src_paths:
        raise RuntimeError(
            "Không tìm thấy file bản dịch đã xuất để tạo sách nói. Hãy dịch hoàn tất trước."
        )
    src_path = src_paths[0]
    fallback_src_paths = [str(p) for p in src_paths[1:]]

    slug = _sanitize_slug(job.get("title") or "book")
    lang_tag = (job.get("target_lang_code") or ab_cfg.target_lang_code or "vi").lower()
    cover_source = job.get("input_file_path") if job.get("input_file_path") and Path(str(job["input_file_path"])).is_file() else str(src_path)

    prev_ab = job.get("audiobook") if isinstance(job.get("audiobook"), dict) else {}
    keep_chapters = (
        list(prev_ab.get("chapters") or [])
        if (ab_cfg.resume and prev_ab.get("config_fingerprint") == ab_cfg.audio_fingerprint())
        else []
    )
    ab_state: Dict[str, Any] = {
        "status": "extracting",
        "provider": ab_cfg.provider,
        "model": ab_cfg.effective_model(),
        "voice": ab_cfg.effective_voice(),
        "rate": ab_cfg.rate,
        "narration_mood": ab_cfg.narration_mood,
        "pacing": ab_cfg.pacing,
        "mastering": ab_cfg.mastering,
        "chapter_chime": ab_cfg.chapter_chime,
        "clean_script": ab_cfg.clean_script,
        "strip_citations": ab_cfg.strip_citations,
        "strip_english_gloss": ab_cfg.strip_english_gloss,
        "config_fingerprint": ab_cfg.audio_fingerprint(),
        "progress": 0.0,
        "done_chunks": 0,
        "total_chunks": 0,
        "chapters_done": sum(1 for c in keep_chapters if c.get("status") == "ready"),
        "total_chapters": len(keep_chapters),
        "current_chapter": "",
        "eta_seconds": None,
        "total_duration_sec": float(prev_ab.get("total_duration_sec") or 0.0) if keep_chapters else 0.0,
        "ffmpeg_available": ffmpeg_available(),
        "chapters": keep_chapters,
        "outputs": dict(prev_ab.get("outputs") or {}) if keep_chapters else {},
        "output_files": dict(prev_ab.get("output_files") or {}) if keep_chapters else {},
        "error": None,
        "started_at": time.time(),
        "finished_at": None,
        "message": "Đang khởi tạo tiến trình tạo sách nói...",
    }
    job["audiobook"] = ab_state
    _append_agent_log(
        job,
        5,
        "Agent 5 · Sách Nói (TTS)",
        f"Bắt đầu tạo sách nói ({ab_cfg.provider} · {ab_cfg.effective_voice()} · {ab_cfg.rate}x)",
        ab_cfg.effective_model(),
    )
    _persist_job(job, force=True)

    def on_progress(payload: Dict[str, Any]) -> None:
        ab_state.update(payload)
        _persist_job(job)

    tts_cache = AudioChunkCache(str(STORAGE_DIR / "tts_cache"))
    fallback_openai_key = (GLOBAL_SETTINGS.api_keys[0] if GLOBAL_SETTINGS.api_keys else "")
    fallback_openai_base = str(GLOBAL_SETTINGS.base_url or "")
    fallback_gemini_key = (
        GLOBAL_SETTINGS.gemini_api_keys[0] if GLOBAL_SETTINGS.gemini_api_keys else ""
    )
    fallback_gemini_base = str(GLOBAL_SETTINGS.gemini_base_url or "")

    try:
        res = await build_audiobook(
            input_path=str(src_path),
            outputs_dir=str(OUTPUTS_DIR),
            job_id=job_id,
            book_title=str(job.get("title") or "Audiobook"),
            slug=slug,
            lang_tag=lang_tag,
            config=ab_cfg,
            fallback_input_paths=fallback_src_paths,
            cover_source_path=cover_source,
            cache=tts_cache,
            fallback_openai_key=fallback_openai_key,
            fallback_openai_base_url=fallback_openai_base,
            fallback_gemini_key=fallback_gemini_key,
            fallback_gemini_base_url=fallback_gemini_base,
            progress_cb=on_progress,
            cancel_event=cancel_event,
        )
        if res.get("status") == "cancelled" or (cancel_event and cancel_event.is_set()):
            ab_state["status"] = "cancelled"
            ab_state["finished_at"] = time.time()
            ab_state["message"] = "Đã dừng quá trình tạo sách nói theo yêu cầu."
            _persist_job(job, force=True)
            return ab_state

        ab_state.update(res)
        ab_state["finished_at"] = time.time()
        # Expose audiobook links in job["outputs"] too for convenience
        outputs_map = job.setdefault("outputs", {})
        for k_src, k_dst in (
            ("mp3", "audiobook_mp3"),
            ("m4b", "audiobook_m4b"),
            ("chapters_zip", "audiobook_zip"),
        ):
            if res.get("outputs", {}).get(k_src):
                outputs_map[k_dst] = res["outputs"][k_src]
        _append_agent_log(
            job,
            5,
            "Agent 5 · Sách Nói (TTS)",
            ab_state.get("message") or "Đã xuất bản sách nói hoàn tất!",
            ab_cfg.effective_voice(),
        )
        _persist_job(job, force=True)
        return ab_state
    except asyncio.CancelledError:
        if cancel_event and cancel_event.is_set():
            ab_state["status"] = "cancelled"
            ab_state["message"] = "Đã dừng tạo sách nói theo yêu cầu."
        else:
            ab_state["status"] = "interrupted"
            ab_state["message"] = "Quá trình tạo sách nói bị gián đoạn — bấm Tạo lại để tiếp tục từ cache."
        ab_state["finished_at"] = time.time()
        _persist_job(job, force=True)
        raise
    except Exception as exc:
        logger.exception("Audiobook generation failed for job %s: %s", job_id, exc)
        ab_state["status"] = "failed"
        ab_state["error"] = str(exc)
        ab_state["finished_at"] = time.time()
        ab_state["message"] = f"Lỗi tạo sách nói: {exc}"
        _append_agent_log(
            job,
            5,
            "Agent 5 · Sách Nói (TTS)",
            f"Lỗi tạo sách nói: {exc}",
            ab_cfg.effective_voice(),
        )
        _persist_job(job, force=True)
        raise


class AudiobookRequest(BaseModel):
    provider: Optional[str] = None
    voice: Optional[str] = None
    model: Optional[str] = None
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    azure_region: Optional[str] = None
    vbee_app_id: Optional[str] = None
    rate: Optional[float] = None
    pitch: Optional[str] = None
    target_lang_code: Optional[str] = None
    clean_script: Optional[bool] = None
    strip_citations: Optional[bool] = None
    strip_english_gloss: Optional[bool] = None
    announce_chapters: Optional[bool] = None
    narration_mood: Optional[str] = None
    pacing: Optional[str] = None
    mastering: Optional[str] = None
    chapter_chime: Optional[bool] = None
    export_m4b: Optional[bool] = None
    export_chapter_zip: Optional[bool] = None
    chapter_indices: Optional[List[int]] = None
    resume: Optional[bool] = None
    generate_sync: Optional[bool] = None
    concurrency: Optional[int] = None
    style_instruction: Optional[str] = None
    voice_casting: Optional[Dict[str, str]] = None
    pronunciation_dict: Optional[List[Dict[str, str]]] = None
    intro_outro: Optional[bool] = None


class AudiobookPrefsRequest(BaseModel):
    voice_casting: Dict[str, str] = Field(default_factory=dict)
    pronunciation_dict: List[Dict[str, str]] = Field(default_factory=list)


class AudiobookRegenSegmentRequest(BaseModel):
    segment_index: int = Field(..., ge=0)
    new_text: Optional[str] = None
    spoken_text: Optional[str] = None
    voice: Optional[str] = None
    mood: Optional[str] = None


class AudiobookRecapRequest(BaseModel):
    chapter_index: int = Field(default=1, ge=1)
    position_sec: float = Field(default=0.0, ge=0.0)
    speak: bool = Field(default=True)


class AudiobookPreviewRequest(BaseModel):
    provider: Optional[str] = None
    voice: Optional[str] = None
    model: Optional[str] = None
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    azure_region: Optional[str] = None
    vbee_app_id: Optional[str] = None
    rate: Optional[float] = None
    narration_mood: Optional[str] = None
    pacing: Optional[str] = None
    target_lang_code: Optional[str] = None
    text: Optional[str] = None
    job_id: Optional[str] = None


@app.get("/api/audiobook/voices")
async def api_audiobook_voices() -> Dict[str, Any]:
    has_tts_key = bool((GLOBAL_SETTINGS.tts_api_key or "").strip())
    has_gw_key = bool(GLOBAL_SETTINGS.api_keys)
    has_gm_key = bool(GLOBAL_SETTINGS.gemini_api_keys) or bool(
        (os.environ.get("BTH_GEMINI_API_KEY") or os.environ.get("GEMINI_API_KEY") or "").strip()
    )
    gw_url = (GLOBAL_SETTINGS.base_url or "").lower()
    is_official_openai = "api.openai.com" in gw_url or not gw_url
    local_engine_status = LocalVieNeuEngine.get_status()
    cloned_voices = list_cloned_voices(STORAGE_DIR)
    provider_ready = {
        "vieneu_local": bool(local_engine_status.get("installed")),
        "gemini": has_tts_key or has_gm_key,
        "vieneu": has_tts_key or bool((os.environ.get("BTH_VIENEU_API_KEY") or "").strip()),
        "vbee": has_tts_key or bool((os.environ.get("BTH_VBEE_API_KEY") or "").strip()),
        "azure": has_tts_key or bool((os.environ.get("BTH_AZURE_SPEECH_KEY") or "").strip()),
        "fpt": has_tts_key or bool((os.environ.get("BTH_FPT_API_KEY") or "").strip()),
        "elevenlabs": has_tts_key or bool((os.environ.get("BTH_ELEVENLABS_API_KEY") or "").strip()),
        "openai": has_tts_key or bool((os.environ.get("BTH_OPENAI_TTS_API_KEY") or "").strip()) or (has_gw_key and is_official_openai),
        "edge": True,
        "google_tts": True,
    }
    voices_payload: Dict[str, List[Dict[str, Any]]] = {
        k: list(v) for k, v in TTS_VOICE_CATALOG.items()
    }
    clone_items = [
        {
            "id": cv["id"],
            "name": f"🎙️ [Clone] {cv['name']} ({cv.get('duration_sec', 0):.1f}s)",
            "lang": "vi",
            "gender": cv.get("gender") or "unknown",
            "is_clone": True,
        }
        for cv in cloned_voices
    ]
    voices_payload["vieneu_local"] = clone_items + voices_payload.get("vieneu_local", [])
    return {
        "ok": True,
        "providers": TTS_PROVIDER_INFO,
        "voices": voices_payload,
        "cloned_voices": cloned_voices,
        "local_clone_engine": local_engine_status,
        "casting_roles": TTS_CASTING_ROLES,
        "moods": {k: {"id": k, "label": v["label"]} for k, v in TTS_MOOD_PRESETS.items()},
        "provider_ready": provider_ready,
        "ffmpeg_available": ffmpeg_available(),
    }


@app.get("/api/audiobook/voice-clones")
async def api_list_voice_clones() -> Dict[str, Any]:
    return {
        "ok": True,
        "voices": list_cloned_voices(STORAGE_DIR),
        "engine": LocalVieNeuEngine.get_status(),
    }


@app.post("/api/audiobook/voice-clones")
async def api_upload_voice_clone(
    file: UploadFile = File(...),
    name: str = Form(...),
    description: str = Form(default=""),
    gender: str = Form(default="unknown"),
    denoise: bool = Form(default=True),
) -> Dict[str, Any]:
    raw = await file.read()
    try:
        voice = await asyncio.to_thread(
            create_cloned_voice,
            name=name,
            audio_bytes=raw,
            original_filename=file.filename or "sample.wav",
            description=description,
            gender=gender,
            denoise=denoise,
            storage_dir=STORAGE_DIR,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.exception("Failed creating cloned voice: %s", exc)
        raise HTTPException(status_code=500, detail=f"Không thể lưu giọng mẫu: {exc}")
    return {"ok": True, "voice": voice, "voices": list_cloned_voices(STORAGE_DIR)}


@app.get("/api/audiobook/voice-clones/{voice_id}/sample")
async def api_get_voice_clone_sample(voice_id: str) -> FileResponse:
    wav_path = get_cloned_voice_audio_path(voice_id, STORAGE_DIR)
    if not wav_path:
        raise HTTPException(status_code=404, detail="Không tìm thấy file giọng mẫu này.")
    return FileResponse(path=str(wav_path), media_type="audio/wav")


class VoiceClonePreviewRequest(BaseModel):
    text: Optional[str] = None
    rate: Optional[float] = None


@app.post("/api/audiobook/voice-clones/{voice_id}/preview")
async def api_preview_voice_clone(
    voice_id: str, req: Optional[VoiceClonePreviewRequest] = None
) -> Response:
    meta = get_cloned_voice(voice_id, STORAGE_DIR)
    if not meta:
        raise HTTPException(status_code=404, detail="Không tìm thấy giọng clone này.")
    sample_text = (req.text if req and req.text else "").strip() or (
        "Xin chào, đây là giọng đọc mô phỏng trực tiếp trên máy chủ riêng của bạn. "
        "Từng trang sách giáo dục nay sẽ được kể lại thật trầm ấm và tự nhiên."
    )
    rate = float(req.rate) if req and req.rate is not None else 0.95
    ab_cfg = AudiobookConfig(provider="vieneu_local", voice=voice_id, rate=rate)
    tts_cache = AudioChunkCache(str(STORAGE_DIR / "tts_cache"))
    try:
        audio_bytes, audio_ext = await synthesize_sample(
            ab_cfg, sample_text=sample_text, cache=tts_cache
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    media_type = "audio/wav" if audio_ext == "wav" else "audio/mpeg"
    return Response(content=audio_bytes, media_type=media_type)


@app.delete("/api/audiobook/voice-clones/{voice_id}")
async def api_delete_voice_clone(voice_id: str) -> Dict[str, Any]:
    removed = delete_cloned_voice(voice_id, STORAGE_DIR)
    if not removed:
        raise HTTPException(status_code=404, detail="Không tìm thấy giọng clone để xóa.")
    return {"ok": True, "voices": list_cloned_voices(STORAGE_DIR)}


@app.post("/api/audiobook/preview")
async def api_audiobook_preview(req: Optional[AudiobookPreviewRequest] = None) -> Response:
    ov = req.model_dump(exclude_none=True) if req else {}
    sample_text = ov.pop("text", "")
    preview_job_id = ov.pop("job_id", None)
    ab_cfg = _build_audiobook_config_from_llm(GLOBAL_SETTINGS, ov)

    # Real-Book Excerpt Audition: if job_id is given and no custom text, preview the book's actual opening!
    if not sample_text and preview_job_id and preview_job_id in JOBS:
        src_p = _pick_audiobook_source_path(JOBS[preview_job_id])
        if src_p:
            try:
                sample_text = await asyncio.to_thread(
                    extract_opening_excerpt,
                    str(src_p),
                    clean_script=ab_cfg.clean_script,
                    strip_citations=ab_cfg.strip_citations,
                    max_chars=340,
                )
            except Exception as exc:
                logger.debug("Opening excerpt extraction fallback: %s", exc)

    tts_cache = AudioChunkCache(str(STORAGE_DIR / "tts_cache"))
    try:
        audio_bytes, audio_ext = await synthesize_sample(
            ab_cfg,
            sample_text=sample_text,
            cache=tts_cache,
            fallback_openai_key=(GLOBAL_SETTINGS.api_keys[0] if GLOBAL_SETTINGS.api_keys else ""),
            fallback_openai_base_url=str(GLOBAL_SETTINGS.base_url or ""),
            fallback_gemini_key=(
                GLOBAL_SETTINGS.gemini_api_keys[0] if GLOBAL_SETTINGS.gemini_api_keys else ""
            ),
            fallback_gemini_base_url=str(GLOBAL_SETTINGS.gemini_base_url or ""),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    media_type = "audio/wav" if audio_ext == "wav" else "audio/mpeg"
    return Response(content=audio_bytes, media_type=media_type)


@app.get("/api/jobs/{job_id}/audiobook/outline")
async def api_job_audiobook_outline(job_id: str) -> Dict[str, Any]:
    """Return chapter outline, estimated durations, and ready/pending state before generating."""
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình dịch này.")
    src_paths = _pick_audiobook_source_paths(job)
    if not src_paths:
        raise HTTPException(status_code=400, detail="Chưa có file bản dịch để xem mục lục sách nói.")
    ab = job.get("audiobook") if isinstance(job.get("audiobook"), dict) else {}
    rate = float(ab.get("rate") or GLOBAL_SETTINGS.tts_rate or 0.95)
    chapters: List[Any] = []
    for p in src_paths:
        try:
            chapters = await asyncio.to_thread(
                extract_book_chapters,
                str(p),
                clean_script=bool(ab.get("clean_script", True)),
                strip_citations=bool(ab.get("strip_citations", False)),
            )
            if chapters:
                break
        except Exception:
            continue
    outline = build_chapter_outline(chapters, rate=rate)
    ready_by_idx = {
        int(c.get("index") or 0): c
        for c in (ab.get("chapters") or [])
        if isinstance(c, dict) and c.get("status") == "ready"
    }
    for item in outline:
        r_ch = ready_by_idx.get(item["index"])
        item["status"] = "ready" if r_ch else "pending"
        if r_ch:
            item["duration_sec"] = r_ch.get("duration_sec", item["est_duration_sec"])
            item["has_sync"] = bool(r_ch.get("has_sync"))
    total_chars = sum(int(i["char_count"]) for i in outline)
    total_est = round(sum(float(i["est_duration_sec"]) for i in outline), 1)
    return {
        "ok": True,
        "job_id": job_id,
        "total_chapters": len(outline),
        "total_chars": total_chars,
        "total_est_duration_sec": total_est,
        "chapters": outline,
    }


@app.post("/api/jobs/{job_id}/audiobook")
async def api_start_job_audiobook(
    job_id: str, req: Optional[AudiobookRequest] = None
) -> Dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình dịch này.")
    if job.get("status") != "completed":
        raise HTTPException(
            status_code=409,
            detail="Chỉ có thể tạo sách nói sau khi tiến trình dịch đã hoàn tất.",
        )
    existing_task = AUDIOBOOK_TASKS.get(job_id)
    if existing_task and not existing_task.done():
        raise HTTPException(
            status_code=409,
            detail="Tiến trình tạo sách nói cho cuốn sách này đang chạy.",
        )
    if not _pick_audiobook_source_path(job):
        raise HTTPException(
            status_code=400,
            detail="Không tìm thấy file bản dịch đã xuất để tạo sách nói.",
        )

    cfg = _cfg_from_job(job)
    ov = req.model_dump(exclude_none=True) if req else {}
    saved_prefs = job.get("audiobook_prefs") if isinstance(job.get("audiobook_prefs"), dict) else {}
    if "voice_casting" not in ov and saved_prefs.get("voice_casting"):
        ov["voice_casting"] = saved_prefs["voice_casting"]
    if "pronunciation_dict" not in ov and saved_prefs.get("pronunciation_dict"):
        ov["pronunciation_dict"] = saved_prefs["pronunciation_dict"]
    ab_cfg = _build_audiobook_config_from_llm(cfg, ov)
    if "voice_casting" in ov or "pronunciation_dict" in ov:
        job["audiobook_prefs"] = {
            "voice_casting": dict(ab_cfg.voice_casting),
            "pronunciation_dict": list(ab_cfg.pronunciation_dict),
        }

    cancel_ev = asyncio.Event()
    AUDIOBOOK_CANCEL_EVENTS[job_id] = cancel_ev

    async def _runner() -> None:
        try:
            await _run_audiobook_for_job(job_id, ab_cfg, cancel_event=cancel_ev)
        except asyncio.CancelledError:
            pass
        except Exception:
            pass

    prev_ab = job.get("audiobook") if isinstance(job.get("audiobook"), dict) else {}
    keep_chapters = (
        list(prev_ab.get("chapters") or [])
        if (ab_cfg.resume and prev_ab.get("config_fingerprint") == ab_cfg.audio_fingerprint())
        else []
    )
    job["audiobook"] = {
        "status": "queued",
        "provider": ab_cfg.provider,
        "model": ab_cfg.effective_model(),
        "voice": ab_cfg.effective_voice(),
        "rate": ab_cfg.rate,
        "narration_mood": ab_cfg.narration_mood,
        "pacing": ab_cfg.pacing,
        "mastering": ab_cfg.mastering,
        "chapter_chime": ab_cfg.chapter_chime,
        "clean_script": ab_cfg.clean_script,
        "strip_citations": ab_cfg.strip_citations,
        "strip_english_gloss": ab_cfg.strip_english_gloss,
        "config_fingerprint": ab_cfg.audio_fingerprint(),
        "progress": 0.0,
        "done_chunks": 0,
        "total_chunks": 0,
        "chapters_done": sum(1 for c in keep_chapters if c.get("status") == "ready"),
        "total_chapters": len(keep_chapters),
        "current_chapter": "",
        "total_duration_sec": float(prev_ab.get("total_duration_sec") or 0.0) if keep_chapters else 0.0,
        "ffmpeg_available": ffmpeg_available(),
        "chapters": keep_chapters,
        "outputs": dict(prev_ab.get("outputs") or {}) if keep_chapters else {},
        "output_files": dict(prev_ab.get("output_files") or {}) if keep_chapters else {},
        "error": None,
        "message": "Đang xếp hàng tạo sách nói...",
    }
    _persist_job(job, force=True)
    AUDIOBOOK_TASKS[job_id] = asyncio.create_task(_runner())
    return {"ok": True, "job_id": job_id, "audiobook": job["audiobook"]}


@app.post("/api/jobs/{job_id}/audiobook/cancel")
async def api_cancel_job_audiobook(job_id: str) -> Dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình dịch này.")
    ev = AUDIOBOOK_CANCEL_EVENTS.get(job_id)
    if ev:
        ev.set()
    task = AUDIOBOOK_TASKS.get(job_id)
    if task and not task.done():
        task.cancel()
    ab = job.get("audiobook")
    if isinstance(ab, dict) and ab.get("status") not in ("completed", "failed", "cancelled"):
        ab["status"] = "cancelled"
        ab["finished_at"] = time.time()
        ab["message"] = "Đã dừng quá trình tạo sách nói theo yêu cầu."
        _persist_job(job, force=True)
    return {"ok": True, "audiobook": job.get("audiobook")}


@app.get("/api/audio/{job_id}/full")
async def api_stream_audiobook_full(
    job_id: str, download: bool = Query(default=False)
) -> FileResponse:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình này.")
    ab = job.get("audiobook") or {}
    mp3_fn = (ab.get("output_files") or {}).get("mp3")
    if not mp3_fn:
        raise HTTPException(status_code=404, detail="Chưa có file sách nói đầy đủ.")
    safe_path = (OUTPUTS_DIR / Path(str(mp3_fn)).name).resolve()
    if safe_path.parent != OUTPUTS_DIR.resolve() or not safe_path.is_file():
        raise HTTPException(status_code=404, detail="File sách nói không tồn tại.")
    if download:
        dl_name = f"{_sanitize_slug(job.get('title') or 'audiobook')}_full.mp3"
        return FileResponse(path=str(safe_path), media_type="audio/mpeg", filename=dl_name)
    return FileResponse(path=str(safe_path), media_type="audio/mpeg")


@app.get("/api/audio/{job_id}/chapter/{chapter_index}")
async def api_stream_audiobook_chapter(
    job_id: str, chapter_index: int, download: bool = Query(default=False)
) -> FileResponse:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình này.")
    ab = job.get("audiobook") or {}
    chapters = ab.get("chapters") or []
    match = next((c for c in chapters if int(c.get("index") or 0) == chapter_index), None)
    if not match or not match.get("filename"):
        raise HTTPException(status_code=404, detail="Không tìm thấy chương sách nói này.")
    chapters_root = (OUTPUTS_DIR / "audiobooks" / Path(job_id).name / "chapters").resolve()
    target = (chapters_root / Path(str(match["filename"])).name).resolve()
    if target.parent != chapters_root or not target.is_file():
        raise HTTPException(status_code=404, detail="File âm thanh chương không tồn tại.")
    if download:
        slug = _sanitize_slug(job.get("title") or "audiobook", max_len=50)
        ch_slug = _sanitize_slug(str(match.get("title") or f"chuong_{chapter_index}"), max_len=36)
        dl_name = f"{slug}_Ch{chapter_index:02d}_{ch_slug}.mp3"
        return FileResponse(path=str(target), media_type="audio/mpeg", filename=dl_name)
    return FileResponse(path=str(target), media_type="audio/mpeg")


def _resolve_chapter_sync_file(job_id: str, chapter_index: int) -> Path:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình này.")
    ab = job.get("audiobook") or {}
    chapters = ab.get("chapters") or []
    match = next((c for c in chapters if int(c.get("index") or 0) == chapter_index), None)
    if not match or not match.get("sync_filename"):
        raise HTTPException(status_code=404, detail="Chương này chưa có dữ liệu đồng bộ chữ (Read-Along).")
    chapters_root = (OUTPUTS_DIR / "audiobooks" / Path(job_id).name / "chapters").resolve()
    target = (chapters_root / Path(str(match["sync_filename"])).name).resolve()
    if target.parent != chapters_root or not target.is_file():
        raise HTTPException(status_code=404, detail="File đồng bộ chữ không tồn tại.")
    return target


@app.get("/api/audio/{job_id}/chapter/{chapter_index}/sync")
async def api_audiobook_chapter_sync(job_id: str, chapter_index: int) -> JSONResponse:
    target = _resolve_chapter_sync_file(job_id, chapter_index)
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Không đọc được file đồng bộ: {exc}")
    return JSONResponse(content=data)


@app.get("/api/audio/{job_id}/chapter/{chapter_index}/subtitles.{fmt}")
async def api_audiobook_chapter_subtitles(job_id: str, chapter_index: int, fmt: str) -> Response:
    fmt_l = (fmt or "srt").strip().lower()
    if fmt_l not in ("srt", "vtt"):
        raise HTTPException(status_code=400, detail="Chỉ hỗ trợ định dạng phụ đề .srt hoặc .vtt.")
    target = _resolve_chapter_sync_file(job_id, chapter_index)
    data = json.loads(target.read_text(encoding="utf-8"))
    cues = data.get("cues") or []
    text_out = cues_to_vtt(cues) if fmt_l == "vtt" else cues_to_srt(cues)
    media = "text/vtt; charset=utf-8" if fmt_l == "vtt" else "application/x-subrip; charset=utf-8"
    headers = {"Content-Disposition": f'attachment; filename="chapter_{chapter_index:02d}.{fmt_l}"'}
    return Response(content=text_out, media_type=media, headers=headers)


@app.get("/api/jobs/{job_id}/audiobook/prefs")
async def api_get_job_audiobook_prefs(job_id: str) -> Dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình dịch này.")
    prefs = job.get("audiobook_prefs") if isinstance(job.get("audiobook_prefs"), dict) else {}
    return {
        "ok": True,
        "job_id": job_id,
        "voice_casting": dict(prefs.get("voice_casting") or {}),
        "pronunciation_dict": list(prefs.get("pronunciation_dict") or []),
    }


@app.put("/api/jobs/{job_id}/audiobook/prefs")
async def api_update_job_audiobook_prefs(
    job_id: str, req: AudiobookPrefsRequest
) -> Dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình dịch này.")
    valid_role_ids = {r["id"] for r in TTS_CASTING_ROLES}
    cleaned_casting: Dict[str, str] = {}
    for k, v in (req.voice_casting or {}).items():
        rk = str(k or "").strip().upper()
        rv = str(v or "").strip()
        if rk in valid_role_ids and rv:
            cleaned_casting[rk] = rv
    cleaned_pron = normalize_pronunciation_dict(req.pronunciation_dict)
    job["audiobook_prefs"] = {
        "voice_casting": cleaned_casting,
        "pronunciation_dict": cleaned_pron,
    }
    _persist_job(job, force=True)
    return {
        "ok": True,
        "job_id": job_id,
        "voice_casting": cleaned_casting,
        "pronunciation_dict": cleaned_pron,
    }


@app.post("/api/jobs/{job_id}/audiobook/chapter/{chapter_index}/regenerate-segment")
async def api_regenerate_audiobook_segment(
    job_id: str, chapter_index: int, req: AudiobookRegenSegmentRequest
) -> Dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình dịch này.")
    existing_task = AUDIOBOOK_TASKS.get(job_id)
    if existing_task and not existing_task.done():
        raise HTTPException(
            status_code=409,
            detail="Tiến trình tạo sách nói đang chạy — hãy đợi xong hoặc dừng trước khi thu âm lại đoạn lẻ.",
        )
    ab = job.get("audiobook")
    if not isinstance(ab, dict) or not (ab.get("chapters") or []):
        raise HTTPException(
            status_code=400,
            detail="Chưa có chương sách nói nào để thu âm lại đoạn lẻ.",
        )

    cfg = _cfg_from_job(job)
    prefs = job.get("audiobook_prefs") if isinstance(job.get("audiobook_prefs"), dict) else {}
    ab_ov: Dict[str, Any] = {
        "provider": ab.get("provider"),
        "voice": ab.get("voice"),
        "model": ab.get("model"),
        "rate": ab.get("rate"),
        "narration_mood": ab.get("narration_mood"),
        "pacing": ab.get("pacing"),
        "mastering": ab.get("mastering"),
        "chapter_chime": ab.get("chapter_chime"),
        "clean_script": ab.get("clean_script"),
        "strip_citations": ab.get("strip_citations"),
        "strip_english_gloss": ab.get("strip_english_gloss"),
        "voice_casting": dict(prefs.get("voice_casting") or {}),
        "pronunciation_dict": list(prefs.get("pronunciation_dict") or []),
    }
    ab_cfg = _build_audiobook_config_from_llm(cfg, {k: v for k, v in ab_ov.items() if v is not None})

    slug = _sanitize_slug(job.get("title") or "book")
    lang_tag = (job.get("target_lang_code") or ab_cfg.target_lang_code or "vi").lower()
    base_name = f"{slug}_{lang_tag}_{job_id}"
    cover_source = (
        str(job["input_file_path"])
        if job.get("input_file_path") and Path(str(job["input_file_path"])).is_file()
        else None
    )
    tts_cache = AudioChunkCache(str(STORAGE_DIR / "tts_cache"))

    try:
        res = await regenerate_chapter_segment(
            output_dir=str(OUTPUTS_DIR),
            job_id=job_id,
            base_name=base_name,
            book_title=str(job.get("title") or "Audiobook"),
            chapter_index=chapter_index,
            segment_index=req.segment_index,
            config=ab_cfg,
            new_text=req.new_text,
            spoken_text=req.spoken_text,
            voice_override=req.voice,
            mood_override=req.mood,
            cache=tts_cache,
            cover_path=cover_source,
            fallback_openai_key=(GLOBAL_SETTINGS.api_keys[0] if GLOBAL_SETTINGS.api_keys else ""),
            fallback_openai_base_url=str(GLOBAL_SETTINGS.base_url or ""),
            fallback_gemini_key=(
                GLOBAL_SETTINGS.gemini_api_keys[0] if GLOBAL_SETTINGS.gemini_api_keys else ""
            ),
            fallback_gemini_base_url=str(GLOBAL_SETTINGS.gemini_base_url or ""),
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.exception("Segment regeneration failed for job %s ch %s seg %s", job_id, chapter_index, req.segment_index)
        raise HTTPException(status_code=500, detail=f"Không thể thu âm lại đoạn này: {exc}")

    ab["chapters"] = res.get("chapters") or ab.get("chapters") or []
    ab["outputs"] = res.get("outputs") or ab.get("outputs") or {}
    ab["output_files"] = res.get("output_files") or ab.get("output_files") or {}
    ab["total_duration_sec"] = res.get("total_duration_sec", ab.get("total_duration_sec", 0.0))
    ab["message"] = f"Đã thu âm lại đoạn #{req.segment_index + 1} của chương {chapter_index} và cập nhật sách nói!"
    outputs_map = job.setdefault("outputs", {})
    for k_src, k_dst in (
        ("mp3", "audiobook_mp3"),
        ("m4b", "audiobook_m4b"),
        ("chapters_zip", "audiobook_zip"),
    ):
        if ab["outputs"].get(k_src):
            outputs_map[k_dst] = ab["outputs"][k_src]
    _append_agent_log(
        job,
        5,
        "Agent 5 · Sách Nói (TTS)",
        ab["message"],
        req.voice or ab_cfg.effective_voice(),
    )
    _persist_job(job, force=True)
    return {
        "ok": True,
        "chapter": res.get("chapter"),
        "segment": res.get("segment"),
        "audiobook": ab,
    }


@app.post("/api/jobs/{job_id}/audiobook/recap")
async def api_audiobook_catchup_recap(
    job_id: str, req: Optional[AudiobookRecapRequest] = None
) -> Dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình dịch này.")
    src_paths = _pick_audiobook_source_paths(job)
    if not src_paths:
        raise HTTPException(status_code=400, detail="Chưa có file bản dịch để tạo tóm tắt 30 giây.")

    body = req or AudiobookRecapRequest()
    ab = job.get("audiobook") if isinstance(job.get("audiobook"), dict) else {}
    chapters: List[Any] = []
    for p in src_paths:
        try:
            chapters = await asyncio.to_thread(
                extract_book_chapters,
                str(p),
                clean_script=bool(ab.get("clean_script", True)),
                strip_citations=bool(ab.get("strip_citations", False)),
            )
            if chapters:
                break
        except Exception:
            continue
    if not chapters:
        raise HTTPException(status_code=400, detail="Không trích xuất được nội dung chương để tóm tắt.")

    sync_manifest: Optional[Dict[str, Any]] = None
    try:
        sync_file = _resolve_chapter_sync_file(job_id, body.chapter_index)
        sync_manifest = json.loads(sync_file.read_text(encoding="utf-8"))
    except Exception:
        sync_manifest = None

    cfg = _cfg_from_job(job)
    llm_client: Optional[TranslationLLMClient] = None
    try:
        cand = TranslationLLMClient(config=cfg, cache=default_cache)
        if cand._effective_provider() != "google_free":
            llm_client = cand
    except Exception:
        llm_client = None

    ab_cfg = _build_audiobook_config_from_llm(
        cfg,
        {
            k: ab.get(k)
            for k in ("provider", "voice", "model", "rate", "narration_mood", "pacing")
            if ab.get(k) is not None
        },
    )
    tts_cache = AudioChunkCache(str(STORAGE_DIR / "tts_cache"))
    res = await generate_catchup_recap(
        llm_client=llm_client,
        book_title=str(job.get("title") or "Sách nói"),
        chapters=chapters,
        chapter_index=body.chapter_index,
        position_sec=body.position_sec,
        sync_manifest=sync_manifest,
        tts_config=ab_cfg if body.speak else None,
        tts_cache=tts_cache,
        speak=body.speak,
        fallback_openai_key=(GLOBAL_SETTINGS.api_keys[0] if GLOBAL_SETTINGS.api_keys else ""),
        fallback_openai_base_url=str(GLOBAL_SETTINGS.base_url or ""),
        fallback_gemini_key=(
            GLOBAL_SETTINGS.gemini_api_keys[0] if GLOBAL_SETTINGS.gemini_api_keys else ""
        ),
        fallback_gemini_base_url=str(GLOBAL_SETTINGS.gemini_base_url or ""),
    )

    audio_bytes = res.get("audio_bytes")
    audio_ext = res.get("audio_ext") or "mp3"
    audio_b64 = base64.b64encode(audio_bytes).decode("ascii") if audio_bytes else None
    audio_mime = ("audio/wav" if audio_ext == "wav" else "audio/mpeg") if audio_b64 else None
    return {
        "ok": True,
        "recap_text": res.get("recap_text", ""),
        "chapter_index": res.get("chapter_index", body.chapter_index),
        "chapter_title": res.get("chapter_title", ""),
        "position_sec": res.get("position_sec", body.position_sec),
        "used_llm": bool(res.get("used_llm")),
        "audio_base64": audio_b64,
        "audio_mime": audio_mime,
        "audio_error": res.get("audio_error"),
    }


@app.get("/api/cache/stats")
async def api_cache_stats() -> Dict[str, Any]:
    tts_cache = AudioChunkCache(str(STORAGE_DIR / "tts_cache"))
    return {
        "ok": True,
        "cache_stats": default_cache.get_stats(),
        "tts_cache_stats": tts_cache.get_stats(),
    }


@app.post("/api/cache/clear")
async def api_cache_clear() -> Dict[str, Any]:
    removed = default_cache.clear()
    tts_cache = AudioChunkCache(str(STORAGE_DIR / "tts_cache"))
    removed_tts = tts_cache.clear()
    return {
        "ok": True,
        "removed_entries": removed,
        "removed_tts_entries": removed_tts,
        "cache_stats": default_cache.get_stats(),
        "tts_cache_stats": tts_cache.get_stats(),
        "message": (
            f"Đã xóa sạch {removed} đoạn dịch & {removed_tts} đoạn âm thanh TTS trong Bộ nhớ đệm (Cache)!"
            if removed_tts
            else f"Đã xóa sạch {removed} đoạn dịch trong Bộ nhớ đệm (Cache)!"
        ),
    }


# Mount static frontend assets and index.html
if (FRONTEND_DIR / "assets").exists():
    app.mount(
        "/assets",
        StaticFiles(directory=str(FRONTEND_DIR / "assets")),
        name="assets",
    )


@app.get("/")
async def serve_dashboard() -> FileResponse:
    return FileResponse(str(FRONTEND_DIR / "index.html"))


def _request_public_base_url(request: Request) -> str:
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "https").split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc or "").split(",")[0].strip()
    return f"{proto}://{host}".rstrip("/")


@app.get("/listen")
async def serve_listener_library() -> FileResponse:
    return FileResponse(str(FRONTEND_DIR / "listen.html"))


@app.get("/listen/{job_id}")
async def serve_listener_book(job_id: str) -> FileResponse:
    return FileResponse(str(FRONTEND_DIR / "listen.html"))


@app.get("/manifest.webmanifest")
async def serve_pwa_manifest() -> FileResponse:
    return FileResponse(
        str(FRONTEND_DIR / "manifest.webmanifest"),
        media_type="application/manifest+json",
    )


@app.get("/sw.js")
async def serve_service_worker() -> FileResponse:
    return FileResponse(
        str(FRONTEND_DIR / "sw.js"),
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
    )


@app.get("/api/library")
async def api_audiobook_library() -> Dict[str, Any]:
    """Clean listener-oriented library catalog (Fonos Bookshelf)."""
    books = build_library_catalog(JOBS, base_url="")
    return {
        "ok": True,
        "count": len(books),
        "rss_url": "/api/podcast/feed.xml",
        "books": books,
    }


@app.get("/api/books/{job_id}/cover")
async def api_book_cover(job_id: str) -> Response:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy cuốn sách này.")
    data, media_type = await asyncio.to_thread(get_or_create_book_cover, job, OUTPUTS_DIR)
    return Response(
        content=data,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/api/podcast/feed.xml")
async def api_podcast_feed_all(request: Request) -> Response:
    base_url = _request_public_base_url(request)
    xml_str = await asyncio.to_thread(
        build_podcast_rss_xml,
        list(JOBS.values()),
        OUTPUTS_DIR,
        base_url,
        feed_title="Thư Viện Sách Nói — Tôi Luyện",
        feed_description="Kho sách nói giáo dục & phát triển bản thân chuẩn phòng thu.",
        single_book=False,
    )
    return Response(content=xml_str, media_type="application/rss+xml; charset=utf-8")


@app.get("/api/podcast/{job_id}/feed.xml")
async def api_podcast_feed_book(job_id: str, request: Request) -> Response:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy cuốn sách này.")
    base_url = _request_public_base_url(request)
    title = str(job.get("title") or "Sách Nói")
    xml_str = await asyncio.to_thread(
        build_podcast_rss_xml,
        [job],
        OUTPUTS_DIR,
        base_url,
        feed_title=title,
        feed_description=f"Sách nói: {title}",
        single_book=True,
    )
    return Response(content=xml_str, media_type="application/rss+xml; charset=utf-8")
