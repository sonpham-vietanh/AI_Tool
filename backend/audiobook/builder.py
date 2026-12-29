"""Flagship Audiobook builder: narration rhythm, studio mastering, Read-Along sync, incremental resume & <2s M4B."""
from __future__ import annotations

import asyncio
import hashlib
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


def _save_manifest(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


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
                timeline.append(
                    {
                        "text": beat.text,
                        "p_idx": beat.paragraph_index,
                        "is_title": beat.is_title,
                        "start": round(cursor_sec, 3),
                        "duration": round(seg_dur, 3),
                        "native_cues": (timings_meta or {}).get("cues") if isinstance(timings_meta, dict) else None,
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
            timeline.append(
                {
                    "text": beat.text,
                    "p_idx": beat.paragraph_index,
                    "is_title": beat.is_title,
                    "start": round(cursor_sec, 3),
                    "duration": est_dur,
                    "native_cues": (timings_meta or {}).get("cues") if isinstance(timings_meta, dict) else None,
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

    chapter_plans: List[Tuple[ChapterScript, List[NarrationSegment], str]] = []
    for ch in chapters:
        raw_beats = build_chapter_narration_segments(
            ch.title,
            ch.paragraphs,
            lang_code=config.target_lang_code or lang_tag or "vi",
            pacing=config.pacing,
            announce_chapters=config.announce_chapters,
            strip_english_gloss=config.strip_english_gloss,
        )
        packed_beats = pack_narration_beats(raw_beats, max_chars=chunk_limit)
        if not any(b.kind != "SCENE_BREAK" and b.text for b in packed_beats):
            continue
        chapter_plans.append((ch, packed_beats, _chapter_text_hash(ch)))

    if not chapter_plans:
        raise RuntimeError("Kịch bản sách nói trống sau khi làm sạch.")

    total_chapters = len(chapter_plans)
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
    manifest["job_id"] = job_id
    manifest["config_fingerprint"] = cfg_fp
    manifest["total_chapters"] = total_chapters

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
    use_custom_2tuple = synthesizer is not None or (synthesize_text is not _ORIG_SYNTHESIZE_TEXT)

    async def _run_synth(beat: NarrationSegment) -> Tuple[bytes, str, Optional[Dict[str, Any]]]:
        if synthesizer is not None:
            b, e = await synthesizer(beat.text, config)
            return b, e, None
        if synthesize_text is not _ORIG_SYNTHESIZE_TEXT:
            b, e = await synthesize_text(
                beat.text,
                config,
                cache=cache,
                fallback_openai_key=fallback_openai_key,
                fallback_openai_base_url=fallback_openai_base_url,
                fallback_gemini_key=fallback_gemini_key,
                fallback_gemini_base_url=fallback_gemini_base_url,
            )
            return b, e, None
        return await synthesize_text_with_timings(
            beat.text,
            config,
            role=beat.kind,
            cache=cache,
            fallback_openai_key=fallback_openai_key,
            fallback_openai_base_url=fallback_openai_base_url,
            fallback_gemini_key=fallback_gemini_key,
            fallback_gemini_base_url=fallback_gemini_base_url,
        )

    done_chunks = 0
    sem = asyncio.Semaphore(max(1, min(8, config.concurrency)))

    with tempfile.TemporaryDirectory(prefix=f"bth_audio_{job_id}_") as tmp_dir_str:
        work_dir = Path(tmp_dir_str)

        for ch_idx in chapters_to_build:
            if cancel_event and cancel_event.is_set():
                return {"status": "cancelled"}

            ch, beats, t_hash = chapter_plans[ch_idx - 1]
            chapters_state[ch_idx - 1]["status"] = "synthesizing"
            beat_audio_map: Dict[int, Tuple[Path, str, Optional[Dict[str, Any]]]] = {}
            spoken_indices = [i for i, b in enumerate(beats) if b.kind != "SCENE_BREAK" and b.text]

            async def _synth_one(b_i: int, beat: NarrationSegment) -> None:
                nonlocal done_chunks
                if cancel_event and cancel_event.is_set():
                    return
                async with sem:
                    if cancel_event and cancel_event.is_set():
                        return
                    audio_bytes, audio_ext, timings_meta = await _run_synth(beat)
                    c_path = work_dir / f"ch{ch_idx:03d}_ck{b_i:04d}.{audio_ext}"
                    await asyncio.to_thread(c_path.write_bytes, audio_bytes)
                    beat_audio_map[b_i] = (c_path, audio_ext, timings_meta)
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
            ch_filename = f"{ch_idx:02d}_{ch_slug}.mp3"
            ch_m4a_filename = f"{ch_idx:02d}_{ch_slug}.m4a"
            ch_sync_filename = f"{ch_idx:02d}_{ch_slug}.sync.json"
            ch_mp3_path = chapters_dir / ch_filename
            ch_m4a_path = (chapters_dir / ch_m4a_filename) if (config.export_m4b and ffmpeg_bin) else None
            ch_sync_path = chapters_dir / ch_sync_filename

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
                )
                await asyncio.to_thread(write_sync_manifest, ch_sync_path, sync_manifest)
                sync_saved = True

            built_ts = round(time.time(), 2)
            chapters_state[ch_idx - 1].update(
                {
                    "status": "ready",
                    "filename": ch_filename,
                    "m4a_filename": ch_m4a_filename if m4a_ok else None,
                    "sync_filename": ch_sync_filename if sync_saved else None,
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
                "text_hash": t_hash,
                "config_fingerprint": cfg_fp,
                "status": "ready",
                "filename": ch_filename,
                "m4a_filename": ch_m4a_filename if m4a_ok else None,
                "sync_filename": ch_sync_filename if sync_saved else None,
                "duration_sec": round(dur_sec, 2),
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
