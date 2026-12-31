"""Offline tests for Flagship Audiobook OS Phase 2:
- Multi-Voice Casting per segment role (CHAPTER_TITLE, SUBHEADING, QUOTE, DIALOGUE, KEY_TAKEAWAY)
- Pronunciation Dictionary (single-pass acronym-safe spoken override, clean Read-Along display)
- Single-Segment / Block Regeneration (re-synthesizes only 1 segment, preserves rest, rebuilds M4B/MP3)
- 30-Second AI Catch-Up Recap (LLM + offline fallback + optional TTS audio)
- FastAPI Phase 2 endpoints (/prefs, /regenerate-segment, /recap, /voices casting_roles)
"""
from __future__ import annotations

import asyncio
import json
import math
import struct
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import conftest
from backend.audiobook import (
    CASTING_ROLES,
    AudiobookConfig,
    AudioChunkCache,
    ChapterScript,
    apply_pronunciation_dict,
    build_audiobook,
    build_chapter_narration_segments,
    extract_recap_excerpt,
    generate_catchup_recap,
    normalize_pronunciation_dict,
    regenerate_chapter_segment,
)
from backend.audiobook.tts_engines import _pcm16_to_wav


def run(coro):
    return asyncio.run(coro)


def make_sine_wav(duration_sec: float = 0.2, freq: float = 440.0, sample_rate: int = 24000) -> bytes:
    n = int(sample_rate * duration_sec)
    samples = [int(10000 * math.sin(2.0 * math.pi * freq * i / sample_rate)) for i in range(n)]
    return _pcm16_to_wav(struct.pack(f"<{n}h", *samples), sample_rate=sample_rate, channels=1)


# ------------------------------------------------------------------ 1. Config & Voice Casting
def test_voice_casting_and_fingerprint():
    base = AudiobookConfig(provider="gemini", voice="Sulafat")
    fp_empty = base.audio_fingerprint()
    assert base.voice_for_role("CHAPTER_TITLE") == "Sulafat"
    assert base.voice_for_role("DIALOGUE") == "Sulafat"

    cast = AudiobookConfig(
        provider="gemini",
        voice="Sulafat",
        voice_casting={"chapter_title": "Charon", "dialogue": "Puck", "unknown_role": "Kore"},
    )
    assert cast.voice_casting == {"CHAPTER_TITLE": "Charon", "DIALOGUE": "Puck"}
    assert cast.voice_for_role("CHAPTER_TITLE") == "Charon"
    assert cast.voice_for_role("DIALOGUE") == "Puck"
    assert cast.voice_for_role("NARRATION") == "Sulafat"
    assert cast.audio_fingerprint() != fp_empty
    assert len(CASTING_ROLES) >= 5


# ------------------------------------------------------------------ 2. Pronunciation Dictionary & Dialogue
def test_pronunciation_dict_single_pass_and_acronym_safety():
    entries = normalize_pronunciation_dict(
        [
            {"src": "TPOT", "dst": "Ti Pi Ô Ti"},
            {"term": "AI", "spoken": "Ây Ai"},
            {"term": "Kriete", "spoken": "Cờ-rít"},
            {"term": "  ", "spoken": "ignored"},
        ]
    )
    text = "Cô Kriete hỏi ai đang dùng TPOT và công cụ AI trong lớp học."
    spoken = apply_pronunciation_dict(text, entries)
    assert "Cờ-rít" in spoken
    assert "Ti Pi Ô Ti" in spoken
    assert "công cụ Ây Ai" in spoken
    assert "hỏi ai đang" in spoken  # lowercase Vietnamese 'ai' MUST NOT be replaced by acronym 'AI'


def test_narration_director_detects_dialogue_and_separates_spoken_text():
    paras = [
        'Giáo viên: "Hôm nay các con thấy thế nào?"',
        "— Con rất vui cô ạ!",
        "Công cụ TPOT giúp quan sát lớp học mầm non hiệu quả.",
    ]
    segs = build_chapter_narration_segments(
        "Chương 1: Mở đầu",
        paras,
        announce_chapters=True,
        pronunciation_dict=[{"term": "TPOT", "spoken": "Ti Pi Ô Ti"}],
    )
    kinds = [s.kind for s in segs]
    assert "CHAPTER_TITLE" in kinds
    assert "DIALOGUE" in kinds
    tpot_seg = next(s for s in segs if "TPOT" in s.text)
    assert "TPOT" in tpot_seg.text  # display text preserved for Read-Along
    assert "Ti Pi Ô Ti" in tpot_seg.spoken_text  # phonetic override for TTS


# ------------------------------------------------------------------ 3. Builder Multi-Voice + Segment Regeneration
def test_builder_multi_voice_pronunciation_and_single_segment_regen(tmp_path, monkeypatch):
    src_txt = tmp_path / "book.txt"
    src_txt.write_text(
        "Chương 1: Khởi đầu\n\n"
        'Giáo viên: "Chào các con buổi sáng!"\n\n'
        "Công cụ TPOT rất hữu ích cho lớp học mầm non.\n",
        encoding="utf-8",
    )

    tts_calls = []

    async def fake_synth_timings(text, cfg, **kwargs):
        tts_calls.append({"text": text, "voice": cfg.voice, "cache": kwargs.get("cache")})
        return make_sine_wav(0.18), "wav", []

    monkeypatch.setattr("backend.audiobook.builder.synthesize_text_with_timings", fake_synth_timings)

    cfg = AudiobookConfig(
        provider="gemini",
        voice="Sulafat",
        voice_casting={"CHAPTER_TITLE": "Charon", "DIALOGUE": "Puck"},
        pronunciation_dict=[{"term": "TPOT", "spoken": "Ti Pi Ô Ti"}],
        mastering="off",
        chapter_chime=False,
        export_m4b=False,
        export_chapter_zip=True,
    )
    cache = AudioChunkCache(str(tmp_path / "tts_cache"))
    res = run(
        build_audiobook(
            input_path=str(src_txt),
            outputs_dir=str(tmp_path / "outputs"),
            job_id="jobp2",
            book_title="Sách Giáo Dục",
            slug="sach_giao_duc",
            lang_tag="vi",
            config=cfg,
            cache=cache,
        )
    )
    assert res["status"] == "completed"
    voices_used = {c["voice"] for c in tts_calls}
    assert "Charon" in voices_used  # CHAPTER_TITLE cast voice
    assert "Puck" in voices_used  # DIALOGUE cast voice
    assert "Sulafat" in voices_used  # primary NARRATION voice
    assert any("Ti Pi Ô Ti" in c["text"] for c in tts_calls)

    # Verify Read-Along sync.json preserves clean display text ("TPOT") & emits seg_idx + segments
    ch_dir = tmp_path / "outputs" / "audiobooks" / "jobp2" / "chapters"
    sync_file = ch_dir / res["chapters"][0]["sync_filename"]
    sync_data = json.loads(sync_file.read_text(encoding="utf-8"))
    assert sync_data["segments"]
    assert any("TPOT" in c["text"] for c in sync_data["cues"])
    assert all("seg_idx" in c for c in sync_data["cues"])

    # Now regenerate ONLY the TPOT segment with a custom spoken override & different voice
    tpot_seg_idx = next(s["seg_idx"] for s in sync_data["segments"] if "TPOT" in s["display_text"])
    tts_calls.clear()
    regen = run(
        regenerate_chapter_segment(
            output_dir=str(tmp_path / "outputs"),
            job_id="jobp2",
            base_name="sach_giao_duc_vi_jobp2",
            book_title="Sách Giáo Dục",
            chapter_index=1,
            segment_index=tpot_seg_idx,
            config=cfg,
            spoken_text="Công cụ Ti-Pót rất hữu ích cho lớp học mầm non.",
            voice_override="Kore",
            cache=cache,
        )
    )
    assert len(tts_calls) == 1  # ONLY the 1 target segment was re-synthesized!
    assert tts_calls[0]["voice"] == "Kore"
    assert tts_calls[0]["cache"] is None  # forced fresh take
    assert "Ti-Pót" in tts_calls[0]["text"]
    assert regen["segment"]["voice"] == "Kore"
    assert regen["chapter"]["status"] == "ready"


# ------------------------------------------------------------------ 4. 30-Second AI Catch-Up Recap
def test_catchup_recap_llm_and_offline_fallback(monkeypatch):
    chapters = [
        ChapterScript(index=1, title="Chương 1: Nền tảng", paragraphs=["Chương một nói về xây dựng niềm tin trong lớp học."]),
        ChapterScript(
            index=2,
            title="Chương 2: Thực hành",
            paragraphs=["Phần đầu chương hai hướng dẫn quan sát trẻ vào giờ đón trẻ.", "Phần sau nói về tổng kết cuối ngày."],
        ),
    ]
    sync_manifest = {
        "cues": [
            {"id": 0, "start": 0.0, "end": 12.0, "text": "Phần đầu chương hai hướng dẫn quan sát trẻ vào giờ đón trẻ."},
            {"id": 1, "start": 45.0, "end": 60.0, "text": "Phần sau nói về tổng kết cuối ngày."},
        ]
    }
    ch_title, excerpt = extract_recap_excerpt(chapters, chapter_index=2, position_sec=15.0, sync_manifest=sync_manifest)
    assert ch_title == "Chương 2: Thực hành"
    assert "giờ đón trẻ" in excerpt
    assert "tổng kết cuối ngày" not in excerpt  # must not spoil ahead of listener position

    class DummyLLM:
        async def _call_llm_with_rotation(self, sys_p, user_p):
            return "Lần trước bạn đang nghe đến Chương 2 về cách quan sát trẻ vào giờ đón trẻ."

    async def fake_synth(text, cfg, **kwargs):
        return make_sine_wav(0.15), "wav"

    monkeypatch.setattr("backend.audiobook.recap.synthesize_text", fake_synth)

    res = run(
        generate_catchup_recap(
            llm_client=DummyLLM(),
            book_title="Cẩm nang lớp học",
            chapters=chapters,
            chapter_index=2,
            position_sec=15.0,
            sync_manifest=sync_manifest,
            tts_config=AudiobookConfig(provider="google_tts", voice="vi"),
            speak=True,
        )
    )
    assert res["used_llm"] is True
    assert "Lần trước bạn đang nghe" in res["recap_text"]
    assert res["audio_bytes"] and res["audio_ext"] == "wav"

    # Offline fallback when llm_client is None
    res_off = run(
        generate_catchup_recap(
            llm_client=None,
            book_title="Cẩm nang lớp học",
            chapters=chapters,
            chapter_index=2,
            position_sec=15.0,
            sync_manifest=sync_manifest,
            speak=False,
        )
    )
    assert res_off["used_llm"] is False
    assert "Chương 2" in res_off["recap_text"]
    assert res_off["audio_bytes"] is None


# ------------------------------------------------------------------ 5. FastAPI Endpoints
def test_phase2_api_endpoints(tmp_path, monkeypatch):
    if conftest.MAIN_IMPORT_ERROR is not None:
        pytest.skip(f"backend.main import error: {conftest.MAIN_IMPORT_ERROR!r}")

    import backend.main as m
    from backend import jobs_store
    from backend.llm.cache import TranslationCache
    from backend.llm.client import LLMConfig

    storage = tmp_path / "storage"
    for sub in ("downloads", "outputs", "fonts"):
        (storage / sub).mkdir(parents=True)
    monkeypatch.setattr(m, "STORAGE_DIR", storage)
    monkeypatch.setattr(m, "DOWNLOADS_DIR", storage / "downloads")
    monkeypatch.setattr(m, "OUTPUTS_DIR", storage / "outputs")
    monkeypatch.setattr(m, "FONTS_DIR", storage / "fonts")
    monkeypatch.setattr(m, "SETTINGS_FILE", storage / "settings.json")
    c = TranslationCache(str(storage / "cache.db"))
    monkeypatch.setattr(m, "default_cache", c)
    monkeypatch.setattr(m, "GLOBAL_SETTINGS", LLMConfig(provider="google_free", api_keys=[]))
    jobs_store.configure(str(storage / "jobs.db"))
    monkeypatch.setattr(m, "JOBS", {})
    m.AUDIOBOOK_TASKS.clear()
    m.AUDIOBOOK_CANCEL_EVENTS.clear()

    book_out = storage / "outputs" / "demo_vi.txt"
    book_out.write_text("Chương 1: Mở đầu\n\nNội dung giới thiệu về mô hình giáo dục hiện đại.\n", encoding="utf-8")
    m.JOBS["j1"] = {
        "id": "j1",
        "title": "Sách Demo",
        "status": "completed",
        "format": "txt",
        "target_lang_code": "vi",
        "output_files": {"primary": "demo_vi.txt"},
        "outputs": {},
        "agent_logs": [],
        "created_at": 1.0,
    }

    async def fake_synth_recap(text, cfg, **kwargs):
        return make_sine_wav(0.12), "wav"

    monkeypatch.setattr("backend.audiobook.recap.synthesize_text", fake_synth_recap)

    try:
        with TestClient(m.app, base_url="http://localhost:8088") as client:
            # 1. /api/audiobook/voices exposes casting_roles
            rv = client.get("/api/audiobook/voices")
            assert rv.status_code == 200
            assert len(rv.json().get("casting_roles") or []) >= 5

            # 2. PUT & GET /api/jobs/{id}/audiobook/prefs
            rp = client.put(
                "/api/jobs/j1/audiobook/prefs",
                json={
                    "voice_casting": {"chapter_title": "Charon", "bad_key": "X"},
                    "pronunciation_dict": [{"term": "TPOT", "spoken": "Ti Pi Ô Ti"}],
                },
            )
            assert rp.status_code == 200
            assert rp.json()["voice_casting"] == {"CHAPTER_TITLE": "Charon"}
            assert rp.json()["pronunciation_dict"] == [{"term": "TPOT", "spoken": "Ti Pi Ô Ti"}]

            rg = client.get("/api/jobs/j1/audiobook/prefs")
            assert rg.status_code == 200 and rg.json()["voice_casting"] == {"CHAPTER_TITLE": "Charon"}

            # 3. POST /api/jobs/{id}/audiobook/recap
            rr = client.post(
                "/api/jobs/j1/audiobook/recap",
                json={"chapter_index": 1, "position_sec": 20.0, "speak": True},
            )
            assert rr.status_code == 200
            rdata = rr.json()
            assert rdata["ok"] is True
            assert rdata["recap_text"]
            assert rdata["audio_base64"] and rdata["audio_mime"] == "audio/wav"
    finally:
        c.close()
        jobs_store.configure(str(tmp_path / "jobs_after.db"))
