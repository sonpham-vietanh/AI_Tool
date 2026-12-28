"""Multi-provider async Text-to-Speech (TTS) engines with disk chunk caching."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import time
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import quote

import httpx

from .config import AudiobookConfig

logger = logging.getLogger(__name__)

# If Edge TTS is blocked/throttled on a datacenter IP, remember for 5 min so chunks immediately
# use Google Voice without waiting on repeated 8-second Edge timeouts.
_EDGE_COOLDOWN_UNTIL: float = 0.0


SAMPLE_TEXTS = {
    "vi": "Xin chào! Đây là giọng đọc sách nói chuẩn xuất bản từ AI Book Translator Hub.",
    "en": "Hello! This is a voice preview from AI Book Translator Hub.",
    "zh": "你好！这是来自 AI Book Translator Hub 的有声书试听样本。",
    "ja": "こんにちは。AI Book Translator Hub のオーディオブック試聴サンプルです。",
    "ko": "안녕하세요. AI Book Translator Hub 오디오북 음성 미리듣기입니다.",
    "fr": "Bonjour ! Voici un aperçu vocal généré par AI Book Translator Hub.",
    "de": "Hallo! Dies ist eine Hörprobe von AI Book Translator Hub.",
    "es": "¡Hola! Esta es una muestra de voz generada por AI Book Translator Hub.",
}


class AudioChunkCache:
    """Simple disk-backed audio chunk cache so interrupted builds & re-exports resume fast."""

    def __init__(self, cache_dir: Optional[str] = None):
        if not cache_dir:
            base_dir = Path(__file__).resolve().parent.parent
            storage_dir = Path(os.environ.get("BTH_DATA_DIR") or (base_dir / "storage"))
            cache_dir = str(storage_dir / "tts_cache")
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def make_key(
        text: str,
        provider: str,
        model: str,
        voice: str,
        rate: float,
        pitch: str,
    ) -> str:
        raw = f"v1|{provider.lower()}|{model.lower()}|{voice}|{rate:.2f}|{pitch}|{text.strip()}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

    def get(self, key: str) -> Optional[Tuple[bytes, str]]:
        for ext in ("mp3", "wav"):
            path = self.cache_dir / f"{key}.{ext}"
            if path.is_file():
                try:
                    data = path.read_bytes()
                    if len(data) >= 64:
                        return data, ext
                except Exception:
                    continue
        return None

    def set(self, key: str, data: bytes, ext: str) -> None:
        if not data or len(data) < 64:
            return
        safe_ext = "wav" if ext == "wav" else "mp3"
        target = self.cache_dir / f"{key}.{safe_ext}"
        tmp = self.cache_dir / f"{key}.{safe_ext}.tmp.{os.getpid()}"
        try:
            tmp.write_bytes(data)
            os.replace(tmp, target)
        except Exception as exc:
            logger.debug("TTS cache write failed: %s", exc)
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass

    def get_stats(self) -> dict:
        files = [
            p
            for p in self.cache_dir.glob("*")
            if p.is_file() and p.suffix.lower() in (".mp3", ".wav")
        ]
        total_bytes = sum(p.stat().st_size for p in files)
        return {
            "entries": len(files),
            "size_kb": round(total_bytes / 1024.0, 2),
            "cache_dir": str(self.cache_dir),
        }

    def clear(self) -> int:
        removed = 0
        for p in self.cache_dir.glob("*"):
            if p.is_file() and p.suffix.lower() in (".mp3", ".wav", ".tmp"):
                try:
                    p.unlink()
                    removed += 1
                except OSError:
                    continue
        return removed


def _rate_to_edge_percent(rate: float) -> str:
    pct = int(round((float(rate) - 1.0) * 100))
    pct = max(-45, min(60, pct))
    return f"+{pct}%" if pct >= 0 else f"{pct}%"


def _pcm16_to_wav(pcm_bytes: bytes, sample_rate: int = 24000, channels: int = 1) -> bytes:
    """Wrap raw 16-bit signed little-endian PCM into a valid RIFF WAV header."""
    byte_rate = sample_rate * channels * 2
    block_align = channels * 2
    data_size = len(pcm_bytes)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,  # PCM
        channels,
        sample_rate,
        byte_rate,
        block_align,
        16,
        b"data",
        data_size,
    )
    return header + pcm_bytes


_GTTS_SPLIT_RE = re.compile(r"(?<=[.!?…;:])\s+")


def _split_for_google_tts(text: str, max_len: int = 175) -> List[str]:
    """Split text cleanly into <=175 char segments respecting sentence/clause boundaries."""
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if not clean:
        return []
    if len(clean) <= max_len:
        return [clean]
    parts: List[str] = []
    for sent in _GTTS_SPLIT_RE.split(clean):
        sent = sent.strip()
        if not sent:
            continue
        if len(sent) <= max_len:
            if parts and len(parts[-1]) + len(sent) + 1 <= max_len:
                parts[-1] = f"{parts[-1]} {sent}"
            else:
                parts.append(sent)
            continue
        # Split long sentence on commas/spaces
        sub_buf: List[str] = []
        sub_len = 0
        for word in sent.split(" "):
            if not word:
                continue
            if len(word) > max_len:
                if sub_buf:
                    parts.append(" ".join(sub_buf))
                    sub_buf = []
                    sub_len = 0
                for i in range(0, len(word), max_len):
                    parts.append(word[i : i + max_len])
                continue
            if sub_buf and sub_len + len(word) + 1 > max_len:
                parts.append(" ".join(sub_buf))
                sub_buf = [word]
                sub_len = len(word)
            else:
                sub_buf.append(word)
                sub_len += len(word) + 1
        if sub_buf:
            parts.append(" ".join(sub_buf))
    return parts


def _apply_atempo_mp3_sync(mp3_bytes: bytes, rate: float) -> bytes:
    """Adjust MP3 playback speed cleanly using ffmpeg atempo when rate != 1.0."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin or abs(rate - 1.0) < 0.04:
        return mp3_bytes
    clamped = max(0.6, min(1.6, float(rate)))
    try:
        with tempfile.TemporaryDirectory(prefix="bth_tempo_") as td:
            in_p = Path(td) / "in.mp3"
            out_p = Path(td) / "out.mp3"
            in_p.write_bytes(mp3_bytes)
            kwargs = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "timeout": 45,
                "check": False,
            }
            if os.name == "nt":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-i",
                    str(in_p),
                    "-filter:a",
                    f"atempo={clamped:.2f}",
                    "-c:a",
                    "libmp3lame",
                    "-b:a",
                    "96k",
                    "-ar",
                    "24000",
                    "-ac",
                    "1",
                    str(out_p),
                ],
                **kwargs,
            )
            if proc.returncode == 0 and out_p.is_file() and out_p.stat().st_size > 64:
                return out_p.read_bytes()
    except Exception as exc:
        logger.debug("atempo skipped: %s", exc)
    return mp3_bytes


async def _synthesize_google_tts(text: str, config: AudiobookConfig) -> Tuple[bytes, str]:
    """Synthesize clean Vietnamese / multilingual speech via Google Translate TTS (zero key, VPS-safe)."""
    lang = (config.target_lang_code or "vi").strip()
    if config.provider == "google_tts" and config.effective_voice() in (
        "vi", "en", "zh-CN", "ja", "ko", "fr", "de", "es"
    ):
        tl = config.effective_voice()
    else:
        tl = "zh-CN" if lang.lower().startswith("zh") else lang.split("-")[0].lower() or "vi"

    segments = _split_for_google_tts(text, max_len=175)
    if not segments:
        raise ValueError("Đoạn văn bản đọc bị trống.")

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        "Referer": "https://translate.google.com/",
    }
    buf = bytearray()
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True, headers=headers) as client:
        for seg in segments:
            url = (
                f"https://translate.google.com/translate_tts"
                f"?ie=UTF-8&client=tw-ob&tl={quote(tl)}&q={quote(seg)}"
            )
            resp = await client.get(url)
            if resp.status_code >= 400 or len(resp.content) < 64:
                raise RuntimeError(f"Google Voice TTS lỗi HTTP {resp.status_code}")
            buf.extend(resp.content)

    raw_mp3 = bytes(buf)
    if abs(float(config.rate) - 1.0) >= 0.04:
        raw_mp3 = await asyncio.to_thread(_apply_atempo_mp3_sync, raw_mp3, float(config.rate))
    return raw_mp3, "mp3"


async def _synthesize_edge(text: str, config: AudiobookConfig) -> Tuple[bytes, str]:
    try:
        import edge_tts
    except ImportError as exc:
        raise RuntimeError(
            "Chưa cài thư viện 'edge-tts'. Chạy: pip install edge-tts"
        ) from exc

    voice = config.effective_voice()
    rate_str = _rate_to_edge_percent(config.rate)
    pitch = (config.pitch or "+0Hz").strip() or "+0Hz"

    # Force IPv4 in aiohttp to avoid 15-20s IPv6 SYN timeouts inside Linux/Docker containers
    connector = None
    try:
        import aiohttp

        connector = aiohttp.TCPConnector(family=socket.AF_INET)
    except Exception:
        connector = None

    try:
        kwargs = {"text": text, "voice": voice, "rate": rate_str, "pitch": pitch}
        if connector is not None:
            kwargs["connector"] = connector
        comm = edge_tts.Communicate(**kwargs)
        buf = bytearray()
        async for chunk in comm.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                buf.extend(chunk["data"])
    finally:
        if connector is not None:
            try:
                await connector.close()
            except Exception:
                pass
    if not buf:
        raise RuntimeError(f"Edge TTS trả về audio rỗng (giọng: {voice}).")
    return bytes(buf), "mp3"


async def _synthesize_openai(
    text: str,
    config: AudiobookConfig,
    fallback_api_key: str = "",
    fallback_base_url: str = "",
) -> Tuple[bytes, str]:
    api_key = (config.api_key or fallback_api_key or "").strip()
    if not api_key:
        raise RuntimeError(
            "Chưa có API Key cho OpenAI TTS. Nhập TTS API Key trong Cài đặt hoặc nhập Key ở Kho 1."
        )
    base_url = (config.base_url or fallback_base_url or "https://api.openai.com/v1").rstrip("/")
    url = f"{base_url}/audio/speech"
    payload = {
        "model": config.effective_model(),
        "input": text,
        "voice": config.effective_voice(),
        "speed": float(config.rate),
        "response_format": "mp3",
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(url, json=payload, headers=headers)
        if resp.status_code >= 400:
            detail = resp.text[:300]
            raise RuntimeError(f"OpenAI TTS lỗi HTTP {resp.status_code}: {detail}")
        data = resp.content
    if len(data) < 64:
        raise RuntimeError("OpenAI TTS trả về dữ liệu âm thanh rỗng.")
    return data, "mp3"


async def _synthesize_gemini(
    text: str,
    config: AudiobookConfig,
    fallback_api_key: str = "",
    fallback_base_url: str = "",
) -> Tuple[bytes, str]:
    api_key = (config.api_key or fallback_api_key or "").strip()
    if not api_key:
        raise RuntimeError(
            "Chưa có API Key cho Google Gemini TTS. Nhập TTS API Key hoặc Key ở Kho 2 (Gemini)."
        )
    model = config.effective_model()
    voice = config.effective_voice()
    base_url = (
        config.base_url
        or fallback_base_url
        or "https://generativelanguage.googleapis.com/v1beta"
    ).rstrip("/")

    headers = {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=150.0) as client:
        if "2.5" in model:
            # Classic generateContent TTS preview endpoint
            url = f"{base_url}/models/{model}:generateContent"
            payload = {
                "contents": [{"parts": [{"text": text}]}],
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {
                        "voiceConfig": {
                            "prebuiltVoiceConfig": {"voiceName": voice}
                        }
                    },
                },
            }
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code >= 400:
                raise RuntimeError(f"Gemini TTS lỗi HTTP {resp.status_code}: {resp.text[:300]}")
            body = resp.json()
            try:
                part = body["candidates"][0]["content"]["parts"][0]["inlineData"]
                raw = base64.b64decode(part["data"])
                mime = str(part.get("mimeType") or "").lower()
                if "wav" in mime or raw[:4] == b"RIFF":
                    return raw, "wav"
                return _pcm16_to_wav(raw, sample_rate=24000, channels=1), "wav"
            except Exception as exc:
                raise RuntimeError(f"Gemini TTS không trả về dữ liệu audio hợp lệ: {exc}") from exc
        else:
            # Current Gemini 3.8 TTS Interactions API
            url = f"{base_url}/interactions"
            payload = {
                "model": model,
                "input": [
                    {
                        "type": "user_input",
                        "content": [
                            {
                                "type": "text",
                                "text": text,
                                "annotations": [
                                    {
                                        "type": "speech_metadata",
                                        "style": config.style_instruction
                                        or "warm, clear, professional audiobook narration",
                                    }
                                ],
                            }
                        ],
                    }
                ],
                "response_format": {
                    "type": "audio",
                    "mime_type": "audio/wav",
                    "sample_rate": 24000,
                },
                "generation_config": {
                    "speech_config": [{"voice": voice}],
                },
            }
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code >= 400:
                raise RuntimeError(f"Gemini TTS lỗi HTTP {resp.status_code}: {resp.text[:300]}")
            body = resp.json()
            audio_b64 = None
            if isinstance(body.get("output_audio"), dict):
                audio_b64 = body["output_audio"].get("data")
            if not audio_b64 and isinstance(body.get("outputs"), list):
                for out in body["outputs"]:
                    if isinstance(out, dict) and out.get("type") == "audio" and out.get("data"):
                        audio_b64 = out["data"]
                        break
            if not audio_b64:
                raise RuntimeError("Gemini TTS không trả về audio data trong phản hồi.")
            raw = base64.b64decode(audio_b64)
            if raw[:4] != b"RIFF":
                raw = _pcm16_to_wav(raw, sample_rate=24000, channels=1)
            return raw, "wav"


async def _synthesize_elevenlabs(
    text: str,
    config: AudiobookConfig,
    fallback_api_key: str = "",
) -> Tuple[bytes, str]:
    api_key = (config.api_key or fallback_api_key or "").strip()
    if not api_key:
        raise RuntimeError("Chưa có API Key cho ElevenLabs. Hãy nhập TTS API Key trong Cài đặt.")
    voice_id = config.effective_voice()
    base_url = (config.base_url or "https://api.elevenlabs.io").rstrip("/")
    url = f"{base_url}/v1/text-to-speech/{voice_id}"
    payload = {
        "text": text,
        "model_id": config.effective_model(),
        "voice_settings": {
            "stability": 0.55,
            "similarity_boost": 0.75,
        },
    }
    headers = {
        "xi-api-key": api_key,
        "Content-Type": "application/json",
        "Accept": "audio/mpeg",
    }
    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(url, json=payload, headers=headers)
        if resp.status_code >= 400:
            raise RuntimeError(f"ElevenLabs lỗi HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.content
    if len(data) < 64:
        raise RuntimeError("ElevenLabs trả về dữ liệu âm thanh rỗng.")
    return data, "mp3"


async def synthesize_text(
    text: str,
    config: AudiobookConfig,
    *,
    cache: Optional[AudioChunkCache] = None,
    fallback_openai_key: str = "",
    fallback_openai_base_url: str = "",
    fallback_gemini_key: str = "",
    fallback_gemini_base_url: str = "",
    max_retries: int = 3,
) -> Tuple[bytes, str]:
    """Synthesize a chunk of text via the selected TTS provider with cache & retries."""
    clean = (text or "").strip()
    if not clean:
        raise ValueError("Đoạn văn bản đọc bị trống.")

    voice = config.effective_voice()
    model = config.effective_model()
    cache_key = AudioChunkCache.make_key(
        clean, config.provider, model, voice, config.rate, config.pitch
    )
    if cache is not None:
        hit = cache.get(cache_key)
        if hit is not None:
            return hit

    last_exc: Optional[Exception] = None
    global _EDGE_COOLDOWN_UNTIL
    attempts = 1 if config.provider == "edge" else max(1, max_retries)
    for attempt in range(attempts):
        try:
            if config.provider == "google_tts":
                audio_bytes, ext = await _synthesize_google_tts(clean, config)
            elif config.provider == "edge":
                if time.time() < _EDGE_COOLDOWN_UNTIL:
                    audio_bytes, ext = await _synthesize_google_tts(clean, config)
                else:
                    try:
                        audio_bytes, ext = await asyncio.wait_for(
                            _synthesize_edge(clean, config), timeout=8.0
                        )
                    except Exception as edge_exc:
                        logger.warning(
                            "Edge TTS unavailable/throttled (%s) — seamlessly falling back to Google Voice TTS for 5 min.",
                            edge_exc,
                        )
                        _EDGE_COOLDOWN_UNTIL = time.time() + 300.0
                        audio_bytes, ext = await _synthesize_google_tts(clean, config)
            elif config.provider == "openai":
                audio_bytes, ext = await _synthesize_openai(
                    clean,
                    config,
                    fallback_api_key=fallback_openai_key,
                    fallback_base_url=fallback_openai_base_url,
                )
            elif config.provider == "gemini":
                audio_bytes, ext = await _synthesize_gemini(
                    clean,
                    config,
                    fallback_api_key=fallback_gemini_key,
                    fallback_base_url=fallback_gemini_base_url,
                )
            elif config.provider == "elevenlabs":
                audio_bytes, ext = await _synthesize_elevenlabs(clean, config)
            else:
                raise RuntimeError(f"Nguồn giọng đọc '{config.provider}' chưa được hỗ trợ.")

            if cache is not None:
                cache.set(cache_key, audio_bytes, ext)
            return audio_bytes, ext
        except Exception as exc:
            last_exc = exc
            # Don't retry auth / missing-key errors
            msg = str(exc).lower()
            if any(k in msg for k in ("chưa có api key", "401", "403", "chưa cài")):
                raise
            if attempt + 1 < attempts:
                await asyncio.sleep(1.0 * (attempt + 1))

    raise RuntimeError(f"Không thể tổng hợp giọng đọc ({config.provider}): {last_exc}")


async def synthesize_sample(
    config: AudiobookConfig,
    sample_text: str = "",
    *,
    cache: Optional[AudioChunkCache] = None,
    fallback_openai_key: str = "",
    fallback_openai_base_url: str = "",
    fallback_gemini_key: str = "",
    fallback_gemini_base_url: str = "",
) -> Tuple[bytes, str]:
    """Generate a short preview audio clip for voice auditioning (cached for instant replay)."""
    lang = (config.target_lang_code or "vi").split("-")[0].strip().lower()
    text = (sample_text or "").strip() or SAMPLE_TEXTS.get(lang, SAMPLE_TEXTS["vi"])
    text = text[:450]
    return await synthesize_text(
        text,
        config,
        cache=cache,
        fallback_openai_key=fallback_openai_key,
        fallback_openai_base_url=fallback_openai_base_url,
        fallback_gemini_key=fallback_gemini_key,
        fallback_gemini_base_url=fallback_gemini_base_url,
        max_retries=2,
    )
