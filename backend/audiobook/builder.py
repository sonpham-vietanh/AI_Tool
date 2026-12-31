"""Flagship Audiobook builder: narration rhythm, studio mastering, Read-Along sync, incremental resume & <2s M4B."""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from . import narration_director as _narration_director
from .config import AudiobookConfig
from .mastering import (
    ensure_chapter_chime_mp3,
    make_room_tone_mp3,
    master_chapter_audio,
    transcode_segment_with_microfade,
)
from .narration_director import (
    BASE_PAUSES_MS,
    PACING_SCALE,
    NarrationSegment,
    build_chapter_narration_segments,
    pack_narration_beats,
)
from .script_extractor import (
    ChapterScript,
    build_chapter_outline,
    extract_book_chapters,
    extract_book_cover,
)
from .sync_timings import build_chapter_sync_manifest, write_sync_manifest
from .tts_engines import AudioChunkCache, synthesize_text, synthesize_text_with_timings

logger = logging.getLogger(__name__)

_ORIG_SYNTHESIZE_TEXT = synthesize_text

CHUNK_LIMITS_BY_PROVIDER: Dict[str, int] = {
    "google_tts": 600,
    "edge": 900,
    "azure": 1600,
    "vieneu": 1800,
    "vbee": 1800,
    "fpt": 1400,
    "gemini": 1800,
    "openai": 1200,
    "elevenlabs": 1200,
}

SynthesizerFn = Callable[[str, AudiobookConfig], Awaitable[Tuple[bytes, str]]]
ProgressCb = Callable[[Dict[str, Any]], Any]


def ffmpeg_available() -> bool:
    return bool(shutil.which("ffmpeg"))


def _ffprobe_bin() -> Optional[str]:
    return shutil.which("ffprobe")


def _safe_filename(name: str, max_len: int = 60) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "chapter")
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._")
    return (cleaned or "chapter")[:max_len]


def _ffmpeg_concat_escape(path: Path) -> str:
    p = path.resolve().as_posix().replace("'", "'\\''")
    return f"file '{p}'"


def _ffmetadata_escape(value: str) -> str:
    return (
        (value or "")
        .replace("\\", "\\\\")
        .replace("=", "\\=")
        .replace(";", "\\;")
        .replace("#", "\\#")
        .replace("\n", " ")
        .replace("\r", " ")
    )


def _run_subprocess(cmd: List[str], timeout: int = 600) -> subprocess.CompletedProcess:
    kwargs: Dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "timeout": timeout,
        "check": False,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(cmd, **kwargs)


def _probe_duration_seconds(audio_path: Path) -> float:
    """Measure exact duration in seconds using ffprobe, with file-size fallback."""
    ffprobe = _ffprobe_bin()
    if ffprobe and audio_path.is_file():
        try:
            proc = _run_subprocess(
                [
                    ffprobe,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(audio_path),
                ],
                timeout=30,
            )
            if proc.returncode == 0:
                val = float(proc.stdout.decode("utf-8", errors="ignore").strip())
                if val > 0:
                    return round(val, 3)
        except Exception as exc:
            logger.debug("ffprobe failed for %s: %s", audio_path, exc)

    try:
        size = audio_path.stat().st_size
        return round(max(0.4, size / 8000.0), 3)
    except Exception:
        return 0.0


def _chapter_text_hash(ch: ChapterScript) -> str:
    raw = f"{ch.title}\n\n" + "\n\n".join(ch.paragraphs)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _load_manifest(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {"version": 1, "chapters": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("chapters"), dict):
            return data
    except Exception:
        pass
    return {"version": 1, "chapters": {}}


def _write_json_atomic(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _save_manifest(path: Path, data: Dict[str, Any]) -> None:
    _write_json_atomic(path, data)


def _voice_for_segment(config: AudiobookConfig, kind: str) -> str:
    if hasattr(config, "voice_for_role"):
        try:
            v = config.voice_for_role(kind)
            if v:
                return str(v)
        except Exception:
            pass
    return config.effective_voice()


def _config_for_segment(
    config: AudiobookConfig,
    seg_voice: str,
    seg_mood: Optional[str] = None,
) -> AudiobookConfig:
    updates: Dict[str, Any] = {}
    default_voice = config.effective_voice()
    if seg_voice and seg_voice != default_voice:
        updates["voice"] = seg_voice
    if seg_mood and seg_mood != config.narration_mood:
        updates["narration_mood"] = seg_mood
    if not updates:
        return config
    return config.model_copy(update=updates)


def _apply_pronunciation_dict_safe(
    text: str,
    pronunciation_dict: Optional[List[Dict[str, str]]],
) -> str:
    """Apply user pronunciation dictionary entries to text without mutating display text."""
    s = (text or "").strip()
    if not s or not pronunciation_dict:
        return s
    fn = getattr(_narration_director, "apply_pronunciation_dict", None)
    if callable(fn):
        try:
            out = fn(s, pronunciation_dict)
            if isinstance(out, str) and out.strip():
                return out.strip()
        except Exception as exc:
            logger.debug("apply_pronunciation_dict delegation failed: %s", exc)

    pairs: List[Tuple[str, str, bool]] = []
    for entry in pronunciation_dict:
        if not isinstance(entry, dict):
            continue
        term = (
            entry.get("term")
            or entry.get("word")
            or entry.get("find")
            or entry.get("from")
            or entry.get("source")
            or ""
        )
        spoken = (
            entry.get("spoken")
            or entry.get("pronunciation")
            or entry.get("replace")
            or entry.get("to")
            or entry.get("target")
            or ""
        )
        term_s = str(term).strip()
        spoken_s = str(spoken).strip()
        if term_s and spoken_s:
            case_sensitive = bool(entry.get("case_sensitive"))
            pairs.append((term_s, spoken_s, case_sensitive))

    # Longest terms first to avoid partial shadowing
    pairs.sort(key=lambda item: len(item[0]), reverse=True)
    result = s
    for term_s, spoken_s, case_sensitive in pairs:
        flags = 0 if case_sensitive else re.IGNORECASE
        pattern = re.compile(rf"(?<!\w){re.escape(term_s)}(?!\w)", flags=flags)
        result = pattern.sub(lambda _m, rep=spoken_s: rep, result)
    return result


def _make_narration_segment(
    *,
    kind: Any,
    text: str,
    paragraph_index: int,
    pause_before_ms: int = 0,
    pause_after_ms: int = 620,
    is_paragraph_end: bool = False,
    is_title: bool = False,
    spoken_text: str = "",
) -> NarrationSegment:
    kwargs: Dict[str, Any] = {
        "kind": kind,
        "text": text,
        "paragraph_index": paragraph_index,
        "pause_before_ms": pause_before_ms,
        "pause_after_ms": pause_after_ms,
        "is_paragraph_end": is_paragraph_end,
        "is_title": is_title,
    }
    params = inspect.signature(NarrationSegment.__init__).parameters
    if "spoken_text" in params:
        kwargs["spoken_text"] = spoken_text
    seg = NarrationSegment(**kwargs)
    if "spoken_text" not in params and spoken_text:
        try:
            setattr(seg, "spoken_text", spoken_text)
        except Exception:
            pass
    return seg


def _config_snapshot(config: AudiobookConfig) -> Dict[str, Any]:
    return {
        "provider": config.provider,
        "voice": config.effective_voice(),
        "model": config.effective_model(),
        "rate": config.rate,
        "pitch": config.pitch,
        "narration_mood": config.narration_mood,
        "pacing": config.pacing,
        "mastering": config.mastering,
        "chapter_chime": bool(config.chapter_chime),
        "voice_casting": dict(getattr(config, "voice_casting", None) or {}),
        "pronunciation_dict": list(getattr(config, "pronunciation_dict", None) or []),
    }


def _public_segment_meta(seg_rec: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "seg_idx": int(seg_rec["seg_idx"]),
        "kind": str(seg_rec.get("kind") or "NARRATION"),
        "p_idx": int(seg_rec.get("p_idx") or 0),
        "is_title": bool(seg_rec.get("is_title")),
        "display_text": str(seg_rec.get("display_text") or ""),
        "spoken_text": str(seg_rec.get("spoken_text") or ""),
        "voice": str(seg_rec.get("voice") or ""),
        "mood": str(seg_rec.get("mood") or ""),
        "start": round(float(seg_rec.get("start") or 0.0), 3),
        "duration_sec": round(float(seg_rec.get("duration_sec") or 0.0), 3),
        "pause_before_ms": int(seg_rec.get("pause_before_ms") or 0),
        "pause_after_ms": int(seg_rec.get("pause_after_ms") or 0),
    }


def _extract_cover_data(cover_path: Optional[str]) -> Optional[Tuple[bytes, str]]:
    if not cover_path or not os.path.isfile(cover_path):
        return None
    p = Path(cover_path)
    ext = p.suffix.lower().lstrip(".")
    if ext in ("jpg", "jpeg", "png", "webp"):
        try:
            raw = p.read_bytes()
            if len(raw) >= 128:
                return raw, ("jpg" if ext == "jpeg" else ext)
        except Exception:
            return None
    return extract_book_cover(cover_path)


def _get_room_tone_clip(work_dir: Path, duration_ms: int, ffmpeg_bin: str) -> Tuple[Optional[Path], float]:
    """Return a cached room-tone MP3 clip (quantized to nearest 50ms) and its actual duration."""
    q_ms = max(100, int(round(duration_ms / 50.0) * 50))
    clip_path = work_dir / f"_room_tone_{q_ms}ms.mp3"
    if not clip_path.is_file():
        if not make_room_tone_mp3(clip_path, q_ms, ffmpeg_bin, sample_rate=24000, bitrate="96k"):
            return None, 0.0
    return clip_path, _probe_duration_seconds(clip_path)


def _assemble_chapter_studio(
    beats: List[NarrationSegment],
    beat_audio_map: Dict[int, Tuple[Path, str, Optional[Dict[str, Any]]]],
    out_mp3: Path,
    ffmpeg_bin: Optional[str],
    work_dir: Path,
    *,
    out_m4a: Optional[Path] = None,
    mastering_mode: str = "studio",
    pacing: str = "standard",
    chapter_chime: bool = True,
    static_assets_dir: Optional[Path] = None,
) -> Tuple[List[Dict[str, Any]], bool]:
    """
    Assemble speech beats with ACX room-tone breathing pauses, 15ms micro-fades, optional
    harmonic chapter chime, studio voice mastering (-18 LUFS / -3 dBTP), and exact
    0-drift timeline entries for Read-Along sync.

    Returns (segments_timeline, m4a_ok).
    """
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    if not beats:
        raise RuntimeError("Không có đoạn âm thanh nào để ghép chương.")

    scale = PACING_SCALE.get((pacing or "standard").lower(), 1.0)
    head_ms = int(round(BASE_PAUSES_MS["CHAPTER_HEAD"] * scale))
    tail_ms = int(round(BASE_PAUSES_MS["CHAPTER_TAIL"] * scale))

    timeline: List[Dict[str, Any]] = []

    if ffmpeg_bin:
        normalized_parts: List[Path] = []
        cursor_sec = 0.0

        # 1. Chapter head room tone + optional warm harmonic chapter chime
        head_clip, head_dur = _get_room_tone_clip(work_dir, head_ms, ffmpeg_bin)
        if head_clip:
            normalized_parts.append(head_clip)
            cursor_sec += head_dur

        if chapter_chime:
            chime_dir = static_assets_dir or work_dir
            chime_path = ensure_chapter_chime_mp3(chime_dir, ffmpeg_bin, sample_rate=24000, bitrate="96k")
            if chime_path:
                normalized_parts.append(chime_path)
                cursor_sec += _probe_duration_seconds(chime_path)
                settle_clip, settle_dur = _get_room_tone_clip(work_dir, 350, ffmpeg_bin)
                if settle_clip:
                    normalized_parts.append(settle_clip)
                    cursor_sec += settle_dur

        # 2. Speech beats + ACX room-tone breathing pauses
        for b_idx, beat in enumerate(beats):
            if beat.pause_before_ms > 0:
                pre_clip, pre_dur = _get_room_tone_clip(work_dir, beat.pause_before_ms, ffmpeg_bin)
                if pre_clip:
                    normalized_parts.append(pre_clip)
                    cursor_sec += pre_dur

            if beat.kind != "SCENE_BREAK" and b_idx in beat_audio_map:
                src_path, ext, timings_meta = beat_audio_map[b_idx]
                raw_dur = _probe_duration_seconds(src_path)
                std_path = work_dir / f"{out_mp3.stem}_p{b_idx:04d}.mp3"
                ok_t = transcode_segment_with_microfade(
                    src_path, std_path, ffmpeg_bin, sample_rate=24000, bitrate="96k", duration_sec=raw_dur
                )
                if not ok_t:
                    if ext == "mp3":
                        shutil.copy2(src_path, std_path)
                    else:
                        raise RuntimeError(f"FFmpeg không thể chuyển đổi đoạn audio {src_path.name}")
                seg_dur = _probe_duration_seconds(std_path)
                normalized_parts.append(std_path)
                beat_spoken = (getattr(beat, "spoken_text", "") or "").strip()
                native_cues = (timings_meta or {}).get("cues") if isinstance(timings_meta, dict) else None
                # When spoken text diverges from display text (pronunciation dict), calibrate on display text
                if beat_spoken and beat_spoken != beat.text:
                    native_cues = None
                timeline.append(
                    {
                        "seg_idx": b_idx,
                        "text": beat.text,
                        "p_idx": beat.paragraph_index,
                        "is_title": beat.is_title,
                        "start": round(cursor_sec, 3),
                        "duration": round(seg_dur, 3),
                        "native_cues": native_cues,
                    }
                )
                cursor_sec += seg_dur

            # Pause after this beat (skip on final beat since chapter tail follows)
            if beat.pause_after_ms > 0 and b_idx + 1 < len(beats):
                post_clip, post_dur = _get_room_tone_clip(work_dir, beat.pause_after_ms, ffmpeg_bin)
                if post_clip:
                    normalized_parts.append(post_clip)
                    cursor_sec += post_dur

        # 3. Chapter tail room tone (ACX 2.6s)
        tail_clip, _ = _get_room_tone_clip(work_dir, tail_ms, ffmpeg_bin)
        if tail_clip:
            normalized_parts.append(tail_clip)

        concat_txt = work_dir / f"{out_mp3.stem}_concat.txt"
        concat_txt.write_text(
            "\n".join(_ffmpeg_concat_escape(p) for p in normalized_parts),
            encoding="utf-8",
        )
        raw_stitched = work_dir / f"{out_mp3.stem}_raw_stitched.mp3"
        proc = _run_subprocess(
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
                str(concat_txt),
                "-c",
                "copy",
                str(raw_stitched),
            ],
            timeout=300,
        )
        if proc.returncode != 0 or not raw_stitched.is_file() or raw_stitched.stat().st_size < 128:
            proc2 = _run_subprocess(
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
                    str(concat_txt),
                    "-c:a",
                    "libmp3lame",
                    "-b:a",
                    "96k",
                    "-ar",
                    "24000",
                    "-ac",
                    "1",
                    str(raw_stitched),
                ],
                timeout=300,
            )
            if proc2.returncode != 0 or not raw_stitched.is_file():
                raise RuntimeError(
                    f"FFmpeg lỗi ghép chương {out_mp3.name}: {proc2.stderr.decode('utf-8', errors='ignore')[:250]}"
                )

        # 4. Studio Voice Mastering (-18 LUFS / -3 dBTP + EQ + deesser) & fast .m4a output
        if mastering_mode == "off" and out_m4a is None:
            shutil.copy2(raw_stitched, out_mp3)
            return timeline, False

        mp3_ok, m4a_ok = master_chapter_audio(
            raw_stitched,
            out_mp3,
            ffmpeg_bin,
            out_m4a=out_m4a,
            mode=mastering_mode,
            sample_rate=24000,
            mp3_bitrate="96k",
            aac_bitrate="64k",
        )
        if not mp3_ok:
            shutil.copy2(raw_stitched, out_mp3)
        return timeline, m4a_ok

    # No ffmpeg fallback: direct MP3 concatenation + size-estimated timeline
    non_mp3 = [ext for _, ext, _ in beat_audio_map.values() if ext != "mp3"]
    if non_mp3:
        raise RuntimeError(
            "Nguồn giọng đọc này trả về WAV và máy chủ chưa cài FFmpeg để chuyển sang MP3. "
            "Hãy cài FFmpeg hoặc chuyển sang nguồn xuất MP3."
        )
    cursor_sec = 0.0
    with open(out_mp3, "wb") as f_out:
        for b_idx, beat in enumerate(beats):
            if b_idx not in beat_audio_map:
                continue
            src_path, _, timings_meta = beat_audio_map[b_idx]
            raw_b = src_path.read_bytes()
            f_out.write(raw_b)
            est_dur = round(max(0.4, len(raw_b) / 8000.0), 3)
            beat_spoken = (getattr(beat, "spoken_text", "") or "").strip()
            native_cues = (timings_meta or {}).get("cues") if isinstance(timings_meta, dict) else None
            if beat_spoken and beat_spoken != beat.text:
                native_cues = None
            timeline.append(
                {
                    "seg_idx": b_idx,
                    "text": beat.text,
                    "p_idx": beat.paragraph_index,
                    "is_title": beat.is_title,
                    "start": round(cursor_sec, 3),
                    "duration": est_dur,
                    "native_cues": native_cues,
                }
            )
            cursor_sec += est_dur
    return timeline, False


def _merge_book_mp3(
    chapter_paths: List[Path],
    out_mp3: Path,
    book_title: str,
    ffmpeg_bin: Optional[str],
    work_dir: Path,
) -> None:
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    if ffmpeg_bin:
        concat_txt = work_dir / "_full_mp3_concat.txt"
        lines = [_ffmpeg_concat_escape(cp) for cp in chapter_paths]
        concat_txt.write_text("\n".join(lines), encoding="utf-8")
        proc = _run_subprocess(
            [
                ffmpeg_bin,
                "-nostdin",
                "-loglevel",
                "warning",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_txt),
                "-c",
                "copy",
                "-metadata",
                f"title={book_title}",
                "-metadata",
                f"album={book_title}",
                "-metadata",
                "artist=AI Book Translator Hub",
                "-metadata",
                "genre=Audiobook",
                str(out_mp3),
            ],
            timeout=600,
        )
        if proc.returncode == 0 and out_mp3.is_file() and out_mp3.stat().st_size > 0:
            return
        logger.warning(
            "FFmpeg MP3 merge fallback to byte concat: %s",
            proc.stderr.decode("utf-8", errors="ignore")[:200],
        )

    with open(out_mp3, "wb") as f_out:
        for cp in chapter_paths:
            f_out.write(cp.read_bytes())


def _build_m4b_with_chapters(
    chapter_paths: List[Path],
    chapters_meta: List[Dict[str, Any]],
    out_m4b: Path,
    book_title: str,
    ffmpeg_bin: str,
    work_dir: Path,
    cover_data: Optional[Tuple[bytes, str]] = None,
    *,
    chapter_m4a_paths: Optional[List[Optional[Path]]] = None,
) -> bool:
    """
    Create an Apple Books / Audible-compatible M4B audiobook (`stik=2`) with chapter markers & cover.
    When pre-encoded `.m4a` chapters are available, uses `-c:a copy` (< 2s even for a 5-hour book!).
    """
    all_m4a_ready = bool(
        chapter_m4a_paths
        and len(chapter_m4a_paths) == len(chapter_paths)
        and all(p is not None and p.is_file() and p.stat().st_size > 128 for p in chapter_m4a_paths)
    )
    use_paths: List[Path] = (
        [p for p in (chapter_m4a_paths or []) if p is not None]
        if all_m4a_ready
        else chapter_paths
    )

    concat_txt = work_dir / "_m4b_concat.txt"
    concat_txt.write_text(
        "\n".join(_ffmpeg_concat_escape(cp) for cp in use_paths),
        encoding="utf-8",
    )

    meta_lines = [
        ";FFMETADATA1",
        f"title={_ffmetadata_escape(book_title)}",
        f"album={_ffmetadata_escape(book_title)}",
        "artist=AI Book Translator Hub",
        "genre=Audiobook",
        "",
    ]
    cursor_ms = 0
    for ch in chapters_meta:
        dur_ms = max(500, int(round(float(ch.get("duration_sec") or 0.5) * 1000)))
        start_ms = cursor_ms
        end_ms = cursor_ms + dur_ms
        ch_idx_val = ch.get("index", 1)
        ch_title_val = str(ch.get("title") or f"Chương {ch_idx_val}")
        meta_lines.extend(
            [
                "[CHAPTER]",
                "TIMEBASE=1/1000",
                f"START={start_ms}",
                f"END={end_ms}",
                f"title={_ffmetadata_escape(ch_title_val)}",
                "",
            ]
        )
        cursor_ms = end_ms

    meta_file = work_dir / "_chapters_ffmetadata.txt"
    meta_file.write_text("\n".join(meta_lines), encoding="utf-8")

    cmd: List[str] = [
        ffmpeg_bin,
        "-nostdin",
        "-loglevel",
        "warning",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_txt),
        "-i",
        str(meta_file),
    ]

    cover_path: Optional[Path] = None
    if cover_data:
        raw_cover, cover_ext = cover_data
        cover_path = work_dir / f"_cover.{cover_ext}"
        try:
            cover_path.write_bytes(raw_cover)
        except Exception:
            cover_path = None

    audio_args = (
        ["-c:a", "copy"]
        if all_m4a_ready
        else [
            "-threads",
            "0",
            "-c:a",
            "aac",
            "-aac_coder",
            "fast",
            "-b:a",
            "64k",
            "-ar",
            "24000",
            "-ac",
            "1",
        ]
    )

    if cover_path and cover_path.is_file():
        cmd.extend(
            [
                "-i",
                str(cover_path),
                "-map",
                "0:a",
                "-map",
                "2:v",
                "-map_metadata",
                "1",
                "-map_chapters",
                "1",
                *audio_args,
                "-c:v",
                "copy",
                "-disposition:v:0",
                "attached_pic",
                "-metadata",
                "stik=2",
                "-movflags",
                "+faststart",
                "-f",
                "ipod",
                str(out_m4b),
            ]
        )
    else:
        cmd.extend(
            [
                "-map",
                "0:a",
                "-map_metadata",
                "1",
                "-map_chapters",
                "1",
                *audio_args,
                "-metadata",
                "stik=2",
                "-movflags",
                "+faststart",
                "-f",
                "ipod",
                str(out_m4b),
            ]
        )

    total_dur_sec = sum(float(ch.get("duration_sec") or 0) for ch in chapters_meta)
    m4b_timeout = (
        180
        if all_m4a_ready
        else max(300, min(1800, int(total_dur_sec * 0.25) + 180))
    )

    try:
        proc = _run_subprocess(cmd, timeout=m4b_timeout)
    except subprocess.TimeoutExpired:
        logger.warning(
            "M4B creation timed out after %ss (audio duration %.1fs); skipping M4B (MP3 & ZIP preserved).",
            m4b_timeout,
            total_dur_sec,
        )
        try:
            out_m4b.unlink(missing_ok=True)
        except Exception:
            pass
        return False
    except Exception as exc:
        logger.warning("M4B creation error: %s", exc)
        try:
            out_m4b.unlink(missing_ok=True)
        except Exception:
            pass
        return False

    if proc.returncode == 0 and out_m4b.is_file() and out_m4b.stat().st_size > 0:
        return True

    if cover_path is not None:
        logger.warning(
            "M4B mux with cover failed, retrying audio+chapters only: %s",
            proc.stderr.decode("utf-8", errors="ignore")[:200],
        )
        try:
            out_m4b.unlink(missing_ok=True)
        except Exception:
            pass
        return _build_m4b_with_chapters(
            chapter_paths,
            chapters_meta,
            out_m4b,
            book_title,
            ffmpeg_bin,
            work_dir,
            cover_data=None,
            chapter_m4a_paths=chapter_m4a_paths,
        )
    if all_m4a_ready:
        logger.warning("M4B stream-copy failed, retrying re-encode from MP3.")
        try:
            out_m4b.unlink(missing_ok=True)
        except Exception:
            pass
        return _build_m4b_with_chapters(
            chapter_paths,
            chapters_meta,
            out_m4b,
            book_title,
            ffmpeg_bin,
            work_dir,
            cover_data=None,
            chapter_m4a_paths=None,
        )
    logger.warning("M4B creation failed: %s", proc.stderr.decode("utf-8", errors="ignore")[:250])
    try:
        out_m4b.unlink(missing_ok=True)
    except Exception:
        pass
    return False


def _build_chapters_zip(
    chapter_paths: List[Path],
    chapters_meta: List[Dict[str, Any]],
    out_zip: Path,
) -> None:
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    m3u_lines = ["#EXTM3U"]
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        for cp, meta in zip(chapter_paths, chapters_meta):
            zf.write(cp, arcname=cp.name)
            dur = int(round(float(meta.get("duration_sec") or 0)))
            m3u_lines.append(f"#EXTINF:{dur},{meta.get('title') or cp.stem}")
            m3u_lines.append(cp.name)
        zf.writestr("playlist.m3u", "\n".join(m3u_lines).encode("utf-8"))


async def _emit_progress(progress_cb: Optional[ProgressCb], payload: Dict[str, Any]) -> None:
    if not progress_cb:
        return
    try:
        res = progress_cb(payload)
        if asyncio.iscoroutine(res):
            await res
    except Exception as exc:
        logger.debug("Audiobook progress_cb error: %s", exc)


async def build_audiobook(
    *,
    input_path: str,
    outputs_dir: str,
    job_id: str,
    book_title: str,
    slug: str,
    lang_tag: str,
    config: AudiobookConfig,
    fallback_input_paths: Optional[List[str]] = None,
    cover_source_path: Optional[str] = None,
    cache: Optional[AudioChunkCache] = None,
    fallback_openai_key: str = "",
    fallback_openai_base_url: str = "",
    fallback_gemini_key: str = "",
    fallback_gemini_base_url: str = "",
    synthesizer: Optional[SynthesizerFn] = None,
    progress_cb: Optional[ProgressCb] = None,
    cancel_event: Optional[asyncio.Event] = None,
) -> Dict[str, Any]:
    """
    Flagship Audiobook production pipeline:
      1. Extract structured chapters + Ear-first Vietnamese narration script & rhythm beats.
      2. Resume already-ready chapters via `manifest.json` (fingerprint + text_hash).
      3. Support selective `chapter_indices` (e.g. `[1]` for 15s Chapter 1 audition).
      4. Synthesize speech beats concurrently with mood/role prosody + timing capture.
      5. Assemble per-chapter MP3 + M4A with room-tone pauses, 15ms micro-fades,
         studio voice mastering (-18 LUFS / -3 dBTP), chapter chime & `.sync.json`.
      6. Package full MP3, chapters ZIP & <2s zero-re-encode M4B when all chapters are ready.
    """
    t0 = time.perf_counter()
    outputs_root = Path(outputs_dir)
    job_audio_dir = outputs_root / "audiobooks" / job_id
    chapters_dir = job_audio_dir / "chapters"
    chapters_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = job_audio_dir / "manifest.json"
    static_assets_dir = (cache.cache_dir if cache else (outputs_root / "audiobooks" / "_assets"))

    ffmpeg_bin = shutil.which("ffmpeg")
    has_ffmpeg = bool(ffmpeg_bin)
    cfg_fp = config.audio_fingerprint()

    await _emit_progress(
        progress_cb,
        {
            "status": "extracting",
            "progress": 2.0,
            "message": "Đang tách chương, chuẩn hóa kịch bản nói & phân nhịp lấy hơi...",
            "ffmpeg_available": has_ffmpeg,
        },
    )

    chapters: List[ChapterScript] = await asyncio.to_thread(
        extract_book_chapters,
        input_path,
        clean_script=config.clean_script,
        strip_citations=config.strip_citations,
    )
    if not chapters and fallback_input_paths:
        for alt_path in fallback_input_paths:
            if not alt_path or alt_path == input_path or not os.path.isfile(alt_path):
                continue
            try:
                alt_chapters = await asyncio.to_thread(
                    extract_book_chapters,
                    alt_path,
                    clean_script=config.clean_script,
                    strip_citations=config.strip_citations,
                )
                if alt_chapters:
                    chapters = alt_chapters
                    break
            except Exception as exc:
                logger.debug("Fallback audiobook extraction skipped for %s: %s", alt_path, exc)
    if not chapters:
        is_pdf = os.path.splitext(input_path)[1].lower() == ".pdf"
        if is_pdf:
            raise RuntimeError(
                "Không trích xuất được nội dung văn bản nào từ file PDF để tạo sách nói "
                "(file PDF này có thể là bản ảnh scan chưa OCR nên không có lớp chữ)."
            )
        raise RuntimeError(
            "Không trích xuất được nội dung văn bản nào từ file đã dịch để tạo sách nói."
        )

    chunk_limit = CHUNK_LIMITS_BY_PROVIDER.get(config.provider, 1200)
    outline = build_chapter_outline(chapters, rate=config.rate)
    outline_by_idx = {o["index"]: o for o in outline}

    pron_dict = getattr(config, "pronunciation_dict", None)
    bcn_params = inspect.signature(build_chapter_narration_segments).parameters
    bcn_supports_pron = "pronunciation_dict" in bcn_params

    chapter_plans: List[Tuple[ChapterScript, List[NarrationSegment], str]] = []
    for ch in chapters:
        bcn_kwargs: Dict[str, Any] = {
            "lang_code": config.target_lang_code or lang_tag or "vi",
            "pacing": config.pacing,
            "announce_chapters": config.announce_chapters,
            "strip_english_gloss": config.strip_english_gloss,
        }
        if bcn_supports_pron:
            bcn_kwargs["pronunciation_dict"] = pron_dict
        raw_beats = build_chapter_narration_segments(ch.title, ch.paragraphs, **bcn_kwargs)
        packed_beats = pack_narration_beats(raw_beats, max_chars=chunk_limit)
        if not any(b.kind != "SCENE_BREAK" and b.text for b in packed_beats):
            continue
        chapter_plans.append((ch, packed_beats, _chapter_text_hash(ch)))

    if not chapter_plans:
        raise RuntimeError("Kịch bản sách nói trống sau khi làm sạch.")

    total_chapters = len(chapter_plans)
    if getattr(config, "intro_outro", False):
        clean_title = (book_title or "Sách nói").strip().rstrip(".!?…") or "Sách nói"
        for ch_pos, (ch, packed_beats, _t_hash) in enumerate(chapter_plans, start=1):
            if ch.index == 1 or ch_pos == 1:
                if ch_pos == 1:
                    intro_text = f"Chào mừng bạn đến với sách nói {clean_title}."
                    packed_beats.insert(
                        0,
                        NarrationSegment(
                            kind="CHAPTER_TITLE",
                            text=intro_text,
                            paragraph_index=0,
                            pause_before_ms=400,
                            pause_after_ms=1100,
                            is_title=True,
                            spoken_text=_apply_pronunciation_dict_safe(intro_text, pron_dict) if pron_dict else "",
                        ),
                    )
            if ch.index == total_chapters or ch_pos == total_chapters:
                if ch_pos == total_chapters:
                    outro_text = f"Bạn vừa nghe xong trọn bộ sách nói {clean_title}. Cảm ơn bạn đã lắng nghe."
                    packed_beats.append(
                        NarrationSegment(
                            kind="KEY_TAKEAWAY",
                            text=outro_text,
                            paragraph_index=len(ch.paragraphs) + 1,
                            pause_before_ms=1200,
                            pause_after_ms=1500,
                            spoken_text=_apply_pronunciation_dict_safe(outro_text, pron_dict) if pron_dict else "",
                        ),
                    )
    requested_set = (
        {int(i) for i in config.chapter_indices if 1 <= int(i) <= total_chapters}
        if config.chapter_indices
        else set(range(1, total_chapters + 1))
    )
    if not requested_set:
        requested_set = {1}

    manifest = _load_manifest(manifest_path) if config.resume else {"version": 1, "chapters": {}}
    if not config.resume:
        for old_f in chapters_dir.glob("*"):
            try:
                if old_f.is_file():
                    old_f.unlink()
            except Exception:
                pass
        old_segs_dir = job_audio_dir / "segments"
        if old_segs_dir.is_dir():
            shutil.rmtree(old_segs_dir, ignore_errors=True)
    manifest["job_id"] = job_id
    manifest["config_fingerprint"] = cfg_fp
    manifest["total_chapters"] = total_chapters
    manifest["slug"] = slug
    manifest["lang_tag"] = lang_tag
    manifest["base_name"] = f"{slug}_{lang_tag}"
    manifest["book_title"] = book_title

    # Determine which chapters are already ready & reusable from manifest
    chapters_state: List[Dict[str, Any]] = []
    chapters_to_build: List[int] = []
    total_chunks_to_run = 0
    for ch_idx, (ch, beats, t_hash) in enumerate(chapter_plans, start=1):
        m_entry = (manifest.get("chapters") or {}).get(str(ch_idx))
        reusable = False
        if (
            config.resume
            and isinstance(m_entry, dict)
            and m_entry.get("status") == "ready"
            and m_entry.get("config_fingerprint") == cfg_fp
            and m_entry.get("text_hash") == t_hash
            and m_entry.get("filename")
            and (chapters_dir / m_entry["filename"]).is_file()
        ):
            sync_ok = (not config.generate_sync) or (
                bool(m_entry.get("sync_filename"))
                and (chapters_dir / m_entry["sync_filename"]).is_file()
            )
            reusable = sync_ok

        if reusable and m_entry:
            chapters_state.append(
                {
                    "index": ch_idx,
                    "title": ch.title,
                    "status": "ready",
                    "filename": m_entry["filename"],
                    "m4a_filename": m_entry.get("m4a_filename"),
                    "sync_filename": m_entry.get("sync_filename"),
                    "segments_filename": m_entry.get("segments_filename"),
                    "has_sync": bool(m_entry.get("sync_filename")),
                    "duration_sec": float(m_entry.get("duration_sec") or 0.0),
                    "start_sec": 0.0,
                    "url": f"/api/audio/{job_id}/chapter/{ch_idx}",
                    "sync_url": f"/api/audio/{job_id}/chapter/{ch_idx}/sync" if m_entry.get("sync_filename") else None,
                    "char_count": ch.char_count,
                    "est_duration_sec": outline_by_idx.get(ch.index, {}).get("est_duration_sec", 0.0),
                    "built_at": m_entry.get("built_at"),
                }
            )
        else:
            will_build = ch_idx in requested_set
            if will_build:
                chapters_to_build.append(ch_idx)
                total_chunks_to_run += sum(1 for b in beats if b.kind != "SCENE_BREAK" and b.text)
            chapters_state.append(
                {
                    "index": ch_idx,
                    "title": ch.title,
                    "status": "queued" if will_build else "pending",
                    "filename": None,
                    "m4a_filename": None,
                    "sync_filename": None,
                    "segments_filename": None,
                    "has_sync": False,
                    "duration_sec": 0.0,
                    "start_sec": 0.0,
                    "url": None,
                    "sync_url": None,
                    "char_count": ch.char_count,
                    "est_duration_sec": outline_by_idx.get(ch.index, {}).get("est_duration_sec", 0.0),
                    "built_at": None,
                }
            )

    def _recompute_starts() -> Tuple[int, float]:
        cur = 0.0
        ready_cnt = 0
        for item in chapters_state:
            item["start_sec"] = round(cur, 2)
            if item.get("status") == "ready":
                ready_cnt += 1
                cur += float(item.get("duration_sec") or 0.0)
        return ready_cnt, round(cur, 2)

    chapters_done, total_dur_so_far = _recompute_starts()
    total_chunks_display = max(1, total_chunks_to_run) if chapters_to_build else 0

    await _emit_progress(
        progress_cb,
        {
            "status": "synthesizing",
            "progress": 5.0 if chapters_to_build else 88.0,
            "done_chunks": 0,
            "total_chunks": total_chunks_display,
            "chapters_done": chapters_done,
            "total_chapters": total_chapters,
            "current_chapter": chapter_plans[chapters_to_build[0] - 1][0].title if chapters_to_build else "",
            "chapters": [dict(c) for c in chapters_state],
            "total_duration_sec": total_dur_so_far,
            "message": (
                f"Đã chuẩn bị {len(chapters_to_build)} chương cần thu ({total_chunks_to_run} nhịp đọc · tái dùng {chapters_done} chương có sẵn)..."
                if chapters_to_build
                else f"Đã sẵn sàng toàn bộ {chapters_done}/{total_chapters} chương từ bộ nhớ đệm — đang đóng gói..."
            ),
            "ffmpeg_available": has_ffmpeg,
        },
    )

    # Choose synthesis function while preserving 100% monkeypatch compatibility for tests
    async def _run_synth(
        beat: NarrationSegment,
        spoken: str,
        seg_cfg: AudiobookConfig,
    ) -> Tuple[bytes, str, Optional[Dict[str, Any]]]:
        if synthesizer is not None:
            b, e = await synthesizer(spoken, seg_cfg)
            return b, e, None
        if synthesize_text is not _ORIG_SYNTHESIZE_TEXT:
            b, e = await synthesize_text(
                spoken,
                seg_cfg,
                cache=cache,
                fallback_openai_key=fallback_openai_key,
                fallback_openai_base_url=fallback_openai_base_url,
                fallback_gemini_key=fallback_gemini_key,
                fallback_gemini_base_url=fallback_gemini_base_url,
            )
            return b, e, None
        return await synthesize_text_with_timings(
            spoken,
            seg_cfg,
            role=beat.kind,
            cache=cache,
            fallback_openai_key=fallback_openai_key,
            fallback_openai_base_url=fallback_openai_base_url,
            fallback_gemini_key=fallback_gemini_key,
            fallback_gemini_base_url=fallback_gemini_base_url,
        )

    done_chunks = 0
    sem = asyncio.Semaphore(max(1, min(8, config.concurrency)))
    cfg_snap = _config_snapshot(config)

    with tempfile.TemporaryDirectory(prefix=f"bth_audio_{job_id}_") as tmp_dir_str:
        work_dir = Path(tmp_dir_str)

        for ch_idx in chapters_to_build:
            if cancel_event and cancel_event.is_set():
                return {"status": "cancelled"}

            ch, beats, t_hash = chapter_plans[ch_idx - 1]
            chapters_state[ch_idx - 1]["status"] = "synthesizing"
            beat_audio_map: Dict[int, Tuple[Path, str, Optional[Dict[str, Any]]]] = {}
            beat_synth_info: Dict[int, Dict[str, Any]] = {}
            spoken_indices = [i for i, b in enumerate(beats) if b.kind != "SCENE_BREAK" and b.text]

            ch_segments_dir = job_audio_dir / "segments" / f"ch_{ch_idx:03d}"
            if ch_segments_dir.is_dir():
                shutil.rmtree(ch_segments_dir, ignore_errors=True)
            ch_segments_dir.mkdir(parents=True, exist_ok=True)

            async def _synth_one(b_i: int, beat: NarrationSegment) -> None:
                nonlocal done_chunks
                if cancel_event and cancel_event.is_set():
                    return
                async with sem:
                    if cancel_event and cancel_event.is_set():
                        return
                    seg_voice = _voice_for_segment(config, beat.kind)
                    seg_cfg = _config_for_segment(config, seg_voice)
                    beat_spoken = (getattr(beat, "spoken_text", "") or "").strip()
                    if beat_spoken:
                        spoken = beat_spoken
                    elif (not bcn_supports_pron) and pron_dict:
                        spoken = _apply_pronunciation_dict_safe(beat.text, pron_dict)
                        try:
                            setattr(beat, "spoken_text", spoken)
                        except Exception:
                            pass
                    else:
                        spoken = beat.text

                    audio_bytes, audio_ext, timings_meta = await _run_synth(beat, spoken, seg_cfg)
                    c_path = ch_segments_dir / f"seg_{b_i:04d}.{audio_ext}"
                    await asyncio.to_thread(_atomic_write_bytes, c_path, audio_bytes)
                    beat_audio_map[b_i] = (c_path, audio_ext, timings_meta)
                    beat_synth_info[b_i] = {
                        "voice": seg_voice,
                        "mood": seg_cfg.narration_mood,
                        "spoken_text": spoken,
                        "clip_rel": f"segments/ch_{ch_idx:03d}/seg_{b_i:04d}.{audio_ext}",
                        "native_cues": (timings_meta or {}).get("cues") if isinstance(timings_meta, dict) else None,
                    }
                    done_chunks += 1
                    elapsed = max(0.1, time.perf_counter() - t0)
                    rate_cps = done_chunks / elapsed
                    remaining = max(0, total_chunks_to_run - done_chunks)
                    eta_s = round(remaining / rate_cps, 1) if rate_cps > 0 else None
                    pct = 5.0 + (done_chunks / max(1, total_chunks_to_run)) * 82.0
                    await _emit_progress(
                        progress_cb,
                        {
                            "status": "synthesizing",
                            "progress": round(pct, 1),
                            "done_chunks": done_chunks,
                            "total_chunks": total_chunks_to_run,
                            "chapters_done": chapters_done,
                            "total_chapters": total_chapters,
                            "current_chapter": ch.title,
                            "eta_seconds": eta_s,
                            "chapters": [dict(c) for c in chapters_state],
                            "message": (
                                f"Đang thu âm chương {ch_idx}/{total_chapters}: "
                                f"'{ch.title}' ({done_chunks}/{total_chunks_to_run} nhịp đọc)..."
                            ),
                            "ffmpeg_available": has_ffmpeg,
                        },
                    )

            await asyncio.gather(*[_synth_one(i, beats[i]) for i in spoken_indices])

            if cancel_event and cancel_event.is_set():
                return {"status": "cancelled"}

            if len(beat_audio_map) != len(spoken_indices):
                raise RuntimeError(f"Thiếu đoạn âm thanh ở chương {ch_idx}: {ch.title}")

            ch_slug = _safe_filename(ch.title, max_len=48)
            ch_stem = f"{ch_idx:02d}_{ch_slug}"
            ch_filename = f"{ch_stem}.mp3"
            ch_m4a_filename = f"{ch_stem}.m4a"
            ch_sync_filename = f"{ch_stem}.sync.json"
            ch_segments_filename = f"{ch_stem}.segments.json"
            ch_mp3_path = chapters_dir / ch_filename
            ch_m4a_path = (chapters_dir / ch_m4a_filename) if (config.export_m4b and ffmpeg_bin) else None
            ch_sync_path = chapters_dir / ch_sync_filename
            ch_segments_path = chapters_dir / ch_segments_filename

            timeline, m4a_ok = await asyncio.to_thread(
                _assemble_chapter_studio,
                beats,
                beat_audio_map,
                ch_mp3_path,
                ffmpeg_bin,
                work_dir,
                out_m4a=ch_m4a_path,
                mastering_mode=config.mastering,
                pacing=config.pacing,
                chapter_chime=config.chapter_chime,
                static_assets_dir=static_assets_dir,
            )
            dur_sec = await asyncio.to_thread(_probe_duration_seconds, ch_mp3_path)

            timeline_by_seg: Dict[int, Dict[str, Any]] = {
                int(t["seg_idx"]): t for t in timeline if "seg_idx" in t
            }
            segments_records: List[Dict[str, Any]] = []
            segments_meta: List[Dict[str, Any]] = []
            for b_i, beat in enumerate(beats):
                s_info = beat_synth_info.get(b_i) or {}
                t_info = timeline_by_seg.get(b_i) or {}
                seg_rec = {
                    "seg_idx": b_i,
                    "kind": beat.kind,
                    "p_idx": beat.paragraph_index,
                    "is_title": bool(beat.is_title),
                    "is_paragraph_end": bool(beat.is_paragraph_end),
                    "display_text": beat.text,
                    "spoken_text": s_info.get("spoken_text") or (getattr(beat, "spoken_text", "") or beat.text),
                    "voice": s_info.get("voice") or _voice_for_segment(config, beat.kind),
                    "mood": s_info.get("mood") or config.narration_mood,
                    "pause_before_ms": int(beat.pause_before_ms),
                    "pause_after_ms": int(beat.pause_after_ms),
                    "clip_path": s_info.get("clip_rel"),
                    "start": round(float(t_info.get("start") or 0.0), 3),
                    "duration_sec": round(float(t_info.get("duration") or 0.0), 3),
                    "native_cues": s_info.get("native_cues"),
                }
                segments_records.append(seg_rec)
                segments_meta.append(_public_segment_meta(seg_rec))

            sync_saved = False
            if config.generate_sync and timeline:
                has_native = any(bool(t.get("native_cues")) for t in timeline)
                precision = "sentence_native" if has_native else "calibrated_sentence"
                sync_manifest = build_chapter_sync_manifest(
                    chapter_index=ch_idx,
                    title=ch.title,
                    provider=config.provider,
                    voice=config.effective_voice(),
                    segments_timeline=timeline,
                    total_duration_sec=dur_sec,
                    timing_precision=precision,
                    segments_meta=segments_meta,
                )
                await asyncio.to_thread(write_sync_manifest, ch_sync_path, sync_manifest)
                sync_saved = True

            ch_segments_doc = {
                "version": 1,
                "chapter_index": ch_idx,
                "title": ch.title,
                "ch_stem": ch_stem,
                "mp3_filename": ch_filename,
                "m4a_filename": ch_m4a_filename if m4a_ok else None,
                "sync_filename": ch_sync_filename if sync_saved else None,
                "config_snapshot": cfg_snap,
                "segments": segments_records,
            }
            await asyncio.to_thread(_write_json_atomic, ch_segments_path, ch_segments_doc)

            built_ts = round(time.time(), 2)
            chapters_state[ch_idx - 1].update(
                {
                    "status": "ready",
                    "filename": ch_filename,
                    "m4a_filename": ch_m4a_filename if m4a_ok else None,
                    "sync_filename": ch_sync_filename if sync_saved else None,
                    "segments_filename": ch_segments_filename,
                    "has_sync": sync_saved,
                    "duration_sec": round(dur_sec, 2),
                    "url": f"/api/audio/{job_id}/chapter/{ch_idx}",
                    "sync_url": f"/api/audio/{job_id}/chapter/{ch_idx}/sync" if sync_saved else None,
                    "built_at": built_ts,
                }
            )
            manifest.setdefault("chapters", {})[str(ch_idx)] = {
                "index": ch_idx,
                "title": ch.title,
                "ch_stem": ch_stem,
                "text_hash": t_hash,
                "config_fingerprint": cfg_fp,
                "status": "ready",
                "filename": ch_filename,
                "m4a_filename": ch_m4a_filename if m4a_ok else None,
                "sync_filename": ch_sync_filename if sync_saved else None,
                "segments_filename": ch_segments_filename,
                "duration_sec": round(dur_sec, 2),
                "char_count": ch.char_count,
                "est_duration_sec": outline_by_idx.get(ch.index, {}).get("est_duration_sec", 0.0),
                "built_at": built_ts,
            }
            await asyncio.to_thread(_save_manifest, manifest_path, manifest)

            chapters_done, total_dur_so_far = _recompute_starts()
            await _emit_progress(
                progress_cb,
                {
                    "status": "synthesizing",
                    "progress": round(5.0 + (done_chunks / max(1, total_chunks_to_run)) * 82.0, 1),
                    "done_chunks": done_chunks,
                    "total_chunks": total_chunks_to_run,
                    "chapters_done": chapters_done,
                    "total_chapters": total_chapters,
                    "current_chapter": ch.title,
                    "chapters": [dict(c) for c in chapters_state],
                    "total_duration_sec": total_dur_so_far,
                    "ffmpeg_available": has_ffmpeg,
                },
            )

        if cancel_event and cancel_event.is_set():
            return {"status": "cancelled"}

        ready_items = [c for c in chapters_state if c.get("status") == "ready" and c.get("filename")]
        remaining_indices = [int(c["index"]) for c in chapters_state if c.get("status") != "ready"]
        is_partial = len(remaining_indices) > 0

        outputs: Dict[str, str] = {}
        output_files: Dict[str, str] = {}
        m4b_skipped_note = ""

        # Package full MP3 + ZIP + M4B only when all chapters are ready (skip on quick Chapter 1 audition!)
        if not is_partial and ready_items:
            chapter_paths = [chapters_dir / c["filename"] for c in ready_items]
            chapter_m4a_paths: List[Optional[Path]] = [
                (chapters_dir / c["m4a_filename"]) if c.get("m4a_filename") else None
                for c in ready_items
            ]

            await _emit_progress(
                progress_cb,
                {
                    "status": "packaging",
                    "progress": 90.0,
                    "done_chunks": total_chunks_to_run,
                    "total_chunks": total_chunks_to_run,
                    "chapters_done": chapters_done,
                    "total_chapters": total_chapters,
                    "chapters": [dict(c) for c in chapters_state],
                    "message": "Đang ghép bản sách nói MP3 đầy đủ, đóng gói ZIP chương & xuất M4B có mục lục...",
                    "ffmpeg_available": has_ffmpeg,
                },
            )

            # 1. Merged Full MP3
            mp3_filename = f"{slug}_{lang_tag}_audiobook_{job_id}.mp3"
            mp3_path = outputs_root / mp3_filename
            await asyncio.to_thread(
                _merge_book_mp3, chapter_paths, mp3_path, book_title, ffmpeg_bin, work_dir
            )
            if mp3_path.is_file():
                outputs["mp3"] = f"/api/download/{mp3_filename}"
                outputs["stream_full"] = f"/api/audio/{job_id}/full"
                output_files["mp3"] = mp3_filename

            # 2. Chapters ZIP
            if config.export_chapter_zip and chapter_paths:
                zip_filename = f"{slug}_{lang_tag}_audiobook_chapters_{job_id}.zip"
                zip_path = outputs_root / zip_filename
                await asyncio.to_thread(_build_chapters_zip, chapter_paths, ready_items, zip_path)
                if zip_path.is_file():
                    outputs["chapters_zip"] = f"/api/download/{zip_filename}"
                    output_files["chapters_zip"] = zip_filename

            # 3. Ultra-fast <2s M4B with Chapter Markers & Cover Art (non-fatal bonus format)
            if config.export_m4b and ffmpeg_bin and chapter_paths:
                await _emit_progress(
                    progress_cb,
                    {
                        "status": "packaging",
                        "progress": 95.0,
                        "outputs": dict(outputs),
                        "output_files": dict(output_files),
                        "message": "Đã xong MP3 & ZIP chương — Đang đóng gói M4B có mục lục chương & ảnh bìa...",
                        "ffmpeg_available": has_ffmpeg,
                    },
                )
                m4b_filename = f"{slug}_{lang_tag}_audiobook_{job_id}.m4b"
                m4b_path = outputs_root / m4b_filename
                try:
                    cover_data = await asyncio.to_thread(
                        extract_book_cover, cover_source_path or input_path
                    )
                    ok_m4b = await asyncio.to_thread(
                        _build_m4b_with_chapters,
                        chapter_paths,
                        ready_items,
                        m4b_path,
                        book_title,
                        ffmpeg_bin,
                        work_dir,
                        cover_data,
                        chapter_m4a_paths=chapter_m4a_paths,
                    )
                    if ok_m4b and m4b_path.is_file():
                        outputs["m4b"] = f"/api/download/{m4b_filename}"
                        output_files["m4b"] = m4b_filename
                    else:
                        m4b_skipped_note = " (đã bỏ qua M4B — MP3 & ZIP vẫn đầy đủ)"
                except Exception as m4b_exc:
                    logger.warning("Non-fatal M4B packaging error for job %s: %s", job_id, m4b_exc)
                    try:
                        m4b_path.unlink(missing_ok=True)
                    except Exception:
                        pass
                    m4b_skipped_note = " (đã bỏ qua M4B — MP3 & ZIP vẫn đầy đủ)"

            if output_files:
                manifest["output_files"] = dict(output_files)
                await asyncio.to_thread(_save_manifest, manifest_path, manifest)

    elapsed_total = round(time.perf_counter() - t0, 1)
    chapters_done, total_dur = _recompute_starts()
    final_status = "partial" if is_partial else "completed"
    final_msg = (
        f"Đã tạo xong {chapters_done}/{total_chapters} chương ({int(total_dur // 60)}p {int(total_dur % 60)}s) — "
        f"bạn có thể nghe thử ngay và bấm 'Tạo tiếp các chương còn lại'!"
        if is_partial
        else f"Đã xuất bản sách nói chuẩn phòng thu ({total_chapters} chương · {int(total_dur // 60)}p {int(total_dur % 60)}s) "
        f"bằng giọng {config.effective_voice()} trong {elapsed_total}s!{m4b_skipped_note}"
    )

    return {
        "status": final_status,
        "is_partial": is_partial,
        "remaining_chapters": remaining_indices,
        "provider": config.provider,
        "model": config.effective_model(),
        "voice": config.effective_voice(),
        "rate": config.rate,
        "narration_mood": config.narration_mood,
        "pacing": config.pacing,
        "mastering": config.mastering,
        "chapter_chime": config.chapter_chime,
        "clean_script": config.clean_script,
        "strip_citations": config.strip_citations,
        "strip_english_gloss": config.strip_english_gloss,
        "config_fingerprint": cfg_fp,
        "progress": round((chapters_done / max(1, total_chapters)) * 100.0, 1) if is_partial else 100.0,
        "done_chunks": done_chunks,
        "total_chunks": total_chunks_to_run,
        "chapters_done": chapters_done,
        "total_chapters": total_chapters,
        "current_chapter": "",
        "eta_seconds": 0,
        "elapsed_seconds": elapsed_total,
        "total_duration_sec": total_dur,
        "ffmpeg_available": has_ffmpeg,
        "chapters": chapters_state,
        "outputs": outputs,
        "output_files": output_files,
        "error": None,
        "message": final_msg,
    }


def _locate_chapter_segments_file(
    chapters_dir: Path,
    manifest: Dict[str, Any],
    chapter_index: int,
) -> Optional[Path]:
    """Find `*.segments.json` for `chapter_index` via manifest or directory scan."""
    m_entry = (manifest.get("chapters") or {}).get(str(chapter_index))
    candidates: List[Path] = []
    if isinstance(m_entry, dict):
        if m_entry.get("segments_filename"):
            candidates.append(chapters_dir / Path(str(m_entry["segments_filename"])).name)
        if m_entry.get("ch_stem"):
            candidates.append(chapters_dir / f"{Path(str(m_entry['ch_stem'])).name}.segments.json")
        if m_entry.get("filename"):
            candidates.append(chapters_dir / f"{Path(str(m_entry['filename'])).stem}.segments.json")

    for cand in candidates:
        if cand.is_file():
            return cand

    if chapters_dir.is_dir():
        prefix = f"{int(chapter_index):02d}_"
        prefix_match: Optional[Path] = None
        for p in sorted(chapters_dir.glob("*.segments.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict) and int(data.get("chapter_index") or -1) == int(chapter_index):
                    return p
            except Exception:
                continue
            if prefix_match is None and p.name.startswith(prefix):
                prefix_match = p
        if prefix_match is not None:
            return prefix_match
    return None


def _resolve_existing_clip(
    ab_dir: Path,
    seg_clips_dir: Path,
    seg_idx: int,
    clip_path_val: Optional[str],
) -> Optional[Tuple[Path, str]]:
    """Return `(clip_path, ext)` if an existing valid segment audio clip is on disk."""
    checked: List[Path] = []
    if clip_path_val:
        raw_p = Path(str(clip_path_val))
        checked.append(raw_p if raw_p.is_absolute() else (ab_dir / raw_p))
    for ext in ("mp3", "wav"):
        checked.append(seg_clips_dir / f"seg_{seg_idx:04d}.{ext}")
    for p in checked:
        try:
            if p.is_file() and p.stat().st_size >= 64:
                ext_norm = "wav" if p.suffix.lower() == ".wav" else "mp3"
                return p, ext_norm
        except OSError:
            continue
    return None


async def regenerate_chapter_segment(
    *,
    output_dir: str,
    job_id: str,
    base_name: str,
    book_title: str,
    chapter_index: int,
    segment_index: int,
    config: AudiobookConfig,
    new_text: Optional[str] = None,
    spoken_text: Optional[str] = None,
    voice_override: Optional[str] = None,
    mood_override: Optional[str] = None,
    cache: Optional[AudioChunkCache] = None,
    cover_path: Optional[str] = None,
    fallback_openai_key: str = "",
    fallback_openai_base_url: str = "",
    fallback_gemini_key: str = "",
    fallback_gemini_base_url: str = "",
) -> Dict[str, Any]:
    """
    Surgical 1-segment regeneration: re-synthesizes ONLY `segment_index` (bypassing TTS cache),
    reuses all other untouched segment clips (self-healing any missing clips via cache/TTS),
    re-assembles ONLY `chapter_index` with mastering + Read-Along sync, and fast-rebuilds
    book-level MP3 / ZIP / <2s M4B so all downloads stay 100% in sync.
    """
    outputs_root = Path(output_dir)
    ab_dir = outputs_root / "audiobooks" / job_id
    chapters_dir = ab_dir / "chapters"
    manifest_path = ab_dir / "manifest.json"
    static_assets_dir = (cache.cache_dir if cache else (outputs_root / "audiobooks" / "_assets"))

    manifest = _load_manifest(manifest_path)
    seg_json_path = _locate_chapter_segments_file(chapters_dir, manifest, int(chapter_index))
    if seg_json_path is None or not seg_json_path.is_file():
        raise FileNotFoundError(
            f"Không tìm thấy dữ liệu phân đoạn (.segments.json) của chương {chapter_index}. "
            "Hãy tạo lại chương này trước khi chỉnh sửa từng đoạn."
        )

    try:
        seg_state = json.loads(seg_json_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(
            f"Không thể đọc file phân đoạn chương {chapter_index} ({seg_json_path.name}): {exc}"
        ) from exc

    segments_list = seg_state.get("segments")
    if not isinstance(segments_list, list) or not segments_list:
        raise ValueError(f"Chương {chapter_index} không có danh sách phân đoạn hợp lệ.")

    target_pos: Optional[int] = None
    if 0 <= int(segment_index) < len(segments_list):
        cand = segments_list[int(segment_index)]
        if isinstance(cand, dict) and int(cand.get("seg_idx", segment_index)) == int(segment_index):
            target_pos = int(segment_index)
    if target_pos is None:
        for i, item in enumerate(segments_list):
            if isinstance(item, dict) and int(item.get("seg_idx", -1)) == int(segment_index):
                target_pos = i
                break
    if target_pos is None:
        raise ValueError(
            f"Chỉ số đoạn {segment_index} không hợp lệ cho chương {chapter_index} "
            f"(chương hiện có {len(segments_list)} đoạn)."
        )

    target = segments_list[target_pos]
    target_kind = str(target.get("kind") or "NARRATION")
    if target_kind == "SCENE_BREAK":
        raise ValueError(
            f"Đoạn số {segment_index} là khoảng lặng chuyển cảnh (SCENE_BREAK), không thể thu lại giọng đọc."
        )

    cfg_snap = seg_state.get("config_snapshot") if isinstance(seg_state.get("config_snapshot"), dict) else {}
    pron_dict = getattr(config, "pronunciation_dict", None) or cfg_snap.get("pronunciation_dict")

    # 1. Update ONLY target segment's display_text, spoken_text, voice, mood
    if new_text is not None and str(new_text).strip():
        target["display_text"] = str(new_text).strip()
    display_text = str(target.get("display_text") or "").strip()

    if spoken_text is not None and str(spoken_text).strip():
        eff_spoken = str(spoken_text).strip()
    else:
        eff_spoken = _apply_pronunciation_dict_safe(display_text, pron_dict)

    if not eff_spoken:
        raise ValueError(
            f"Nội dung văn bản của đoạn {segment_index} chương {chapter_index} đang trống."
        )
    target["spoken_text"] = eff_spoken

    if voice_override is not None and str(voice_override).strip():
        target["voice"] = str(voice_override).strip()
    elif not str(target.get("voice") or "").strip():
        target["voice"] = _voice_for_segment(config, target_kind)

    if mood_override is not None and str(mood_override).strip():
        target["mood"] = str(mood_override).strip()
    elif not str(target.get("mood") or "").strip():
        target["mood"] = config.narration_mood

    async def _synth_for_regen(
        text_to_speak: str,
        seg_cfg: AudiobookConfig,
        role: Any,
        use_cache: Optional[AudioChunkCache],
    ) -> Tuple[bytes, str, Optional[Dict[str, Any]]]:
        if synthesize_text is not _ORIG_SYNTHESIZE_TEXT:
            b, e = await synthesize_text(
                text_to_speak,
                seg_cfg,
                cache=use_cache,
                fallback_openai_key=fallback_openai_key,
                fallback_openai_base_url=fallback_openai_base_url,
                fallback_gemini_key=fallback_gemini_key,
                fallback_gemini_base_url=fallback_gemini_base_url,
            )
            return b, e, None
        return await synthesize_text_with_timings(
            text_to_speak,
            seg_cfg,
            role=role,
            cache=use_cache,
            fallback_openai_key=fallback_openai_key,
            fallback_openai_base_url=fallback_openai_base_url,
            fallback_gemini_key=fallback_gemini_key,
            fallback_gemini_base_url=fallback_gemini_base_url,
        )

    seg_clips_dir = ab_dir / "segments" / f"ch_{int(chapter_index):03d}"
    seg_clips_dir.mkdir(parents=True, exist_ok=True)

    # 2. Synthesize ONLY target segment with cache=None for a genuinely fresh take
    target_seg_idx = int(target.get("seg_idx", target_pos))
    target_cfg = _config_for_segment(config, str(target["voice"]), str(target["mood"]))
    new_bytes, new_ext, new_timings = await _synth_for_regen(
        eff_spoken,
        target_cfg,
        target_kind,
        use_cache=None,
    )
    new_clip_path = seg_clips_dir / f"seg_{target_seg_idx:04d}.{new_ext}"
    alt_ext = "wav" if new_ext == "mp3" else "mp3"
    alt_clip_path = seg_clips_dir / f"seg_{target_seg_idx:04d}.{alt_ext}"
    if alt_clip_path.is_file():
        try:
            alt_clip_path.unlink()
        except OSError:
            pass
    await asyncio.to_thread(_atomic_write_bytes, new_clip_path, new_bytes)
    target["clip_path"] = f"segments/ch_{int(chapter_index):03d}/seg_{target_seg_idx:04d}.{new_ext}"
    target["native_cues"] = (new_timings or {}).get("cues") if isinstance(new_timings, dict) else None

    # 3. Collect untouched clips & transparently self-heal any missing sibling clips via cache/TTS
    beats: List[NarrationSegment] = []
    beat_audio_map: Dict[int, Tuple[Path, str, Optional[Dict[str, Any]]]] = {}

    for pos, seg_rec in enumerate(segments_list):
        kind = str(seg_rec.get("kind") or "NARRATION")
        d_txt = str(seg_rec.get("display_text") or "")
        s_txt = str(seg_rec.get("spoken_text") or "") or d_txt
        s_idx = int(seg_rec.get("seg_idx", pos))
        beat = _make_narration_segment(
            kind=kind,
            text=d_txt,
            paragraph_index=int(seg_rec.get("p_idx") or 0),
            pause_before_ms=int(seg_rec.get("pause_before_ms") or 0),
            pause_after_ms=int(seg_rec.get("pause_after_ms") or 620),
            is_paragraph_end=bool(seg_rec.get("is_paragraph_end", False)),
            is_title=bool(seg_rec.get("is_title", False)),
            spoken_text=s_txt,
        )
        beats.append(beat)

        if kind == "SCENE_BREAK" or not d_txt.strip():
            continue

        if pos == target_pos:
            beat_audio_map[pos] = (new_clip_path, new_ext, new_timings)
            continue

        found = _resolve_existing_clip(ab_dir, seg_clips_dir, s_idx, seg_rec.get("clip_path"))
        if found is not None:
            clip_p, clip_ext = found
            saved_cues = seg_rec.get("native_cues")
            t_meta = {"cues": saved_cues} if saved_cues else None
            beat_audio_map[pos] = (clip_p, clip_ext, t_meta)
        else:
            # Graceful self-heal if an untouched segment clip was deleted/missing on disk
            other_voice = str(seg_rec.get("voice") or "").strip() or _voice_for_segment(config, kind)
            other_mood = str(seg_rec.get("mood") or "").strip() or config.narration_mood
            other_cfg = _config_for_segment(config, other_voice, other_mood)
            other_spoken = s_txt.strip() or _apply_pronunciation_dict_safe(d_txt, pron_dict)
            h_bytes, h_ext, h_timings = await _synth_for_regen(
                other_spoken,
                other_cfg,
                kind,
                use_cache=cache,
            )
            h_clip_path = seg_clips_dir / f"seg_{s_idx:04d}.{h_ext}"
            await asyncio.to_thread(_atomic_write_bytes, h_clip_path, h_bytes)
            seg_rec["clip_path"] = f"segments/ch_{int(chapter_index):03d}/seg_{s_idx:04d}.{h_ext}"
            seg_rec["native_cues"] = (h_timings or {}).get("cues") if isinstance(h_timings, dict) else None
            beat_audio_map[pos] = (h_clip_path, h_ext, h_timings)

    # 4. Re-assemble ONLY this chapter with studio mastering + Read-Along sync
    ffmpeg_bin = shutil.which("ffmpeg")
    ch_title = str(seg_state.get("title") or f"Chương {chapter_index}")
    ch_stem = str(seg_state.get("ch_stem") or f"{int(chapter_index):02d}_{_safe_filename(ch_title, max_len=48)}")
    ch_mp3_filename = str(seg_state.get("mp3_filename") or f"{ch_stem}.mp3")
    ch_m4a_filename = str(seg_state.get("m4a_filename") or f"{ch_stem}.m4a")
    ch_sync_filename = str(seg_state.get("sync_filename") or f"{ch_stem}.sync.json")
    ch_segments_filename = seg_json_path.name

    ch_mp3_path = chapters_dir / ch_mp3_filename
    ch_m4a_path = (chapters_dir / ch_m4a_filename) if (config.export_m4b and ffmpeg_bin) else None
    ch_sync_path = chapters_dir / ch_sync_filename

    with tempfile.TemporaryDirectory(prefix=f"bth_regen_{job_id}_c{chapter_index}_") as tmp_dir_str:
        work_dir = Path(tmp_dir_str)

        timeline, m4a_ok = await asyncio.to_thread(
            _assemble_chapter_studio,
            beats,
            beat_audio_map,
            ch_mp3_path,
            ffmpeg_bin,
            work_dir,
            out_m4a=ch_m4a_path,
            mastering_mode=config.mastering,
            pacing=config.pacing,
            chapter_chime=config.chapter_chime,
            static_assets_dir=static_assets_dir,
        )
        dur_sec = await asyncio.to_thread(_probe_duration_seconds, ch_mp3_path)

        timeline_by_pos: Dict[int, Dict[str, Any]] = {
            int(t["seg_idx"]): t for t in timeline if "seg_idx" in t
        }
        segments_meta: List[Dict[str, Any]] = []
        for pos, seg_rec in enumerate(segments_list):
            t_info = timeline_by_pos.get(pos)
            if t_info:
                seg_rec["start"] = round(float(t_info.get("start") or 0.0), 3)
                seg_rec["duration_sec"] = round(float(t_info.get("duration") or 0.0), 3)
                # Ensure timeline seg_idx matches segment's canonical seg_idx
                t_info["seg_idx"] = int(seg_rec.get("seg_idx", pos))
            segments_meta.append(_public_segment_meta(seg_rec))

        sync_saved = False
        if config.generate_sync and timeline:
            has_native = any(bool(t.get("native_cues")) for t in timeline)
            precision = "sentence_native" if has_native else "calibrated_sentence"
            sync_manifest = build_chapter_sync_manifest(
                chapter_index=int(chapter_index),
                title=ch_title,
                provider=config.provider,
                voice=config.effective_voice(),
                segments_timeline=timeline,
                total_duration_sec=dur_sec,
                timing_precision=precision,
                segments_meta=segments_meta,
            )
            await asyncio.to_thread(write_sync_manifest, ch_sync_path, sync_manifest)
            sync_saved = True

        seg_state["mp3_filename"] = ch_mp3_filename
        seg_state["m4a_filename"] = ch_m4a_filename if m4a_ok else None
        seg_state["sync_filename"] = ch_sync_filename if sync_saved else None
        seg_state["config_snapshot"] = _config_snapshot(config)
        seg_state["segments"] = segments_list
        await asyncio.to_thread(_write_json_atomic, seg_json_path, seg_state)

        # 5. Update manifest.json & recompute chapter timings
        built_ts = round(time.time(), 2)
        chapters_map = manifest.setdefault("chapters", {})
        prev_m_entry = chapters_map.get(str(chapter_index)) if isinstance(chapters_map.get(str(chapter_index)), dict) else {}
        chapters_map[str(chapter_index)] = {
            **prev_m_entry,
            "index": int(chapter_index),
            "title": ch_title,
            "ch_stem": ch_stem,
            "status": "ready",
            "filename": ch_mp3_filename,
            "m4a_filename": ch_m4a_filename if m4a_ok else None,
            "sync_filename": ch_sync_filename if sync_saved else None,
            "segments_filename": ch_segments_filename,
            "duration_sec": round(dur_sec, 2),
            "built_at": built_ts,
        }

        sorted_keys = sorted(
            chapters_map.keys(),
            key=lambda k: int(k) if str(k).isdigit() else 999999,
        )
        chapters_list: List[Dict[str, Any]] = []
        cursor_sec = 0.0
        for k in sorted_keys:
            entry = chapters_map[k]
            if not isinstance(entry, dict):
                continue
            idx_val = int(entry.get("index") or (int(k) if str(k).isdigit() else len(chapters_list) + 1))
            is_ready = (
                entry.get("status") == "ready"
                and bool(entry.get("filename"))
                and (chapters_dir / str(entry["filename"])).is_file()
            )
            ch_dur = round(float(entry.get("duration_sec") or 0.0), 2) if is_ready else 0.0
            has_sync_ch = bool(entry.get("sync_filename")) and (chapters_dir / str(entry["sync_filename"])).is_file()
            ch_meta = {
                "index": idx_val,
                "title": str(entry.get("title") or f"Chương {idx_val}"),
                "status": "ready" if is_ready else str(entry.get("status") or "pending"),
                "filename": entry.get("filename") if is_ready else None,
                "m4a_filename": entry.get("m4a_filename") if is_ready else None,
                "sync_filename": entry.get("sync_filename") if has_sync_ch else None,
                "segments_filename": entry.get("segments_filename"),
                "has_sync": has_sync_ch,
                "duration_sec": ch_dur,
                "start_sec": round(cursor_sec, 2),
                "url": f"/api/audio/{job_id}/chapter/{idx_val}" if is_ready else None,
                "sync_url": f"/api/audio/{job_id}/chapter/{idx_val}/sync" if has_sync_ch else None,
                "char_count": int(entry.get("char_count") or 0),
                "est_duration_sec": float(entry.get("est_duration_sec") or 0.0),
                "built_at": entry.get("built_at"),
            }
            chapters_list.append(ch_meta)
            if is_ready:
                cursor_sec += ch_dur

        total_dur = round(cursor_sec, 2)
        updated_chapter_meta = next(
            (c for c in chapters_list if int(c["index"]) == int(chapter_index)),
            chapters_list[0],
        )

        # 6. Fast-rebuild book-level outputs (MP3, ZIP, <2s M4B) from all ready chapters
        ready_items = [c for c in chapters_list if c.get("status") == "ready" and c.get("filename")]
        outputs: Dict[str, str] = {}
        output_files: Dict[str, str] = {}

        if ready_items:
            chapter_paths = [chapters_dir / str(c["filename"]) for c in ready_items]
            chapter_m4a_paths: List[Optional[Path]] = [
                (chapters_dir / str(c["m4a_filename"])) if c.get("m4a_filename") else None
                for c in ready_items
            ]

            safe_base = _safe_filename(
                base_name or str(manifest.get("base_name") or f"book_{job_id}"),
                max_len=80,
            )
            suffix_tag = f"_audiobook_{job_id}"
            stem_prefix = safe_base[: -len(suffix_tag)] if safe_base.endswith(suffix_tag) else safe_base
            prev_out_files = manifest.get("output_files") if isinstance(manifest.get("output_files"), dict) else {}

            mp3_filename = str(prev_out_files.get("mp3") or f"{stem_prefix}_audiobook_{job_id}.mp3")
            zip_filename = str(prev_out_files.get("chapters_zip") or f"{stem_prefix}_audiobook_chapters_{job_id}.zip")
            m4b_filename = str(prev_out_files.get("m4b") or f"{stem_prefix}_audiobook_{job_id}.m4b")

            mp3_path = outputs_root / mp3_filename
            await asyncio.to_thread(
                _merge_book_mp3, chapter_paths, mp3_path, book_title, ffmpeg_bin, work_dir
            )
            if mp3_path.is_file():
                outputs["mp3"] = f"/api/download/{mp3_filename}"
                outputs["stream_full"] = f"/api/audio/{job_id}/full"
                output_files["mp3"] = mp3_filename

            if config.export_chapter_zip:
                zip_path = outputs_root / zip_filename
                await asyncio.to_thread(_build_chapters_zip, chapter_paths, ready_items, zip_path)
                if zip_path.is_file():
                    outputs["chapters_zip"] = f"/api/download/{zip_filename}"
                    output_files["chapters_zip"] = zip_filename

            if config.export_m4b and ffmpeg_bin:
                m4b_path = outputs_root / m4b_filename
                try:
                    cover_data = await asyncio.to_thread(_extract_cover_data, cover_path)
                    ok_m4b = await asyncio.to_thread(
                        _build_m4b_with_chapters,
                        chapter_paths,
                        ready_items,
                        m4b_path,
                        book_title,
                        ffmpeg_bin,
                        work_dir,
                        cover_data,
                        chapter_m4a_paths=chapter_m4a_paths,
                    )
                    if ok_m4b and m4b_path.is_file():
                        outputs["m4b"] = f"/api/download/{m4b_filename}"
                        output_files["m4b"] = m4b_filename
                except Exception as m4b_exc:
                    logger.warning(
                        "Non-fatal M4B rebuild error during segment regen for job %s: %s",
                        job_id,
                        m4b_exc,
                    )

        if output_files:
            manifest["output_files"] = dict(output_files)
        await asyncio.to_thread(_save_manifest, manifest_path, manifest)

    return {
        "chapter": updated_chapter_meta,
        "chapters": chapters_list,
        "outputs": outputs,
        "output_files": output_files,
        "total_duration_sec": total_dur,
        "segment": _public_segment_meta(target),
    }
