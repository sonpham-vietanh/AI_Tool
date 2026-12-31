"""Multi-provider async Text-to-Speech (TTS) engines with disk chunk + timing sidecar caching."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import inspect
import json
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
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote
from xml.sax.saxutils import escape as xml_escape

import httpx

from .config import AudiobookConfig
from .mastering import make_room_tone_mp3
from .narration_director import SegmentKind, normalize_vietnamese_for_speech, resolve_style_for_role
from .voice_clones import LocalVieNeuEngine

logger = logging.getLogger(__name__)

# If Edge TTS is blocked/throttled on a datacenter IP, remember for 5 min so chunks immediately
# use Google Voice without waiting on repeated Edge timeouts.
_EDGE_COOLDOWN_UNTIL: float = 0.0


SAMPLE_TEXTS = {
    "vi": (
        "Chương một: Nghệ thuật lắng nghe. "
        "Trong mỗi trang sách hay, điều ở lại sâu sắc nhất không chỉ là kiến thức — "
        "mà là những khoảng lặng giúp ta suy ngẫm và lớn lên mỗi ngày."
    ),
    "en": (
        "Chapter one: The art of deep reading. "
        "In every great book, what stays with us is not only the knowledge, "
        "but the quiet pauses that let an idea truly sink in."
    ),
    "zh": "第一章：深度阅读的艺术。在每一本好书中，真正打动人心的不仅是知识，更是让人静心思考的片刻停顿。",
    "ja": "第一章、深い読書の技術。良い本の中で心に残るのは、知識だけでなく、静かに考える余白の時間です。",
    "ko": "제1장, 깊은 독서의 기술. 좋은 책에서 오래 남는 것은 지식뿐만 아니라 생각을 곱씹는 여유로운 쉼표입니다.",
    "fr": "Chapitre un : L'art d'écouter. Dans chaque grand livre, ce sont aussi les silences qui donnent tout leur sens aux mots.",
    "de": "Kapitel eins: Die Kunst des Zuhörens. In jedem guten Buch sind es auch die ruhigen Pausen, die Ideen lebendig machen.",
    "es": "Capítulo uno: El arte de escuchar. En todo buen libro, las pausas serenas permiten que cada idea cobre vida.",
}


class AudioChunkCache:
    """Disk-backed audio chunk cache + optional `.timings.json` sidecar for Read-Along sync."""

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
        style_tag: str = "",
    ) -> str:
        raw = f"v2|{provider.lower()}|{model.lower()}|{voice}|{rate:.2f}|{pitch}|{style_tag}|{text.strip()}"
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

    def get_timings(self, key: str) -> Optional[Dict[str, Any]]:
        path = self.cache_dir / f"{key}.timings.json"
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def set_timings(self, key: str, meta: Optional[Dict[str, Any]]) -> None:
        if not meta:
            return
        target = self.cache_dir / f"{key}.timings.json"
        tmp = self.cache_dir / f"{key}.timings.json.tmp.{os.getpid()}"
        try:
            tmp.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, target)
        except Exception:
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
            if p.is_file() and (
                p.suffix.lower() in (".mp3", ".wav", ".tmp") or p.name.endswith(".timings.json")
            ):
                try:
                    p.unlink()
                    removed += 1
                except OSError:
                    continue
        return removed


def _rate_to_edge_percent(rate: float, extra_delta: int = 0) -> str:
    pct = int(round((float(rate) - 1.0) * 100)) + int(extra_delta)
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
        1,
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
            parts.append(sent)
            continue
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


def _probe_mp3_duration_sync(path: Path) -> float:
    ffprobe = shutil.which("ffprobe")
    if ffprobe and path.is_file():
        try:
            kwargs: Dict[str, Any] = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "timeout": 15,
                "check": False,
            }
            if os.name == "nt":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(
                [
                    ffprobe,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(path),
                ],
                **kwargs,
            )
            if proc.returncode == 0:
                val = float(proc.stdout.decode("utf-8", errors="ignore").strip())
                if val > 0:
                    return val
        except Exception:
            pass
    try:
        return max(0.25, path.stat().st_size / 4000.0)
    except Exception:
        return 0.5


def _stitch_google_segments_with_pauses_sync(
    seg_pairs: List[Tuple[str, bytes]],
    rate: float,
    pacing: str,
) -> Tuple[bytes, List[Dict[str, Any]]]:
    """
    Join Google Voice TTS sentence slices with genuine room-tone breath pauses
    (instead of breathless zero-ms byte concat!) and compute exact sentence cues.
    """
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin or len(seg_pairs) == 1:
        raw = b"".join(b for _, b in seg_pairs)
        if abs(rate - 1.0) >= 0.04:
            raw = _apply_atempo_mp3_sync(raw, rate)
        return raw, []

    pause_scale = {"relaxed": 1.25, "standard": 1.0, "brisk": 0.72}.get(pacing, 1.0)
    sent_pause_ms = int(round(420 * pause_scale))
    clamped_rate = max(0.6, min(1.6, float(rate)))
    apply_tempo = abs(clamped_rate - 1.0) >= 0.04

    with tempfile.TemporaryDirectory(prefix="bth_gtts_") as td:
        td_path = Path(td)
        pause_mp3 = td_path / "_pause.mp3"
        has_pause = make_room_tone_mp3(pause_mp3, sent_pause_ms, ffmpeg_bin, sample_rate=24000, bitrate="96k")
        pause_dur = _probe_mp3_duration_sync(pause_mp3) if has_pause else 0.0

        concat_lines: List[str] = []
        cues: List[Dict[str, Any]] = []
        cursor = 0.0
        for idx, (seg_txt, raw_bytes) in enumerate(seg_pairs):
            in_p = td_path / f"in_{idx:03d}.mp3"
            std_p = td_path / f"std_{idx:03d}.mp3"
            in_p.write_bytes(raw_bytes)
            af = f"atempo={clamped_rate:.2f},afade=t=in:st=0:d=0.012" if apply_tempo else "afade=t=in:st=0:d=0.012"
            kwargs: Dict[str, Any] = {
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
                    "-nostdin",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    str(in_p),
                    "-af",
                    af,
                    "-c:a",
                    "libmp3lame",
                    "-b:a",
                    "96k",
                    "-ar",
                    "24000",
                    "-ac",
                    "1",
                    str(std_p),
                ],
                **kwargs,
            )
            use_p = std_p if (proc.returncode == 0 and std_p.is_file() and std_p.stat().st_size > 64) else in_p
            dur = _probe_mp3_duration_sync(use_p)
            cues.append(
                {
                    "start": round(cursor, 3),
                    "end": round(cursor + dur, 3),
                    "text": seg_txt,
                }
            )
            cursor += dur
            p_esc = use_p.resolve().as_posix().replace("'", "'\\''")
            concat_lines.append(f"file '{p_esc}'")
            if has_pause and idx + 1 < len(seg_pairs):
                pa_esc = pause_mp3.resolve().as_posix().replace("'", "'\\''")
                concat_lines.append(f"file '{pa_esc}'")
                cursor += pause_dur

        list_txt = td_path / "concat.txt"
        list_txt.write_text("\n".join(concat_lines), encoding="utf-8")
        out_p = td_path / "merged.mp3"
        kwargs2: Dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "timeout": 60,
            "check": False,
        }
        if os.name == "nt":
            kwargs2["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc_m = subprocess.run(
            [
                ffmpeg_bin,
                "-nostdin",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_txt),
                "-c",
                "copy",
                str(out_p),
            ],
            **kwargs2,
        )
        if proc_m.returncode == 0 and out_p.is_file() and out_p.stat().st_size > 64:
            return out_p.read_bytes(), cues

    raw_fb = b"".join(b for _, b in seg_pairs)
    if apply_tempo:
        raw_fb = _apply_atempo_mp3_sync(raw_fb, clamped_rate)
    return raw_fb, []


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
            kwargs: Dict[str, Any] = {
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
                    "-nostdin",
                    "-loglevel",
                    "error",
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


async def _synthesize_google_tts(
    text: str,
    config: AudiobookConfig,
) -> Tuple[bytes, str, Optional[Dict[str, Any]]]:
    """Synthesize clean Vietnamese / multilingual speech via Google Translate TTS with breath pauses."""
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
    seg_pairs: List[Tuple[str, bytes]] = []
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True, headers=headers) as client:
        for seg in segments:
            url = (
                f"https://translate.google.com/translate_tts"
                f"?ie=UTF-8&client=tw-ob&tl={quote(tl)}&q={quote(seg)}"
            )
            resp = await client.get(url)
            if resp.status_code >= 400 or len(resp.content) < 64:
                raise RuntimeError(f"Google Voice TTS lỗi HTTP {resp.status_code}")
            seg_pairs.append((seg, resp.content))

    raw_mp3, cues = await asyncio.to_thread(
        _stitch_google_segments_with_pauses_sync,
        seg_pairs,
        float(config.rate),
        config.pacing,
    )
    timings = {"source": "google_segment", "cues": cues} if cues else None
    return raw_mp3, "mp3", timings


async def _synthesize_edge(
    text: str,
    config: AudiobookConfig,
    role: SegmentKind = "NARRATION",
) -> Tuple[bytes, str, Optional[Dict[str, Any]]]:
    try:
        import edge_tts
    except ImportError as exc:
        raise RuntimeError(
            "Chưa cài thư viện 'edge-tts'. Chạy: pip install edge-tts"
        ) from exc

    style = resolve_style_for_role(config.narration_mood, role)
    voice = config.effective_voice()
    rate_str = _rate_to_edge_percent(config.rate, extra_delta=style["edge_rate_delta"])
    pitch = (config.pitch if config.pitch and config.pitch != "+0Hz" else style["edge_pitch"]) or "+0Hz"

    connector = None
    try:
        import aiohttp

        connector = aiohttp.TCPConnector(family=socket.AF_INET)
    except Exception:
        connector = None

    try:
        kwargs: Dict[str, Any] = {"text": text, "voice": voice, "rate": rate_str, "pitch": pitch}
        sig = inspect.signature(edge_tts.Communicate.__init__)
        if "boundary" in sig.parameters:
            kwargs["boundary"] = "SentenceBoundary"
        if connector is not None and "connector" in sig.parameters:
            kwargs["connector"] = connector
        comm = edge_tts.Communicate(**kwargs)
        buf = bytearray()
        cues: List[Dict[str, Any]] = []
        async for chunk in comm.stream():
            ctype = chunk.get("type")
            if ctype == "audio" and chunk.get("data"):
                buf.extend(chunk["data"])
            elif ctype in ("SentenceBoundary", "WordBoundary") and chunk.get("text"):
                off_s = float(chunk.get("offset") or 0) / 10_000_000.0
                dur_s = float(chunk.get("duration") or 0) / 10_000_000.0
                cues.append(
                    {
                        "start": round(off_s, 3),
                        "end": round(off_s + max(0.05, dur_s), 3),
                        "text": str(chunk["text"]).strip(),
                    }
                )
    finally:
        if connector is not None:
            try:
                await connector.close()
            except Exception:
                pass
    if not buf:
        raise RuntimeError(f"Edge TTS trả về audio rỗng (giọng: {voice}).")
    timings = {"source": "edge_sentence", "cues": cues} if cues else None
    return bytes(buf), "mp3", timings


def _build_ssml_for_azure(
    text: str,
    voice: str,
    rate_pct: str,
    pitch: str,
    pacing: str,
) -> str:
    """Build valid Azure Speech SSML with natural sentence & clause `<break>` breathing."""
    scale = {"relaxed": 1.25, "standard": 1.0, "brisk": 0.72}.get(pacing, 1.0)
    sent_ms = int(round(460 * scale))
    clause_ms = int(round(220 * scale))
    sents = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", (text or "").strip()) if s.strip()]
    parts: List[str] = []
    for s in sents:
        esc = xml_escape(s)
        # Subtle breathing beat at em-dashes
        esc = esc.replace(" — ", f' <break time="{clause_ms}ms"/> ')
        parts.append(esc)
    inner = f' <break time="{sent_ms}ms"/> '.join(parts)
    lang_attr = "vi-VN" if voice.lower().startswith("vi-") else "en-US"
    return (
        f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="{lang_attr}">'
        f'<voice name="{xml_escape(voice)}">'
        f'<prosody rate="{xml_escape(rate_pct)}" pitch="{xml_escape(pitch)}">{inner}</prosody>'
        f"</voice></speak>"
    )


async def _synthesize_azure(
    text: str,
    config: AudiobookConfig,
    role: SegmentKind = "NARRATION",
    fallback_api_key: str = "",
) -> Tuple[bytes, str]:
    api_key = (config.api_key or fallback_api_key or os.environ.get("BTH_AZURE_SPEECH_KEY") or "").strip()
    if not api_key:
        raise RuntimeError(
            "Chưa có API Key cho Microsoft Azure Speech (gói F0 miễn phí 500k ký tự/tháng). "
            "Nhập TTS API Key trong Cài đặt hoặc cấu hình BTH_AZURE_SPEECH_KEY."
        )
    region = (config.azure_region or os.environ.get("BTH_AZURE_SPEECH_REGION") or "eastasia").strip()
    base_url = (config.base_url or f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1").strip()
    if not base_url.endswith("/cognitiveservices/v1") and "microsoft.com" in base_url:
        base_url = base_url.rstrip("/") + "/cognitiveservices/v1"

    style = resolve_style_for_role(config.narration_mood, role)
    voice = config.effective_voice()
    rate_pct = _rate_to_edge_percent(config.rate, extra_delta=style["edge_rate_delta"])
    pitch = (config.pitch if config.pitch and config.pitch != "+0Hz" else style["edge_pitch"]) or "+0Hz"
    ssml = _build_ssml_for_azure(text, voice, rate_pct, pitch, config.pacing)

    headers = {
        "Ocp-Apim-Subscription-Key": api_key,
        "Content-Type": "application/ssml+xml",
        "X-Microsoft-OutputFormat": "audio-24khz-96kbitrate-mono-mp3",
        "User-Agent": "AIBookTranslatorHub/3.1",
    }
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(base_url, content=ssml.encode("utf-8"), headers=headers)
        if resp.status_code >= 400:
            raise RuntimeError(f"Azure Speech lỗi HTTP {resp.status_code}: {resp.text[:260]}")
        data = resp.content
    if len(data) < 64:
        raise RuntimeError("Azure Speech trả về dữ liệu âm thanh rỗng.")
    return data, "mp3"


async def _synthesize_vieneu(
    text: str,
    config: AudiobookConfig,
    fallback_api_key: str = "",
) -> Tuple[bytes, str]:
    api_key = (config.api_key or fallback_api_key or os.environ.get("BTH_VIENEU_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError(
            "Chưa có API Key cho VieNeu v4 Cloud (api.vieneu.io). "
            "Nhập TTS API Key trong Cài đặt hoặc cấu hình BTH_VIENEU_API_KEY."
        )
    base_url = (config.base_url or "https://api.vieneu.io/api/v1").rstrip("/")
    url = f"{base_url}/audio/speech" if not base_url.endswith("/audio/speech") else base_url
    payload = {
        "model": config.effective_model() or "tts-1",
        "voice": config.effective_voice(),
        "input": text,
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
            raise RuntimeError(f"VieNeu v4 Cloud lỗi HTTP {resp.status_code}: {resp.text[:260]}")
        data = resp.content
    if len(data) < 64:
        raise RuntimeError("VieNeu v4 Cloud trả về dữ liệu âm thanh rỗng.")
    return data, "mp3"


async def _synthesize_vbee(
    text: str,
    config: AudiobookConfig,
    role: SegmentKind = "NARRATION",
    fallback_api_key: str = "",
) -> Tuple[bytes, str]:
    api_key = (config.api_key or fallback_api_key or os.environ.get("BTH_VBEE_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError(
            "Chưa có API Key cho Vbee Studio TTS (vbee.vn). "
            "Nhập TTS API Key trong Cài đặt hoặc cấu hình BTH_VBEE_API_KEY."
        )
    app_id = (config.vbee_app_id or os.environ.get("BTH_VBEE_APP_ID") or "").strip()
    base_url = (config.base_url or "https://vbee.vn/api/v1/tts").strip()
    style = resolve_style_for_role(config.narration_mood, role)
    scale = {"relaxed": 1.25, "standard": 1.0, "brisk": 0.72}.get(config.pacing, 1.0)
    sent_ms = int(round(450 * scale))
    sents = [xml_escape(s.strip()) for s in re.split(r"(?<=[.!?…])\s+", text.strip()) if s.strip()]
    break_tag = f' <break time="{sent_ms}ms"/> '
    ssml_text = f"<speak>{break_tag.join(sents)}</speak>"

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if app_id:
        headers["App-Id"] = app_id

    payload: Dict[str, Any] = {
        "app_id": app_id,
        "response_type": "indirect",
        "input_text": ssml_text,
        "voice_code": config.effective_voice(),
        "audio_type": "mp3",
        "bitrate": 128,
        "speed_rate": round(max(0.7, min(1.4, float(config.rate))), 2),
        "emphasisIntensity": style["vbee_emphasis"],
    }
    async with httpx.AsyncClient(timeout=90.0, follow_redirects=True) as client:
        resp = await client.post(base_url, json=payload, headers=headers)
        if resp.status_code >= 400:
            raise RuntimeError(f"Vbee TTS lỗi HTTP {resp.status_code}: {resp.text[:260]}")
        ctype = (resp.headers.get("content-type") or "").lower()
        if "audio/" in ctype or resp.content[:3] == b"ID3":
            return resp.content, "mp3"
        body = resp.json()
        res_obj = body.get("result") or body.get("data") or body
        audio_url = res_obj.get("audio_link") or res_obj.get("audioUrl") or res_obj.get("url")
        req_id = res_obj.get("request_id") or res_obj.get("requestId")
        if not audio_url and req_id:
            status_url = f"{base_url.rstrip('/')}/{req_id}"
            for _ in range(30):
                await asyncio.sleep(1.2)
                st_r = await client.get(status_url, headers=headers)
                if st_r.status_code >= 400:
                    continue
                st_j = st_r.json()
                st_res = st_j.get("result") or st_j.get("data") or st_j
                audio_url = st_res.get("audio_link") or st_res.get("audioUrl")
                if audio_url:
                    break
                if str(st_res.get("status") or "").upper() in ("FAILED", "ERROR"):
                    raise RuntimeError(f"Vbee TTS xử lý thất bại: {st_res}")
        if not audio_url:
            raise RuntimeError(f"Vbee TTS không trả về link audio: {str(body)[:240]}")
        dl = await client.get(audio_url)
        if dl.status_code >= 400 or len(dl.content) < 64:
            raise RuntimeError(f"Không tải được file audio từ Vbee (HTTP {dl.status_code}).")
        return dl.content, "mp3"


async def _synthesize_fpt(
    text: str,
    config: AudiobookConfig,
    fallback_api_key: str = "",
) -> Tuple[bytes, str]:
    api_key = (config.api_key or fallback_api_key or os.environ.get("BTH_FPT_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError(
            "Chưa có API Key cho FPT.AI TTS (miễn phí 100k ký tự/tháng). "
            "Nhập TTS API Key trong Cài đặt hoặc cấu hình BTH_FPT_API_KEY."
        )
    url = (config.base_url or "https://api.fpt.ai/hmi/tts/v5").strip()
    # Map rate 0.7..1.5 to FPT speed -3..+3
    fpt_speed = max(-3, min(3, int(round((float(config.rate) - 1.0) * 6))))
    headers = {
        "api-key": api_key,
        "voice": config.effective_voice(),
        "speed": str(fpt_speed),
        "format": "mp3",
    }
    async with httpx.AsyncClient(timeout=90.0, follow_redirects=True) as client:
        resp = await client.post(url, content=text.encode("utf-8"), headers=headers)
        if resp.status_code >= 400:
            raise RuntimeError(f"FPT.AI TTS lỗi HTTP {resp.status_code}: {resp.text[:260]}")
        body = resp.json()
        if int(body.get("error") or 0) != 0:
            raise RuntimeError(f"FPT.AI TTS lỗi: {body.get('message') or body}")
        async_url = body.get("async")
        if not async_url:
            raise RuntimeError(f"FPT.AI TTS không trả về đường dẫn audio: {body}")
        # FPT.AI renders audio asynchronously to the returned CDN URL (~1-6s)
        for wait_i in range(25):
            await asyncio.sleep(0.8 if wait_i < 5 else 1.2)
            dl = await client.get(async_url)
            if dl.status_code == 200 and len(dl.content) >= 256:
                return dl.content, "mp3"
    raise RuntimeError("FPT.AI TTS hết thời gian chờ file audio sẵn sàng.")


async def _synthesize_openai(
    text: str,
    config: AudiobookConfig,
    role: SegmentKind = "NARRATION",
    fallback_api_key: str = "",
    fallback_base_url: str = "",
) -> Tuple[bytes, str]:
    api_key = (
        config.api_key
        or fallback_api_key
        or os.environ.get("BTH_OPENAI_TTS_API_KEY")
        or ""
    ).strip()
    if not api_key:
        raise RuntimeError(
            "Chưa có API Key cho OpenAI TTS. Nhập TTS API Key trong Cài đặt hoặc nhập Key ở Kho 1."
        )
    base_url = (config.base_url or fallback_base_url or "https://api.openai.com/v1").rstrip("/")
    url = f"{base_url}/audio/speech"
    model = config.effective_model()
    payload: Dict[str, Any] = {
        "model": model,
        "input": text,
        "voice": config.effective_voice(),
        "speed": float(config.rate),
        "response_format": "mp3",
    }
    if "gpt-4o" in model.lower():
        style = resolve_style_for_role(config.narration_mood, role)
        payload["instructions"] = config.style_instruction or style["openai_instructions"]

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
    role: SegmentKind = "NARRATION",
    fallback_api_key: str = "",
    fallback_base_url: str = "",
) -> Tuple[bytes, str]:
    api_key = (
        config.api_key
        or fallback_api_key
        or os.environ.get("BTH_GEMINI_API_KEY")
        or os.environ.get("GEMINI_API_KEY")
        or ""
    ).strip()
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

    style = resolve_style_for_role(config.narration_mood, role)
    turn_style = (config.style_instruction or style["gemini_style"] or "").strip()

    headers = {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=150.0) as client:
        if "2.5" in model:
            url = f"{base_url}/models/{model}:generateContent"
            prompt_txt = (
                f"Đọc đoạn văn sau theo phong cách ({turn_style}), nhấn nhá tự nhiên và ngắt nghỉ rõ ràng:\n\n{text}"
                if turn_style
                else text
            )
            payload = {
                "contents": [{"parts": [{"text": prompt_txt}]}],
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
            # Current Gemini 3.8 TTS Interactions API (strict transcript + speech_metadata.style separation)
            url = f"{base_url}/interactions"
            content_item: Dict[str, Any] = {"type": "text", "text": text}
            if turn_style:
                content_item["annotations"] = [
                    {
                        "type": "speech_metadata",
                        "style": turn_style,
                    }
                ]
            payload = {
                "model": model,
                "input": [{"type": "user_input", "content": [content_item]}],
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
    role: SegmentKind = "NARRATION",
    fallback_api_key: str = "",
) -> Tuple[bytes, str]:
    api_key = (
        config.api_key
        or fallback_api_key
        or os.environ.get("BTH_ELEVENLABS_API_KEY")
        or ""
    ).strip()
    if not api_key:
        raise RuntimeError("Chưa có API Key cho ElevenLabs. Hãy nhập TTS API Key trong Cài đặt.")
    voice_id = config.effective_voice()
    base_url = (config.base_url or "https://api.elevenlabs.io").rstrip("/")
    url = f"{base_url}/v1/text-to-speech/{voice_id}?output_format=mp3_44100_128"
    style = resolve_style_for_role(config.narration_mood, role)
    payload = {
        "text": text,
        "model_id": config.effective_model(),
        "voice_settings": {
            "stability": style["elevenlabs_stability"],
            "similarity_boost": 0.78,
            "style": style["elevenlabs_style"],
            "use_speaker_boost": True,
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


async def synthesize_text_with_timings(
    text: str,
    config: AudiobookConfig,
    *,
    role: SegmentKind = "NARRATION",
    cache: Optional[AudioChunkCache] = None,
    fallback_openai_key: str = "",
    fallback_openai_base_url: str = "",
    fallback_gemini_key: str = "",
    fallback_gemini_base_url: str = "",
    max_retries: int = 3,
) -> Tuple[bytes, str, Optional[Dict[str, Any]]]:
    """Synthesize a speech beat with optional native/segment timings and isolated caching."""
    clean = (text or "").strip()
    if not clean:
        raise ValueError("Đoạn văn bản đọc bị trống.")

    voice = config.effective_voice()
    model = config.effective_model()
    style_tag = f"{config.narration_mood}|{config.pacing}|{role}"
    cache_key = AudioChunkCache.make_key(
        clean, config.provider, model, voice, config.rate, config.pitch, style_tag=style_tag
    )
    if cache is not None:
        hit = cache.get(cache_key)
        if hit is not None:
            return hit[0], hit[1], cache.get_timings(cache_key)

    last_exc: Optional[Exception] = None
    global _EDGE_COOLDOWN_UNTIL
    attempts = 1 if config.provider == "edge" else max(1, max_retries)
    for attempt in range(attempts):
        try:
            timings: Optional[Dict[str, Any]] = None
            actual_provider = config.provider

            if config.provider == "google_tts":
                res = await _synthesize_google_tts(clean, config)
                if len(res) == 3:
                    audio_bytes, ext, timings = res
                else:
                    audio_bytes, ext = res  # type: ignore[misc]
            elif config.provider == "edge":
                if time.time() < _EDGE_COOLDOWN_UNTIL:
                    actual_provider = "google_tts"
                    res = await _synthesize_google_tts(clean, config)
                    audio_bytes, ext = res[0], res[1]
                    timings = res[2] if len(res) == 3 else None
                else:
                    try:
                        res = await asyncio.wait_for(
                            _synthesize_edge(clean, config, role=role), timeout=18.0
                        )
                        audio_bytes, ext = res[0], res[1]
                        timings = res[2] if len(res) == 3 else None
                    except Exception as edge_exc:
                        logger.warning(
                            "Edge TTS unavailable/throttled (%s) — seamlessly falling back to Google Voice TTS for 5 min.",
                            edge_exc,
                        )
                        _EDGE_COOLDOWN_UNTIL = time.time() + 300.0
                        actual_provider = "google_tts"
                        res = await _synthesize_google_tts(clean, config)
                        audio_bytes, ext = res[0], res[1]
                        timings = res[2] if len(res) == 3 else None
            elif config.provider == "vieneu_local":
                audio_bytes, ext = await LocalVieNeuEngine.synthesize_async(
                    clean,
                    voice_id=config.effective_voice(),
                    rate=float(config.rate),
                    storage_dir=(cache.cache_dir.parent if cache is not None else None),
                )
            elif config.provider == "azure":
                audio_bytes, ext = await _synthesize_azure(clean, config, role=role)
            elif config.provider == "vieneu":
                audio_bytes, ext = await _synthesize_vieneu(clean, config)
            elif config.provider == "vbee":
                audio_bytes, ext = await _synthesize_vbee(clean, config, role=role)
            elif config.provider == "fpt":
                audio_bytes, ext = await _synthesize_fpt(clean, config)
            elif config.provider == "openai":
                audio_bytes, ext = await _synthesize_openai(
                    clean,
                    config,
                    role=role,
                    fallback_api_key=fallback_openai_key,
                    fallback_base_url=fallback_openai_base_url,
                )
            elif config.provider == "gemini":
                audio_bytes, ext = await _synthesize_gemini(
                    clean,
                    config,
                    role=role,
                    fallback_api_key=fallback_gemini_key,
                    fallback_base_url=fallback_gemini_base_url,
                )
            elif config.provider == "elevenlabs":
                audio_bytes, ext = await _synthesize_elevenlabs(clean, config, role=role)
            else:
                raise RuntimeError(f"Nguồn giọng đọc '{config.provider}' chưa được hỗ trợ.")

            if cache is not None:
                # Isolate fallback audio under its actual provider key so Edge cache is never poisoned
                save_key = (
                    cache_key
                    if actual_provider == config.provider
                    else AudioChunkCache.make_key(
                        clean, actual_provider, "google-tts", config.target_lang_code or "vi", config.rate, config.pitch, style_tag=style_tag
                    )
                )
                cache.set(save_key, audio_bytes, ext)
                if timings:
                    cache.set_timings(save_key, timings)
            return audio_bytes, ext, timings
        except Exception as exc:
            last_exc = exc
            msg = str(exc).lower()
            if any(k in msg for k in ("chưa có api key", "401", "403", "chưa cài")):
                raise
            if attempt + 1 < attempts:
                await asyncio.sleep(1.0 * (attempt + 1))

    raise RuntimeError(f"Không thể tổng hợp giọng đọc ({config.provider}): {last_exc}")


async def synthesize_text(
    text: str,
    config: AudiobookConfig,
    *,
    role: SegmentKind = "NARRATION",
    cache: Optional[AudioChunkCache] = None,
    fallback_openai_key: str = "",
    fallback_openai_base_url: str = "",
    fallback_gemini_key: str = "",
    fallback_gemini_base_url: str = "",
    max_retries: int = 3,
) -> Tuple[bytes, str]:
    """Backward-compatible synthesis entry returning `(audio_bytes, ext)`."""
    audio_bytes, ext, _ = await synthesize_text_with_timings(
        text,
        config,
        role=role,
        cache=cache,
        fallback_openai_key=fallback_openai_key,
        fallback_openai_base_url=fallback_openai_base_url,
        fallback_gemini_key=fallback_gemini_key,
        fallback_gemini_base_url=fallback_gemini_base_url,
        max_retries=max_retries,
    )
    return audio_bytes, ext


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
    """Generate a short preview audio clip (defaulting to a rhythmic sample or real book excerpt)."""
    lang = (config.target_lang_code or "vi").split("-")[0].strip().lower()
    text = (sample_text or "").strip() or SAMPLE_TEXTS.get(lang, SAMPLE_TEXTS["vi"])
    text = normalize_vietnamese_for_speech(
        text[:450],
        lang_code=lang,
        strip_english_gloss=config.strip_english_gloss,
    )
    return await synthesize_text(
        text,
        config,
        role="NARRATION",
        cache=cache,
        fallback_openai_key=fallback_openai_key,
        fallback_openai_base_url=fallback_openai_base_url,
        fallback_gemini_key=fallback_gemini_key,
        fallback_gemini_base_url=fallback_gemini_base_url,
        max_retries=2,
    )
