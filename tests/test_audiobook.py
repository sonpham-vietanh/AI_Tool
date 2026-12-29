"""Offline tests for Audiobook (Sách nói) extraction, TTS caching, builder (MP3/M4B/ZIP), and API."""
from __future__ import annotations

import asyncio
import json
import math
import struct
import time
import zipfile
from pathlib import Path

import docx
import fitz
import pytest
from fastapi.testclient import TestClient

import conftest
from backend.audiobook import (
    AudiobookConfig,
    AudioChunkCache,
    build_audiobook,
    chunk_chapter_paragraphs,
    clean_text_for_narration,
    extract_book_chapters,
    ffmpeg_available,
)
from backend.audiobook.tts_engines import _pcm16_to_wav, _rate_to_edge_percent, synthesize_text


def run(coro):
    return asyncio.run(coro)


def make_sine_wav(duration_sec: float = 0.25, freq: float = 440.0, sample_rate: int = 24000) -> bytes:
    n = int(sample_rate * duration_sec)
    samples = [
        int(12000 * math.sin(2.0 * math.pi * freq * i / sample_rate))
        for i in range(n)
    ]
    pcm = struct.pack(f"<{n}h", *samples)
    return _pcm16_to_wav(pcm, sample_rate=sample_rate, channels=1)


# ------------------------------------------------------------------ Script Cleaner
def test_clean_text_for_narration_removes_noise_and_keeps_prose():
    assert clean_text_for_narration("Trang 42") == ""
    assert clean_text_for_narration("- 15 -") == ""
    assert clean_text_for_narration("Page 12 of 240") == ""
    assert clean_text_for_narration("============") == ""

    s = clean_text_for_narration(
        "• Xem tài liệu tại https://example.org/guide.pdf hoặc gửi mail info@school.edu.vn cho **Thầy Roberts**"
    )
    assert "https://" not in s
    assert "info@school.edu.vn" not in s
    assert "Thầy Roberts" in s
    assert s.endswith(".")  # bullet item gets natural sentence ending

    # Markdown link preserves visible label
    assert clean_text_for_narration("Đọc [Hướng dẫn sư phạm](https://a.org/x) ngay.") == "Đọc Hướng dẫn sư phạm ngay."


def test_clean_text_optional_strip_citations():
    txt = (
        "Chiến lược huấn luyện thực hành (Hemmeter et al., 2016; Fox & Snyder, 2018) "
        "mang lại hiệu quả cao (đặc biệt ở lớp mầm non)."
    )
    kept = clean_text_for_narration(txt, clean_script=True, strip_citations=False)
    assert "Hemmeter" in kept
    stripped = clean_text_for_narration(txt, clean_script=True, strip_citations=True)
    assert "Hemmeter" not in stripped
    assert "đặc biệt ở lớp mầm non" in stripped  # normal parenthetical explanation preserved


def test_chunk_chapter_paragraphs_respects_bounds():
    paras = [
        "Câu thứ nhất rất rõ ràng. Câu thứ hai cũng ngắn gọn.",
        " ".join([f"Đây là câu thứ {i} trong đoạn dài." for i in range(1, 35)]),
    ]
    chunks = chunk_chapter_paragraphs(paras, max_chars=260)
    assert len(chunks) >= 3
    assert all(len(c) <= 260 for c in chunks)
    assert "Câu thứ nhất" in chunks[0]


# ------------------------------------------------------------------ Chapter Extractors
def test_extract_epub_chapters_skips_bilingual_source(tmp_path):
    epub_path = tmp_path / "book.epub"
    ch1 = (
        "<html><body><h1>Chương 1: Khởi đầu</h1>"
        '<p class="bth-bilingual-src">Original English line should be skipped.</p>'
        "<p>Đây là nội dung tiếng Việt của chương một.</p></body></html>"
    )
    ch2 = (
        "<html><body><h2>Chương 2: Thực hành</h2>"
        "<p>Nội dung chương hai dành cho giáo viên mầm non.</p></body></html>"
    )
    with zipfile.ZipFile(epub_path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("OEBPS/ch1.xhtml", ch1)
        zf.writestr("OEBPS/ch2.xhtml", ch2)

    chapters = extract_book_chapters(str(epub_path), clean_script=True)
    assert len(chapters) == 2
    assert chapters[0].title == "Chương 1: Khởi đầu"
    assert "Original English" not in chapters[0].full_text
    assert "chương một" in chapters[0].full_text
    assert chapters[1].title == "Chương 2: Thực hành"


def test_extract_docx_chapters_by_headings(tmp_path):
    p = tmp_path / "book.docx"
    d = docx.Document()
    d.add_heading("Chương 1: Tổng quan", level=1)
    d.add_paragraph("Đoạn mở đầu về phương pháp sư phạm hiện đại.")
    d.add_heading("Chương 2: Ứng dụng", level=1)
    d.add_paragraph("Đoạn triển khai thực tế tại lớp học.")
    d.save(str(p))

    chapters = extract_book_chapters(str(p))
    assert len(chapters) == 2
    assert chapters[0].title == "Chương 1: Tổng quan"
    assert chapters[1].title == "Chương 2: Ứng dụng"


def test_extract_pdf_chapters_strips_running_headers_and_uses_toc(tmp_path):
    p = tmp_path / "book.pdf"
    doc = fitz.open()
    for i in range(4):
        page = doc.new_page(width=400, height=600)
        # Running header near top on every page
        page.insert_text((40, 25), "EDUCATION COACHING HANDBOOK HEADER", fontsize=9)
        # Body text (ASCII so PyMuPDF Base14 Helvetica preserves characters everywhere)
        page.insert_text(
            (40, 200),
            f"Main body content on page {i + 1} explaining practical classroom coaching methods.",
            fontsize=11,
        )
        # Page number near bottom
        page.insert_text((190, 580), f"{i + 1}", fontsize=9)
    doc.set_toc([[1, "Part 1: Theoretical Foundations", 1], [1, "Part 2: Classroom Practice", 3]])
    doc.save(str(p))
    doc.close()

    chapters = extract_book_chapters(str(p), clean_script=True)
    assert len(chapters) == 2
    assert chapters[0].title == "Part 1: Theoretical Foundations"
    assert chapters[1].title == "Part 2: Classroom Practice"
    # Running header stripped on all pages
    full = "\n".join(c.full_text for c in chapters)
    assert "EDUCATION COACHING HANDBOOK HEADER" not in full
    assert "page 1" in chapters[0].full_text
    assert "page 3" in chapters[1].full_text


def test_extract_markdown_chapters_skips_code_blocks(tmp_path):
    p = tmp_path / "book.md"
    p.write_text(
        "# Chương 1: Nhập môn\n\nĐoạn văn đầu tiên.\n\n```python\nprint('skip')\n```\n\n"
        "## Chương 2: Nâng cao\n\nĐoạn văn thứ hai.\n",
        encoding="utf-8",
    )
    chapters = extract_book_chapters(str(p))
    assert len(chapters) == 2
    assert "print('skip')" not in chapters[0].full_text
    assert chapters[1].title == "Chương 2: Nâng cao"


# ------------------------------------------------------------------ Cache & TTS
def test_audio_chunk_cache_roundtrip_and_isolation(tmp_path):
    cache = AudioChunkCache(str(tmp_path / "tts_cache"))
    k1 = cache.make_key("Xin chào", "edge", "edge-neural", "vi-VN-HoaiMyNeural", 1.0, "+0Hz")
    k2 = cache.make_key("Xin chào", "edge", "edge-neural", "vi-VN-NamMinhNeural", 1.0, "+0Hz")
    assert k1 != k2
    payload = b"ID3" + b"\x00" * 120
    cache.set(k1, payload, "mp3")
    assert cache.get(k1) == (payload, "mp3")
    assert cache.get(k2) is None
    assert _rate_to_edge_percent(1.0) == "+0%"
    assert _rate_to_edge_percent(1.25) == "+25%"
    assert _rate_to_edge_percent(0.8) == "-20%"


def test_synthesize_text_requires_key_for_paid_providers(tmp_path):
    for prov in ("openai", "gemini", "elevenlabs"):
        cfg = AudiobookConfig(provider=prov, api_key="")
        with pytest.raises(RuntimeError, match="API Key"):
            run(synthesize_text("Xin chào", cfg, cache=AudioChunkCache(str(tmp_path))))


# ------------------------------------------------------------------ Builder E2E
def test_build_audiobook_creates_mp3_zip_and_m4b(tmp_path):
    src = tmp_path / "translated.md"
    src.write_text(
        "# Chương 1: Mở đầu\n\nĐây là đoạn mở đầu của cuốn sách giáo dục.\n\n"
        "# Chương 2: Thực hành\n\nĐây là đoạn thực hành rất thiết thực trong lớp học.\n",
        encoding="utf-8",
    )
    outputs_dir = tmp_path / "outputs"
    outputs_dir.mkdir()

    wav_sample = make_sine_wav(0.20, 440.0)
    calls = []

    async def fake_synth(text: str, cfg: AudiobookConfig):
        calls.append(text)
        if ffmpeg_available():
            return wav_sample, "wav"
        # Minimal fake MP3 frame if ffmpeg is absent in an environment
        return b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" * 64, "mp3"

    cfg = AudiobookConfig(
        provider="edge",
        voice="vi-VN-HoaiMyNeural",
        rate=1.0,
        export_m4b=True,
        export_chapter_zip=True,
        concurrency=2,
    )
    events = []
    res = run(
        build_audiobook(
            input_path=str(src),
            outputs_dir=str(outputs_dir),
            job_id="job1234567",
            book_title="Sách Giáo Dục Mẫu",
            slug="sach_giao_duc_mau",
            lang_tag="vi",
            config=cfg,
            synthesizer=fake_synth,
            progress_cb=lambda p: events.append(p.get("status")),
        )
    )

    assert res["status"] == "completed"
    assert res["total_chapters"] == 2
    assert len(res["chapters"]) == 2
    assert len(calls) == 4  # 2 chapter titles + 2 body chunks
    assert "mp3" in res["outputs"] and "chapters_zip" in res["outputs"]
    assert (outputs_dir / res["output_files"]["mp3"]).is_file()
    zip_path = outputs_dir / res["output_files"]["chapters_zip"]
    assert zip_path.is_file()
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        assert "playlist.m3u" in names
        assert sum(1 for n in names if n.endswith(".mp3")) == 2

    if ffmpeg_available():
        assert "m4b" in res["outputs"]
        m4b_path = outputs_dir / res["output_files"]["m4b"]
        assert m4b_path.is_file() and m4b_path.stat().st_size > 1000
        assert res["total_duration_sec"] > 0.3


def test_build_audiobook_cancel_immediately(tmp_path):
    src = tmp_path / "book.txt"
    src.write_text("Chương 1\n\nNội dung ngắn.", encoding="utf-8")
    ev = asyncio.Event()
    ev.set()

    async def should_not_run(text, cfg):
        raise AssertionError("Should not synthesize after cancellation")

    res = run(
        build_audiobook(
            input_path=str(src),
            outputs_dir=str(tmp_path / "out"),
            job_id="cancel01",
            book_title="Book",
            slug="book",
            lang_tag="vi",
            config=AudiobookConfig(),
            synthesizer=should_not_run,
            cancel_event=ev,
        )
    )
    assert res["status"] == "cancelled"


# ------------------------------------------------------------------ FastAPI API & Security
if conftest.MAIN_IMPORT_ERROR is None:
    import backend.main as m
    from backend import jobs_store
    from backend.llm.cache import TranslationCache
    from backend.llm.client import LLMConfig

    @pytest.fixture
    def api_env(tmp_path, monkeypatch):
        storage = tmp_path / "storage"
        for sub in ("downloads", "outputs", "fonts"):
            (storage / sub).mkdir(parents=True)
        monkeypatch.setattr(m, "STORAGE_DIR", storage)
        monkeypatch.setattr(m, "DOWNLOADS_DIR", storage / "downloads")
        monkeypatch.setattr(m, "OUTPUTS_DIR", storage / "outputs")
        monkeypatch.setattr(m, "FONTS_DIR", storage / "fonts")
        monkeypatch.setattr(m, "SETTINGS_FILE", storage / "settings.json")
        monkeypatch.setattr(m, "default_cache", TranslationCache(str(storage / "cache.db")))
        monkeypatch.setattr(
            m,
            "GLOBAL_SETTINGS",
            LLMConfig(
                provider="openai",
                api_keys=["sk-main-ABCD1234"],
                tts_api_key="sk-tts-SECRET9999",
            ),
        )
        jobs_store.configure(str(storage / "jobs.db"))
        for name in ("_JOB_LAST_SAVE", "_JOB_LAST_STATUS"):
            getattr(m, name).clear()
        for d in (m.JOBS, m.JOB_CANCEL_EVENTS, m.JOB_GLOSSARY_EVENTS, m.JOB_TASKS, m.AUDIOBOOK_TASKS, m.AUDIOBOOK_CANCEL_EVENTS):
            d.clear()
        return storage

    def test_audiobook_voices_preview_and_key_masking(api_env, monkeypatch):
        async def fake_sample(cfg, **kw):
            return b"ID3" + b"\xff\xfb\x90\x00" * 32, "mp3"

        monkeypatch.setattr(m, "synthesize_sample", fake_sample)

        with TestClient(m.app, base_url="http://localhost:8088") as c:
            r = c.get("/api/audiobook/voices")
            assert r.status_code == 200
            body = r.json()
            assert body["ok"] is True
            assert "edge" in body["providers"] and "gemini" in body["providers"]
            assert any(v["id"] == "vi-VN-HoaiMyNeural" for v in body["voices"]["edge"])

            # Preview endpoint returns audio bytes
            p = c.post("/api/audiobook/preview", json={"provider": "edge", "voice": "vi-VN-HoaiMyNeural"})
            assert p.status_code == 200
            assert p.headers["content-type"].startswith("audio/mpeg")
            assert p.content.startswith(b"ID3")

            # TTS key must be masked in GET /api/settings and preserved when saved masked
            s = c.get("/api/settings").json()["settings"]
            assert s["tts_api_key"] == "••••9999"
            assert "SECRET9999" not in json.dumps(s)
            save_r = c.post("/api/settings", json={"tts_api_key": "••••9999", "tts_rate": 1.15})
            assert save_r.status_code == 200
            assert m.GLOBAL_SETTINGS.tts_api_key == "sk-tts-SECRET9999"
            assert m.GLOBAL_SETTINGS.tts_rate == 1.15

    def test_audiobook_job_lifecycle_streaming_and_cleanup(api_env, monkeypatch):
        out_txt = api_env / "outputs" / "demo_vi_mono_j1.txt"
        out_txt.write_text("# Chương 1: Thử nghiệm\n\nĐây là sách mẫu để phát âm thanh.\n", encoding="utf-8")

        cfg = LLMConfig(provider="openai", api_keys=["sk-main-ABCD1234"], tts_api_key="sk-tts-SECRET9999")
        job = m._create_job_record("Demo Audiobook", "txt", cfg, source_type="upload")
        job["status"] = "completed"
        job["output_files"]["primary"] = out_txt.name
        job["outputs"]["primary"] = f"/api/download/{out_txt.name}"
        m._persist_job(job, force=True)
        # Secret key never leaks into job config_dump
        assert job["config_dump"]["tts_api_key"] == ""

        wav_bytes = make_sine_wav(0.15, 520.0)

        async def fake_synth_text(text, ab_cfg, **kw):
            if ffmpeg_available():
                return wav_bytes, "wav"
            return b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" * 64, "mp3"

        monkeypatch.setattr("backend.audiobook.builder.synthesize_text", fake_synth_text)

        with TestClient(m.app, base_url="http://localhost:8088") as c:
            start_r = c.post(
                f"/api/jobs/{job['id']}/audiobook",
                json={"provider": "edge", "voice": "vi-VN-HoaiMyNeural", "rate": 1.0},
            )
            assert start_r.status_code == 200, start_r.text

            deadline = time.time() + 15.0
            ab = None
            while time.time() < deadline:
                cur = c.get(f"/api/jobs/{job['id']}").json()["job"]
                ab = cur.get("audiobook")
                if ab and ab.get("status") in ("completed", "failed", "cancelled"):
                    break
                time.sleep(0.05)

            assert ab is not None and ab["status"] == "completed", ab
            assert len(ab["chapters"]) == 1

            # Stream chapter 1 & full mp3
            ch_r = c.get(f"/api/audio/{job['id']}/chapter/1")
            assert ch_r.status_code == 200
            assert ch_r.headers["content-type"].startswith("audio/mpeg")
            assert len(ch_r.content) > 100

            full_r = c.get(f"/api/audio/{job['id']}/full")
            assert full_r.status_code == 200
            assert len(full_r.content) > 100

            # Deleting job removes audiobook files & chapter folder
            mp3_file = api_env / "outputs" / ab["output_files"]["mp3"]
            ch_dir = api_env / "outputs" / "audiobooks" / job["id"]
            assert mp3_file.is_file() and ch_dir.is_dir()

            del_r = c.delete(f"/api/jobs/{job['id']}")
            assert del_r.status_code == 200
            assert not mp3_file.exists()
            assert not ch_dir.exists()

    def test_auto_audiobook_failure_still_preserves_translated_book(api_env, monkeypatch):
        from helpers import FakeLLMClient

        in_txt = api_env / "downloads" / "sample_book.txt"
        in_txt.write_text(
            "Chapter 1 describes how teachers collaborate effectively in early childhood classrooms.",
            encoding="utf-8",
        )

        class FakeClient(FakeLLMClient):
            def __init__(self, config=None, cache=None, agent_event_cb=None):
                super().__init__(
                    config=config,
                    cache=cache,
                    handler=lambda s, u, m=None: "[[#0]]\nChương 1 mô tả cách giáo viên phối hợp hiệu quả trong lớp mầm non.",
                )

        async def broken_tts(*a, **kw):
            raise RuntimeError("Simulated TTS outage")

        monkeypatch.setattr(m, "TranslationLLMClient", FakeClient)
        monkeypatch.setattr("backend.audiobook.builder.synthesize_text", broken_tts)

        cfg = LLMConfig(
            provider="openai",
            api_keys=["sk-main-ABCD1234"],
            auto_glossary=False,
            auto_audiobook=True,
            tts_provider="edge",
        )
        job = m._create_job_record("Resilience Book", "txt", cfg, source_type="upload")
        run(m._execute_translation_pipeline(job["id"], str(in_txt), cfg))

        # Translated book MUST succeed even though TTS failed
        assert job["status"] == "completed"
        assert job["outputs"].get("primary")
        assert job["audiobook"]["status"] == "failed"
        assert "Simulated TTS outage" in (job["audiobook"]["error"] or "")

    def test_switching_tts_provider_clears_stale_model_and_base_url(api_env):
        cfg = LLMConfig(
            tts_provider="gemini",
            tts_model="gemini-3.8-flash-tts",
            tts_voice="Kore",
            tts_base_url="https://custom-gemini.example/v1beta",
        )
        switched = m._build_audiobook_config_from_llm(cfg, {"provider": "openai", "voice": "nova"})
        assert switched.provider == "openai"
        assert switched.effective_model() == "gpt-4o-mini-tts"
        assert switched.base_url == ""
        assert switched.effective_voice() == "nova"

    def test_pick_audiobook_source_prefers_mono_over_bilingual_pdf(api_env):
        mono = api_env / "outputs" / "book_vi_mono.pdf"
        bi = api_env / "outputs" / "book_vi_bilingual.pdf"
        mono.write_bytes(b"%PDF-1.4\n")
        bi.write_bytes(b"%PDF-1.4\n")
        job = {
            "format": "pdf",
            "bilingual": True,
            "output_files": {
                "primary": bi.name,
                "bilingual": bi.name,
                "mono": mono.name,
            },
        }
        picked = m._pick_audiobook_source_path(job)
        assert picked is not None and picked.name == mono.name


    def test_cache_endpoints_include_and_clear_tts_cache(api_env):
        tts_cache = AudioChunkCache(str(api_env / "tts_cache"))
        tts_cache.set("samplekey123", b"ID3" + b"\x00" * 100, "mp3")
        with TestClient(m.app, base_url="http://localhost:8088") as c:
            st = c.get("/api/cache/stats").json()
            assert st["ok"] is True
            assert st["tts_cache_stats"]["entries"] == 1

            cl = c.post("/api/cache/clear").json()
            assert cl["ok"] is True
            assert cl["removed_tts_entries"] == 1
            assert cl["tts_cache_stats"]["entries"] == 0


    def test_env_gemini_api_key_loads_into_settings_and_marks_gemini_tts_ready(api_env, monkeypatch):
        monkeypatch.setenv("BTH_GEMINI_API_KEY", "AIzaTestGeminiKey12345")
        cfg = m._load_saved_settings()
        assert cfg.gemini_api_keys == ["AIzaTestGeminiKey12345"]
        monkeypatch.setattr(m, "GLOBAL_SETTINGS", cfg)
        with TestClient(m.app, base_url="http://localhost:8088") as c:
            v = c.get("/api/audiobook/voices").json()
            assert v["provider_ready"]["edge"] is True
            assert v["provider_ready"]["gemini"] is True


def test_google_tts_splitter_and_edge_failover(tmp_path, monkeypatch):
    from backend.audiobook import tts_engines as te

    segs = te._split_for_google_tts(
        "Câu một rất rõ ràng. " + ("Nội dung dài cần tách mượt mà theo ranh giới từ " * 8),
        max_len=120,
    )
    assert len(segs) >= 3
    assert all(len(s) <= 120 for s in segs)

    # Reset cooldown and verify Edge failure seamlessly falls back to Google Voice TTS without raising
    monkeypatch.setattr(te, "_EDGE_COOLDOWN_UNTIL", 0.0)

    async def broken_edge(txt, cfg):
        raise RuntimeError("ConnectionClosedBeforeAudio 1006")

    async def ok_google(txt, cfg):
        return b"ID3" + b"\xff\xfb\x90\x00" * 32, "mp3"

    monkeypatch.setattr(te, "_synthesize_edge", broken_edge)
    monkeypatch.setattr(te, "_synthesize_google_tts", ok_google)

    data, ext = run(
        synthesize_text(
            "Xin chào kiểm tra dự phòng.",
            AudiobookConfig(provider="edge", voice="vi-VN-HoaiMyNeural"),
            cache=AudioChunkCache(str(tmp_path / "c")),
        )
    )
    assert ext == "mp3" and data.startswith(b"ID3")
    assert te._EDGE_COOLDOWN_UNTIL > time.time()


def test_m4b_timeout_does_not_fail_audiobook_mp3_and_zip(tmp_path, monkeypatch):
    import subprocess
    from backend.audiobook import builder as ab_builder

    src = tmp_path / "book.md"
    src.write_text("# Chương 1\n\nNội dung kiểm thử đóng gói M4B an toàn.", encoding="utf-8")
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    wav_sample = make_sine_wav(0.15, 440.0)

    async def fake_synth(text, cfg):
        if ffmpeg_available():
            return wav_sample, "wav"
        return b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" * 64, "mp3"

    def boom_m4b(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=["ffmpeg"], timeout=900)

    monkeypatch.setattr(ab_builder, "_build_m4b_with_chapters", boom_m4b)

    res = run(
        build_audiobook(
            input_path=str(src),
            outputs_dir=str(out_dir),
            job_id="m4btimeout1",
            book_title="Sách Dài",
            slug="sach_dai",
            lang_tag="vi",
            config=AudiobookConfig(provider="google_tts", voice="vi", export_m4b=True, export_chapter_zip=True),
            synthesizer=fake_synth,
        )
    )
    assert res["status"] == "completed"
    assert res["error"] is None
    assert "mp3" in res["outputs"] and "chapters_zip" in res["outputs"]
    assert "m4b" not in res["outputs"]
    assert (out_dir / res["output_files"]["mp3"]).is_file()
    assert (out_dir / res["output_files"]["chapters_zip"]).is_file()


def test_audiobook_falls_back_to_docx_when_pdf_has_no_text(tmp_path):
    # Create an empty image-only / blank PDF
    empty_pdf = tmp_path / "scan.pdf"
    pdf_doc = fitz.open()
    pdf_doc.new_page(width=400, height=600)
    pdf_doc.save(str(empty_pdf))
    pdf_doc.close()

    # Create a fallback DOCX with real text
    fb_docx = tmp_path / "translated.docx"
    d = docx.Document()
    d.add_heading("Chương 1: Dự phòng", level=1)
    d.add_paragraph("Nội dung được trích xuất thành công từ file Word dự phòng.")
    d.save(str(fb_docx))

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    wav_sample = make_sine_wav(0.15, 440.0)

    async def fake_synth(text, cfg):
        if ffmpeg_available():
            return wav_sample, "wav"
        return b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" * 64, "mp3"

    res = run(
        build_audiobook(
            input_path=str(empty_pdf),
            fallback_input_paths=[str(fb_docx)],
            outputs_dir=str(out_dir),
            job_id="pdf_fb_1",
            book_title="Sách PDF Scan",
            slug="sach_pdf_scan",
            lang_tag="vi",
            config=AudiobookConfig(provider="google_tts", voice="vi", export_m4b=False),
            synthesizer=fake_synth,
        )
    )
    assert res["status"] == "completed"
    assert res["total_chapters"] == 1
    assert res["chapters"][0]["title"] == "Chương 1: Dự phòng"


def test_narration_director_vietnamese_tn_and_breath_pacing():
    from backend.audiobook.narration_director import (
        build_chapter_narration_segments,
        normalize_vietnamese_for_speech,
        split_into_breath_groups,
    )

    norm = normalize_vietnamese_for_speech(
        "Phần IV: Vào lúc 15h30 ngày 25/12/2026 tại TP.HCM, TS. Lan cho biết tỷ lệ tăng 10-15% (active learning) với chi phí 50.000đ[1]",
        lang_code="vi",
        strip_english_gloss=True,
    )
    assert "Phần bốn" in norm
    assert "15 giờ 30 phút" in norm
    assert "ngày 25 tháng 12 năm 2026" in norm
    assert "Thành phố Hồ Chí Minh" in norm
    assert "Tiến sĩ Lan" in norm
    assert "từ 10 đến 15 phần trăm" in norm
    assert "50.000 đồng" in norm
    assert "active learning" not in norm
    assert "[1]" not in norm
    assert norm.endswith(".")

    long_sentence = (
        "Trong môi trường giáo dục mầm non hiện đại, việc xây dựng mối quan hệ tin cậy giữa giáo viên và trẻ nhỏ, "
        "kết hợp với quan sát tinh tế từng nhu cầu cảm xúc hàng ngày, giúp trẻ hình thành năng lực tự điều chỉnh "
        "và niềm hứng thú khám phá lâu dài trong suốt những năm đầu đời."
    )
    beats = split_into_breath_groups(long_sentence, max_words=24)
    assert len(beats) >= 2
    assert all(b.endswith((".", "!", "?", "…")) for b in beats)

    segs = build_chapter_narration_segments(
        "Chương 1: Khởi đầu",
        ["Đoạn một ngắn gọn.", "Đoạn hai tiếp nối mạch ý."],
        pacing="relaxed",
    )
    assert segs[0].kind == "CHAPTER_TITLE"
    assert segs[0].pause_after_ms > 1800
    assert segs[1].is_paragraph_end and segs[1].pause_after_ms > 1100


def test_azure_ssml_and_new_provider_defaults(tmp_path):
    from backend.audiobook.tts_engines import _build_ssml_for_azure

    ssml = _build_ssml_for_azure(
        "Câu một rất ấm áp — có điểm nhấn. Câu hai rõ ràng.",
        "vi-VN-HoaiMyNeural",
        "-6%",
        "-1Hz",
        "standard",
    )
    assert "<speak " in ssml and "<voice name=\"vi-VN-HoaiMyNeural\">" in ssml
    assert "<break time=" in ssml and "<prosody rate=\"-6%\"" in ssml

    assert AudiobookConfig(provider="elevenlabs").effective_model() == "eleven_v3"
    assert AudiobookConfig(provider="gemini").effective_model() == "gemini-3.8-flash-tts"
    for prov in ("vieneu", "vbee", "azure", "fpt"):
        with pytest.raises(RuntimeError, match="API Key"):
            run(synthesize_text("Xin chào", AudiobookConfig(provider=prov, api_key=""), cache=AudioChunkCache(str(tmp_path))))


def test_incremental_ch1_then_resume_skips_completed_and_sync_api(tmp_path):
    from backend.audiobook.sync_timings import cues_to_srt, cues_to_vtt

    src = tmp_path / "book.md"
    src.write_text(
        "# Chương 1: Khởi đầu\n\nCâu một chương một. Câu hai chương một.\n\n"
        "# Chương 2: Tiếp theo\n\nCâu một chương hai. Câu hai chương hai.\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    wav_sample = make_sine_wav(0.18, 440.0)
    calls = []

    async def fake_synth(text, cfg):
        calls.append(text)
        if ffmpeg_available():
            return wav_sample, "wav"
        return b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" * 64, "mp3"

    # Step 1: Test-generate Chapter 1 ONLY
    res1 = run(
        build_audiobook(
            input_path=str(src),
            outputs_dir=str(out_dir),
            job_id="inc_job_1",
            book_title="Sách Tăng Tiến",
            slug="sach_tang_tien",
            lang_tag="vi",
            config=AudiobookConfig(
                provider="google_tts",
                voice="vi",
                chapter_indices=[1],
                resume=True,
                generate_sync=True,
                mastering="fast",
                chapter_chime=False,
            ),
            synthesizer=fake_synth,
        )
    )
    assert res1["status"] == "partial"
    assert res1["is_partial"] is True
    assert res1["remaining_chapters"] == [2]
    assert res1["chapters"][0]["status"] == "ready"
    assert res1["chapters"][1]["status"] == "pending"
    assert res1["chapters"][0]["has_sync"] is True
    ch1_calls = len(calls)
    assert ch1_calls == 2  # title + body of Ch 1 only!

    sync_file = out_dir / "audiobooks" / "inc_job_1" / "chapters" / res1["chapters"][0]["sync_filename"]
    assert sync_file.is_file()
    sync_data = json.loads(sync_file.read_text(encoding="utf-8"))
    assert len(sync_data["cues"]) >= 2
    assert "-->" in cues_to_srt(sync_data["cues"])
    assert cues_to_vtt(sync_data["cues"]).startswith("WEBVTT")

    # Step 2: Resume remaining chapters — Ch 1 MUST be skipped (0 extra synth calls for Ch 1)!
    res2 = run(
        build_audiobook(
            input_path=str(src),
            outputs_dir=str(out_dir),
            job_id="inc_job_1",
            book_title="Sách Tăng Tiến",
            slug="sach_tang_tien",
            lang_tag="vi",
            config=AudiobookConfig(
                provider="google_tts",
                voice="vi",
                chapter_indices=None,
                resume=True,
                generate_sync=True,
                mastering="fast",
                chapter_chime=False,
            ),
            synthesizer=fake_synth,
        )
    )
    assert res2["status"] == "completed"
    assert res2["is_partial"] is False
    assert len(calls) == ch1_calls + 2  # ONLY Ch 2 synthesized!
    assert "mp3" in res2["outputs"] and "chapters_zip" in res2["outputs"]
    if ffmpeg_available():
        assert "m4b" in res2["outputs"]
