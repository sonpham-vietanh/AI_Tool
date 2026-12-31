"""Offline tests for Fonos-style Audiobook Delivery:
- Cover extraction & warm SVG cover art fallback (/api/books/{id}/cover)
- Listener Library Catalog (/api/library) with Visual Attachments & sorting
- Private Podcast RSS Feeds (/api/podcast/feed.xml & /api/podcast/{id}/feed.xml)
- PWA endpoints (/manifest.webmanifest, /sw.js, /listen, /listen/{id})
- Optional Fonos Intro/Outro & Custom Voice Clone IDs
"""
from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

import conftest
from backend.audiobook import (
    AudiobookConfig,
    build_library_catalog,
    build_podcast_rss_xml,
    generate_svg_cover,
)


def test_svg_cover_is_valid_xml_and_escapes_special_chars():
    svg_bytes = generate_svg_cover("Cẩm nang <Sư phạm> & Đổi mới", subtitle="Tác giả A", seed="job123")
    root = ET.fromstring(svg_bytes)
    assert root.tag.endswith("svg")
    text = svg_bytes.decode("utf-8")
    assert "&amp;" in text and "&lt;Sư phạm&gt;" in text


def test_intro_outro_and_custom_voice_id():
    base = AudiobookConfig(provider="vieneu", voice="duyen-ha-my")
    fp_base = base.audio_fingerprint()
    with_io = AudiobookConfig(provider="vieneu", voice="duyen-ha-my", intro_outro=True)
    assert with_io.audio_fingerprint() != fp_base

    # Custom voice clone IDs should pass through untouched
    cloned = AudiobookConfig(provider="vieneu", voice="voice_vietanh_teacher_01")
    assert cloned.effective_voice() == "voice_vietanh_teacher_01"
    el_clone = AudiobookConfig(provider="elevenlabs", voice="AbCdEf1234567890")
    assert el_clone.effective_voice() == "AbCdEf1234567890"


def test_legacy_v1_chapters_without_status_appear_in_library_and_rss(tmp_path):
    legacy_job = {
        "id": "leg1",
        "title": "Legacy Book",
        "status": "completed",
        "format": "pdf",
        "audiobook": {
            "status": "completed",
            "chapters": [
                {"index": 1, "title": "Phần 1", "filename": "01.mp3", "duration_sec": 120.0, "url": "/api/audio/leg1/chapter/1"}
            ],
        },
    }
    cat = build_library_catalog([legacy_job])
    assert cat[0]["has_audiobook"] is True and cat[0]["chapters_done"] == 1
    rss = build_podcast_rss_xml([legacy_job], tmp_path, "https://sach.toiluyen.com", single_book=True)
    assert "<item>" in rss and "https://sach.toiluyen.com/api/audio/leg1/chapter/1" in rss


def test_delivery_api_library_covers_rss_and_pwa(tmp_path, monkeypatch):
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

    # Create a fake chapter MP3 file on disk for RSS enclosure length
    ch_dir = storage / "outputs" / "audiobooks" / "book1" / "chapters"
    ch_dir.mkdir(parents=True)
    (ch_dir / "ch01.mp3").write_bytes(b"ID3" + b"\x00" * 1024)
    (storage / "outputs" / "book1_vi.pdf").write_bytes(b"%PDF-1.4\n")

    m.JOBS["book1"] = {
        "id": "book1",
        "title": "Nghệ Thuật Dạy Học",
        "status": "completed",
        "format": "pdf",
        "target_lang": "Tiếng Việt",
        "created_at": 1700000000.0,
        "output_files": {"primary": "book1_vi.pdf"},
        "outputs": {"primary": "/api/download/book1_vi.pdf"},
        "audiobook": {
            "status": "completed",
            "provider": "vieneu",
            "voice": "duyen-ha-my",
            "total_duration_sec": 325.0,
            "total_chapters": 1,
            "chapters": [
                {
                    "index": 1,
                    "title": "Chương 1: Khởi đầu",
                    "status": "ready",
                    "duration_sec": 325.0,
                    "filename": "ch01.mp3",
                    "stream_url": "/api/audio/book1/chapter/1",
                    "has_sync": True,
                    "sync_url": "/api/audio/book1/chapter/1/sync",
                }
            ],
            "outputs": {"mp3": "/api/download/book1.mp3", "m4b": "/api/download/book1.m4b"},
        },
    }
    m.JOBS["book2"] = {
        "id": "book2",
        "title": "Sách Chưa Thu Âm",
        "status": "completed",
        "format": "docx",
        "target_lang": "Tiếng Việt",
        "created_at": 1700000999.0,
        "outputs": {"primary": "/api/download/book2_vi.docx"},
    }

    try:
        with TestClient(m.app, base_url="http://localhost:8088") as client:
            # 1. Library sorts ready audiobooks first & includes visual attachments
            r_lib = client.get("/api/library")
            assert r_lib.status_code == 200
            books = r_lib.json()["books"]
            assert [b["id"] for b in books] == ["book1", "book2"]
            assert books[0]["has_audiobook"] is True
            assert books[0]["listen_url"] == "/listen/book1"
            assert books[0]["rss_url"] == "/api/podcast/book1/feed.xml"
            assert any(a["url"] == "/api/download/book1_vi.pdf" for a in books[0]["attachments"])

            # 2. Cover art endpoint returns SVG fallback cleanly
            r_cov = client.get("/api/books/book1/cover")
            assert r_cov.status_code == 200
            assert "svg" in r_cov.headers["content-type"]
            assert ET.fromstring(r_cov.content).tag.endswith("svg")

            # 3. Single-book & full-library Podcast RSS XML
            r_rss = client.get(
                "/api/podcast/book1/feed.xml",
                headers={"x-forwarded-proto": "https", "x-forwarded-host": "sach.toiluyen.com"},
            )
            assert r_rss.status_code == 200
            assert "rss+xml" in r_rss.headers["content-type"]
            rss_root = ET.fromstring(r_rss.content)
            enc = rss_root.find(".//item/enclosure")
            assert enc is not None
            assert enc.attrib["url"] == "https://sach.toiluyen.com/api/audio/book1/chapter/1"
            assert int(enc.attrib["length"]) == 1027

            r_all_rss = client.get("/api/podcast/feed.xml")
            assert r_all_rss.status_code == 200
            assert len(ET.fromstring(r_all_rss.content).findall(".//item")) == 1

            # 4. PWA manifest, Service Worker & Fonos Listener routes
            r_man = client.get("/manifest.webmanifest")
            assert r_man.status_code == 200 and r_man.json()["start_url"] == "/listen"
            r_sw = client.get("/sw.js")
            assert r_sw.status_code == 200
            assert r_sw.headers.get("service-worker-allowed") == "/"
            r_listen = client.get("/listen")
            assert r_listen.status_code == 200 and "listen.js" in r_listen.text
            r_listen_b = client.get("/listen/book1")
            assert r_listen_b.status_code == 200 and "listen.js" in r_listen_b.text

            # 5. Direct chapter MP3 download (?download=1) sets Content-Disposition: attachment
            r_stream = client.get("/api/audio/book1/chapter/1")
            assert r_stream.status_code == 200
            assert "attachment" not in (r_stream.headers.get("content-disposition") or "").lower()
            r_dl = client.get("/api/audio/book1/chapter/1?download=1")
            assert r_dl.status_code == 200
            assert "audio/mpeg" in r_dl.headers["content-type"]
            cd = r_dl.headers.get("content-disposition") or ""
            assert "attachment" in cd.lower() and ".mp3" in cd.lower()
    finally:
        c.close()
        jobs_store.configure(str(tmp_path / "jobs_after.db"))
