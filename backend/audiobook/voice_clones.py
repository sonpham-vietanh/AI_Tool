"""Self-hosted Vietnamese Voice Cloning & local VieNeu-TTS v3 Turbo (ONNX CPU) engine.

Stores user-uploaded reference clips persistently under `<storage_dir>/voice_clones/`
(converted via FFmpeg to clean 48 kHz mono 16-bit PCM WAV) and runs `vieneu` v3 Turbo
on CPU via ONNX Runtime with bounded thread count so it never starves co-hosted services.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

ALLOWED_AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".webm", ".mp4"}
MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB
MAX_REFERENCE_SECONDS = 25.0
MIN_REFERENCE_SECONDS = 1.2
_SAFE_VOICE_ID_RE = re.compile(r"^clone_[a-z0-9]{6,20}$")

# Curated 24 kHz / 48 kHz Vietnamese built-in voices shipped inside VieNeu-TTS v3 Nano (CPU-fast)
VIENEU_LOCAL_PRESETS: List[Dict[str, str]] = [
    {"id": "Mỹ Duyên", "name": "Mỹ Duyên (Nữ · Bắc · Phong cách đọc truyện)", "lang": "vi", "gender": "female"},
    {"id": "Trúc Ly", "name": "Trúc Ly (Nữ · Bắc · Tự nhiên, chuẩn sách nói)", "lang": "vi", "gender": "female"},
    {"id": "Anh Khôi", "name": "Anh Khôi (Nam · Bắc · Kể chuyện trầm ấm)", "lang": "vi", "gender": "male"},
    {"id": "Đức Trí", "name": "Đức Trí (Nam · Bắc · Đọc truyện truyền cảm)", "lang": "vi", "gender": "male"},
    {"id": "Ái Hân", "name": "Ái Hân (Nữ · Nam · Sáng rõ, dễ nghe)", "lang": "vi", "gender": "female"},
    {"id": "Minh Quân", "name": "Minh Quân (Nam · Bắc · Tự nhiên, rõ chữ)", "lang": "vi", "gender": "male"},
    {"id": "Mai Anh", "name": "Mai Anh (Nữ · Bắc · Tin tức, mạch lạc)", "lang": "vi", "gender": "female"},
    {"id": "Xuân Tiên", "name": "Xuân Tiên (Nữ · Bắc · Rõ ràng, sư phạm)", "lang": "vi", "gender": "female"},
    {"id": "Adam", "name": "Adam (Nam · Nam · Tự nhiên)", "lang": "vi", "gender": "male"},
]

_STORE_LOCK = threading.RLock()


def _resolve_storage_dir(storage_dir: Optional[Path] = None) -> Path:
    if storage_dir is not None:
        return Path(storage_dir)
    env_dir = os.environ.get("BTH_DATA_DIR")
    if env_dir:
        return Path(env_dir)
    return Path(__file__).resolve().parent.parent / "storage"


def _clones_dir(storage_dir: Optional[Path] = None) -> Path:
    d = _resolve_storage_dir(storage_dir) / "voice_clones"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _manifest_path(storage_dir: Optional[Path] = None) -> Path:
    return _clones_dir(storage_dir) / "voices.json"


def _read_manifest(storage_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    path = _manifest_path(storage_dir)
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return [x for x in raw if isinstance(x, dict) and x.get("id")]
    except Exception as exc:
        logger.warning("Failed reading voice_clones manifest: %s", exc)
    return []


def _write_manifest(entries: List[Dict[str, Any]], storage_dir: Optional[Path] = None) -> None:
    path = _manifest_path(storage_dir)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def is_cloned_voice_id(voice_id: str) -> bool:
    return bool(_SAFE_VOICE_ID_RE.fullmatch((voice_id or "").strip()))


def list_cloned_voices(storage_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    with _STORE_LOCK:
        cdir = _clones_dir(storage_dir)
        out: List[Dict[str, Any]] = []
        for item in _read_manifest(storage_dir):
            vid = str(item.get("id") or "")
            fn = str(item.get("filename") or f"{vid}.wav")
            if not is_cloned_voice_id(vid):
                continue
            wav_path = cdir / Path(fn).name
            if not wav_path.is_file():
                continue
            rec = dict(item)
            rec["is_clone"] = True
            rec["sample_url"] = f"/api/audiobook/voice-clones/{vid}/sample"
            out.append(rec)
        out.sort(key=lambda x: float(x.get("created_at") or 0.0), reverse=True)
        return out


def get_cloned_voice(voice_id: str, storage_dir: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    vid = (voice_id or "").strip()
    if not is_cloned_voice_id(vid):
        return None
    for item in list_cloned_voices(storage_dir):
        if item.get("id") == vid:
            return item
    return None


def get_cloned_voice_audio_path(voice_id: str, storage_dir: Optional[Path] = None) -> Optional[Path]:
    vid = (voice_id or "").strip()
    if not is_cloned_voice_id(vid):
        return None
    cdir = _clones_dir(storage_dir).resolve()
    meta = get_cloned_voice(vid, storage_dir)
    fn = str((meta or {}).get("filename") or f"{vid}.wav")
    target = (cdir / Path(fn).name).resolve()
    if target.parent != cdir or not target.is_file():
        return None
    return target


def _probe_wav_duration(path: Path) -> float:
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
    # Fallback RIFF WAV duration parser (works even without ffprobe in unit tests)
    try:
        import wave

        with wave.open(str(path), "rb") as wf:
            frames = wf.getnframes()
            sr = wf.getframerate()
            if sr > 0:
                return frames / float(sr)
    except Exception:
        pass
    return 0.0


def _convert_to_clean_reference_wav(src_bytes: bytes, ext: str, dst_wav: Path) -> float:
    """Normalize uploaded audio (any format) to mono 48kHz 16-bit PCM WAV (capped at 25s)."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        with tempfile.TemporaryDirectory(prefix="bth_vclone_") as td:
            in_path = Path(td) / f"input{ext}"
            in_path.write_bytes(src_bytes)
            kwargs: Dict[str, Any] = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "timeout": 60,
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
                    str(in_path),
                    "-t",
                    f"{MAX_REFERENCE_SECONDS:.1f}",
                    "-ac",
                    "1",
                    "-ar",
                    "48000",
                    "-c:a",
                    "pcm_s16le",
                    str(dst_wav),
                ],
                **kwargs,
            )
            if proc.returncode != 0 or not dst_wav.is_file() or dst_wav.stat().st_size < 1024:
                err = proc.stderr.decode("utf-8", errors="ignore").strip()[:220]
                raise ValueError(f"Không thể đọc file âm thanh tải lên (FFmpeg): {err or 'định dạng không hợp lệ'}")
    else:
        if ext != ".wav" or src_bytes[:4] != b"RIFF":
            raise ValueError("Máy chủ thiếu FFmpeg nên hiện chỉ nhận trực tiếp file .WAV chuẩn PCM.")
        dst_wav.write_bytes(src_bytes)

    dur = _probe_wav_duration(dst_wav)
    if dur < MIN_REFERENCE_SECONDS:
        try:
            dst_wav.unlink(missing_ok=True)
        except OSError:
            pass
        raise ValueError(
            f"Đoạn ghi âm quá ngắn ({dur:.1f}s). Vui lòng tải file giọng sạch dài ít nhất 3–15 giây."
        )
    return round(dur, 2)


def create_cloned_voice(
    *,
    name: str,
    audio_bytes: bytes,
    original_filename: str = "sample.wav",
    description: str = "",
    gender: str = "unknown",
    denoise: bool = True,
    storage_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    clean_name = re.sub(r"\s+", " ", (name or "").strip())[:80]
    if not clean_name:
        raise ValueError("Vui lòng đặt tên cho giọng đọc (ví dụ: Giọng TVC - Anh Minh).")
    if not audio_bytes or len(audio_bytes) < 512:
        raise ValueError("File âm thanh bị trống hoặc quá nhỏ.")
    if len(audio_bytes) > MAX_UPLOAD_BYTES:
        raise ValueError("File âm thanh vượt quá giới hạn 25 MB. Hãy cắt gọn đoạn 5–20 giây sạch nhất.")

    ext = Path(original_filename or "sample.wav").suffix.lower() or ".wav"
    if ext not in ALLOWED_AUDIO_EXTS:
        raise ValueError(
            f"Định dạng '{ext}' chưa hỗ trợ. Hãy tải file .WAV, .MP3, .M4A, .OGG hoặc .FLAC."
        )

    clean_gender = (gender or "unknown").strip().lower()
    if clean_gender not in ("female", "male", "neutral", "unknown"):
        clean_gender = "unknown"

    voice_id = f"clone_{uuid.uuid4().hex[:10]}"
    cdir = _clones_dir(storage_dir)
    dst_wav = cdir / f"{voice_id}.wav"

    dur = _convert_to_clean_reference_wav(audio_bytes, ext, dst_wav)

    entry: Dict[str, Any] = {
        "id": voice_id,
        "name": clean_name,
        "description": (description or "").strip()[:200],
        "gender": clean_gender,
        "denoise": bool(denoise),
        "duration_sec": dur,
        "filename": dst_wav.name,
        "created_at": time.time(),
    }

    with _STORE_LOCK:
        entries = _read_manifest(storage_dir)
        entries.append(entry)
        _write_manifest(entries, storage_dir)

    out = dict(entry)
    out["is_clone"] = True
    out["sample_url"] = f"/api/audiobook/voice-clones/{voice_id}/sample"
    return out


def delete_cloned_voice(voice_id: str, storage_dir: Optional[Path] = None) -> bool:
    vid = (voice_id or "").strip()
    if not is_cloned_voice_id(vid):
        return False
    with _STORE_LOCK:
        entries = _read_manifest(storage_dir)
        kept = [e for e in entries if e.get("id") != vid]
        removed_meta = next((e for e in entries if e.get("id") == vid), None)
        if removed_meta is None:
            return False
        _write_manifest(kept, storage_dir)
        cdir = _clones_dir(storage_dir).resolve()
        fn = str(removed_meta.get("filename") or f"{vid}.wav")
        target = (cdir / Path(fn).name).resolve()
        if target.parent == cdir:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
        return True


def _float32_to_pcm16_wav(wav_samples: Any, sample_rate: int = 48000) -> bytes:
    """Encode float32 [-1, 1] mono waveform array into 16-bit signed PCM RIFF WAV bytes."""
    import numpy as np

    arr = np.asarray(wav_samples, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        return b""
    arr = np.clip(arr, -1.0, 1.0)
    pcm16 = (arr * 32767.0).astype("<i2").tobytes()
    channels = 1
    byte_rate = sample_rate * channels * 2
    block_align = channels * 2
    data_size = len(pcm16)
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
    return header + pcm16


def _apply_atempo_wav_sync(wav_bytes: bytes, rate: float) -> bytes:
    if abs(float(rate) - 1.0) < 0.04:
        return wav_bytes
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return wav_bytes
    clamped = max(0.6, min(1.6, float(rate)))
    with tempfile.TemporaryDirectory(prefix="bth_vlrate_") as td:
        in_p = Path(td) / "in.wav"
        out_p = Path(td) / "out.wav"
        in_p.write_bytes(wav_bytes)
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
                "pcm_s16le",
                str(out_p),
            ],
            **kwargs,
        )
        if proc.returncode == 0 and out_p.is_file() and out_p.stat().st_size > 128:
            return out_p.read_bytes()
    return wav_bytes


class LocalVieNeuEngine:
    """Lazy, thread-bounded singleton wrapper around `vieneu` v3 Turbo ONNX CPU engine."""

    _init_lock = threading.Lock()
    _infer_lock = threading.Lock()
    _instance: Any = None
    _loading: bool = False
    _last_error: str = ""

    @classmethod
    def _configured_mode(cls) -> str:
        m = (os.environ.get("BTH_VIENEU_LOCAL_MODE", "v3nano") or "v3nano").strip().lower()
        return m if m in ("v3nano", "v3turbo") else "v3nano"

    @classmethod
    def _configured_threads(cls) -> int:
        try:
            t = int(os.environ.get("BTH_VIENEU_LOCAL_THREADS", "4"))
            return max(1, min(8, t))
        except (TypeError, ValueError):
            return 4

    @classmethod
    def _configured_precision(cls) -> str:
        p = (os.environ.get("BTH_VIENEU_LOCAL_PRECISION", "fp32") or "fp32").strip().lower()
        return p if p in ("fp32", "int8") else "fp32"

    @classmethod
    def is_package_installed(cls) -> bool:
        try:
            import importlib.util

            return importlib.util.find_spec("vieneu") is not None
        except Exception:
            return False

    @classmethod
    def get_status(cls) -> Dict[str, Any]:
        return {
            "installed": cls.is_package_installed(),
            "loaded": cls._instance is not None,
            "loading": cls._loading,
            "error": cls._last_error,
            "mode": cls._configured_mode(),
            "threads": cls._configured_threads(),
            "precision": cls._configured_precision(),
        }

    @classmethod
    def _ensure_loaded(cls, storage_dir: Optional[Path] = None) -> Any:
        if cls._instance is not None:
            return cls._instance
        with cls._init_lock:
            if cls._instance is not None:
                return cls._instance
            if not cls.is_package_installed():
                raise RuntimeError(
                    "Chưa cài gói `vieneu` cho engine mô phỏng giọng nội bộ. "
                    "Hãy cài `pip install vieneu` hoặc rebuild Docker image."
                )
            cls._loading = True
            cls._last_error = ""
            try:
                # Persist HuggingFace ONNX weights under persistent /data/hf_cache
                hf_dir = _resolve_storage_dir(storage_dir) / "hf_cache"
                hf_dir.mkdir(parents=True, exist_ok=True)
                os.environ.setdefault("HF_HOME", str(hf_dir))
                os.environ.setdefault("HUGGINGFACE_HUB_CACHE", str(hf_dir / "hub"))

                from vieneu import Vieneu

                mode = cls._configured_mode()
                threads = cls._configured_threads()
                precision = cls._configured_precision()
                logger.info(
                    "Loading local VieNeu-TTS (%s ONNX CPU, threads=%d, HF_HOME=%s)...",
                    mode,
                    threads,
                    os.environ.get("HF_HOME"),
                )
                if mode == "v3nano":
                    cls._instance = Vieneu(mode="v3nano", threads=threads)
                else:
                    cls._instance = Vieneu(
                        mode="v3turbo",
                        backend="onnx",
                        precision=precision,
                        threads=threads,
                    )
                return cls._instance
            except Exception as exc:
                cls._last_error = str(exc)
                raise RuntimeError(f"Không thể khởi tạo VieNeu-TTS nội bộ: {exc}") from exc
            finally:
                cls._loading = False

    @classmethod
    def synthesize_sync(
        cls,
        text: str,
        *,
        voice_id: str,
        rate: float = 1.0,
        storage_dir: Optional[Path] = None,
    ) -> Tuple[bytes, str]:
        clean = (text or "").strip()
        if not clean:
            raise ValueError("Đoạn văn bản đọc bị trống.")

        tts = cls._ensure_loaded(storage_dir)
        vid = (voice_id or "").strip()
        mode = cls._configured_mode()

        ref_wav: Optional[Path] = None
        ref_denoise = True
        if is_cloned_voice_id(vid):
            meta = get_cloned_voice(vid, storage_dir)
            ref_wav = get_cloned_voice_audio_path(vid, storage_dir)
            if not ref_wav or not ref_wav.is_file():
                raise RuntimeError(
                    f"Không tìm thấy file giọng clone '{vid}'. Hãy tải lại giọng mẫu trong Kho Giọng Riêng."
                )
            ref_denoise = bool((meta or {}).get("denoise", True))

        extra_kw: Dict[str, Any] = {}
        if mode == "v3nano":
            extra_kw["steps"] = 12

        with cls._infer_lock:
            if ref_wav is not None:
                wav = tts.infer(
                    clean,
                    ref_audio=str(ref_wav),
                    denoise=ref_denoise,
                    use_ref_codes=True,
                    apply_watermark=False,
                    **extra_kw,
                )
            else:
                # Resolve built-in preset voice (fallback Mỹ Duyên / Trúc Ly / default)
                preset_name = vid or "Mỹ Duyên"
                if hasattr(tts, "resolve_voice_name") and not tts.resolve_voice_name(preset_name):
                    for fb in ("Mỹ Duyên", "Trúc Ly", "Ngọc Huyền", "Minh Quân"):
                        if tts.resolve_voice_name(fb):
                            preset_name = fb
                            break
                wav = tts.infer(
                    clean,
                    voice=preset_name,
                    apply_watermark=False,
                    **extra_kw,
                )

        sr = int(getattr(tts, "sample_rate", 24000) or 24000)
        wav_bytes = _float32_to_pcm16_wav(wav, sample_rate=sr)
        if len(wav_bytes) < 128:
            raise RuntimeError("VieNeu-TTS nội bộ trả về âm thanh rỗng.")
        if abs(float(rate) - 1.0) >= 0.04:
            wav_bytes = _apply_atempo_wav_sync(wav_bytes, float(rate))
        return wav_bytes, "wav"

    @classmethod
    async def synthesize_async(
        cls,
        text: str,
        *,
        voice_id: str,
        rate: float = 1.0,
        storage_dir: Optional[Path] = None,
    ) -> Tuple[bytes, str]:
        return await asyncio.to_thread(
            cls.synthesize_sync,
            text,
            voice_id=voice_id,
            rate=rate,
            storage_dir=storage_dir,
        )
