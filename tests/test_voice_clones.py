"""Offline tests for self-hosted Voice Cloning & VieNeu-TTS local engine (`vieneu_local`)."""
from __future__ import annotations

import struct
import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

import conftest
from backend.audiobook import (
    AudiobookConfig,
    LocalVieNeuEngine,
    create_cloned_voice,
    delete_cloned_voice,
    get_cloned_voice,
    get_cloned_voice_audio_path,
    is_cloned_voice_id,
    list_cloned_voices,
)


def _make_sine_wav_bytes(duration_sec: float = 2.5, sample_rate: int = 24000) -> bytes:
    n = int(duration_sec * sample_rate)
    t = np.linspace(0, duration_sec, n, endpoint=False)
    samples = (0.25 * np.sin(2.0 * np.pi * 220.0 * t) * 32767.0).astype("<i2").tobytes()
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(samples),
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        sample_rate,
        sample_rate * 2,
        2,
        16,
        b"data",
        len(samples),
    )
    return header + samples


def test_voice_clone_crud_and_validation(tmp_path: Path):
    storage = tmp_path / "storage"
    wav_bytes = _make_sine_wav_bytes(3.0)

    # Create
    vc = create_cloned_voice(
        name="Giọng TVC Anh Minh",
        audio_bytes=wav_bytes,
        original_filename="minh_tvc.wav",
        gender="male",
        denoise=True,
        storage_dir=storage,
    )
    vid = vc["id"]
    assert is_cloned_voice_id(vid)
    assert vc["name"] == "Giọng TVC Anh Minh"
    assert vc["duration_sec"] >= 2.5
    assert vc["is_clone"] is True

    # Verify normalized WAV exists and is readable
    wav_path = get_cloned_voice_audio_path(vid, storage)
    assert wav_path is not None and wav_path.is_file()
    with wave.open(str(wav_path), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getnframes() > 0

    # List & Get
    listed = list_cloned_voices(storage)
    assert len(listed) == 1 and listed[0]["id"] == vid
    assert get_cloned_voice(vid, storage)["name"] == "Giọng TVC Anh Minh"

    # Reject too-short clip
    with pytest.raises(ValueError):
        create_cloned_voice(
            name="Quá ngắn",
            audio_bytes=_make_sine_wav_bytes(0.3),
            original_filename="short.wav",
            storage_dir=storage,
        )

    # Reject bad extension
    with pytest.raises(ValueError):
        create_cloned_voice(
            name="Bad ext",
            audio_bytes=wav_bytes,
            original_filename="hack.exe",
            storage_dir=storage,
        )

    # Delete
    assert delete_cloned_voice(vid, storage) is True
    assert list_cloned_voices(storage) == []
    assert not wav_path.exists()


def test_vieneu_local_config_resolves_presets_and_clone_ids():
    cfg_preset = AudiobookConfig(provider="vieneu_local", voice="Trúc Ly")
    assert cfg_preset.effective_voice() == "Trúc Ly"

    cfg_clone = AudiobookConfig(provider="vieneu_local", voice="clone_abcdef1234")
    assert cfg_clone.effective_voice() == "clone_abcdef1234"
    assert cfg_clone.audio_fingerprint() != cfg_preset.audio_fingerprint()


def test_voice_clone_api_endpoints_and_mocked_preview(tmp_path: Path, monkeypatch):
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

    # Mock LocalVieNeuEngine._ensure_loaded so unit test stays fast & offline
    class _FakeVieneu:
        sample_rate = 48000

        def infer(self, text, ref_audio=None, voice=None, **kwargs):
            assert ref_audio is not None or voice is not None
            return np.zeros(48000, dtype=np.float32)

    monkeypatch.setattr(LocalVieNeuEngine, "_ensure_loaded", classmethod(lambda cls, storage_dir=None: _FakeVieneu()))

    try:
        with TestClient(m.app, base_url="http://localhost:8088") as client:
            # 1. Upload a cloned voice
            wav_bytes = _make_sine_wav_bytes(3.0)
            r_up = client.post(
                "/api/audiobook/voice-clones",
                data={"name": "Giọng TVC Demo", "gender": "female", "denoise": "true"},
                files={"file": ("tvc_demo.wav", wav_bytes, "audio/wav")},
            )
            assert r_up.status_code == 200
            body = r_up.json()
            assert body["ok"] is True
            vid = body["voice"]["id"]

            # 2. Catalog includes vieneu_local and prepends the new cloned voice
            r_cat = client.get("/api/audiobook/voices")
            assert r_cat.status_code == 200
            cat = r_cat.json()
            assert "vieneu_local" in cat["providers"]
            assert cat["voices"]["vieneu_local"][0]["id"] == vid
            assert cat["voices"]["vieneu_local"][0]["is_clone"] is True

            # 3. Sample audio endpoint streams WAV
            r_samp = client.get(f"/api/audiobook/voice-clones/{vid}/sample")
            assert r_samp.status_code == 200
            assert "wav" in r_samp.headers["content-type"]

            # 4. Preview endpoint synthesizes via mocked local engine
            r_prev = client.post(
                f"/api/audiobook/voice-clones/{vid}/preview",
                json={"text": "Xin chào thử nghiệm giọng đọc."},
            )
            assert r_prev.status_code == 200
            assert "wav" in r_prev.headers["content-type"]
            assert r_prev.content[:4] == b"RIFF"

            # 5. Delete cloned voice
            r_del = client.delete(f"/api/audiobook/voice-clones/{vid}")
            assert r_del.status_code == 200
            assert r_del.json()["voices"] == []
    finally:
        c.close()
        jobs_store.configure(str(tmp_path / "jobs_after.db"))
