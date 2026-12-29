"""Audiobook builder: orchestrates chapter extraction, parallel TTS, MP3/M4B/ZIP assembly."""
from __future__ import annotations

import asyncio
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
from .script_extractor import (
    ChapterScript,
    chunk_chapter_paragraphs,
    extract_book_chapters,
    extract_book_cover,
)
from .tts_engines import AudioChunkCache, synthesize_text

logger = logging.getLogger(__name__)

CHUNK_LIMITS_BY_PROVIDER = {
    "google_tts": 1200,
    "edge": 1800,
    "openai": 1600,
    "gemini": 1200,
    "elevenlabs": 1500,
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
        # Avoid flashing console windows on Windows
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
                    return round(val, 2)
        except Exception as exc:
            logger.debug("ffprobe failed for %s: %s", audio_path, exc)

    # Fallback estimate assuming ~64 kbps MP3 (8000 bytes/sec)
    try:
        size = audio_path.stat().st_size
        return round(max(0.5, size / 8000.0), 2)
    except Exception:
        return 0.0


def _make_silence_mp3(path: Path, duration_ms: int, ffmpeg_bin: str) -> bool:
    dur_s = max(0.05, duration_ms / 1000.0)
    proc = _run_subprocess(
        [
            ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=24000:cl=mono",
            "-t",
            f"{dur_s:.3f}",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "64k",
            "-ar",
            "24000",
            "-ac",
            "1",
            str(path),
        ],
        timeout=30,
    )
    return proc.returncode == 0 and path.is_file()


def _transcode_to_standard_mp3(src: Path, dst: Path, ffmpeg_bin: str) -> bool:
    proc = _run_subprocess(
        [
            ffmpeg_bin,
            "-y",
            "-i",
            str(src),
            "-vn",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "96k",
            "-ar",
            "24000",
            "-ac",
            "1",
            str(dst),
        ],
        timeout=120,
    )
    return proc.returncode == 0 and dst.is_file()


def _assemble_chapter_mp3(
    chunk_files: List[Tuple[Path, str]],
    out_mp3: Path,
    ffmpeg_bin: Optional[str],
    work_dir: Path,
    *,
    has_title_chunk: bool = False,
) -> None:
    """Assemble synthesized chunk files into one clean, uniform MP3 chapter file."""
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    if not chunk_files:
        raise RuntimeError("Không có đoạn âm thanh nào để ghép chương.")

    if ffmpeg_bin:
        normalized_parts: List[Path] = []
        silence_short = work_dir / "_silence_350ms.mp3"
        silence_title = work_dir / "_silence_700ms.mp3"
        has_short = silence_short.is_file() or _make_silence_mp3(silence_short, 350, ffmpeg_bin)
        has_title_pause = silence_title.is_file() or _make_silence_mp3(silence_title, 700, ffmpeg_bin)

        for idx, (src_path, ext) in enumerate(chunk_files):
            std_path = work_dir / f"{out_mp3.stem}_p{idx:04d}.mp3"
            if not _transcode_to_standard_mp3(src_path, std_path, ffmpeg_bin):
                # If transcoding fails on an already-mp3 file, fall back to copying it
                if ext == "mp3":
                    shutil.copy2(src_path, std_path)
                else:
                    raise RuntimeError(f"FFmpeg không thể chuyển đổi đoạn audio {src_path.name}")
            normalized_parts.append(std_path)
            if idx + 1 < len(chunk_files):
                if idx == 0 and has_title_chunk and has_title_pause:
                    normalized_parts.append(silence_title)
                elif has_short:
                    normalized_parts.append(silence_short)

        concat_txt = work_dir / f"{out_mp3.stem}_concat.txt"
        concat_txt.write_text(
            "\n".join(_ffmpeg_concat_escape(p) for p in normalized_parts),
            encoding="utf-8",
        )
        proc = _run_subprocess(
            [
                ffmpeg_bin,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_txt),
                "-c",
                "copy",
                str(out_mp3),
            ],
            timeout=300,
        )
        if proc.returncode == 0 and out_mp3.is_file() and out_mp3.stat().st_size > 0:
            return
        # Retry with re-encode if stream copy had minor frame mismatch
        proc2 = _run_subprocess(
            [
                ffmpeg_bin,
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
                str(out_mp3),
            ],
            timeout=300,
        )
        if proc2.returncode == 0 and out_mp3.is_file() and out_mp3.stat().st_size > 0:
            return
        raise RuntimeError(
            f"FFmpeg lỗi ghép chương {out_mp3.name}: {proc2.stderr.decode('utf-8', errors='ignore')[:250]}"
        )

    # No ffmpeg fallback: direct concatenation for MP3 streams
    non_mp3 = [ext for _, ext in chunk_files if ext != "mp3"]
    if non_mp3:
        raise RuntimeError(
            "Nguồn giọng đọc này trả về WAV và máy chủ chưa cài FFmpeg để chuyển sang MP3. "
            "Hãy cài FFmpeg hoặc chuyển sang Edge TTS / OpenAI TTS."
        )
    with open(out_mp3, "wb") as f_out:
        for src_path, _ in chunk_files:
            f_out.write(src_path.read_bytes())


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
        silence_chap = work_dir / "_silence_1000ms.mp3"
        has_gap = _make_silence_mp3(silence_chap, 1000, ffmpeg_bin)
        lines: List[str] = []
        for idx, cp in enumerate(chapter_paths):
            lines.append(_ffmpeg_concat_escape(cp))
            if has_gap and idx + 1 < len(chapter_paths):
                lines.append(_ffmpeg_concat_escape(silence_chap))
        concat_txt.write_text("\n".join(lines), encoding="utf-8")
        proc = _run_subprocess(
            [
                ffmpeg_bin,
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
) -> bool:
    """Create an Apple Books / Audible-compatible M4B audiobook with chapter markers & cover."""
    concat_txt = work_dir / "_m4b_concat.txt"
    concat_txt.write_text(
        "\n".join(_ffmpeg_concat_escape(cp) for cp in chapter_paths),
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

    aac_args = [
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
                *aac_args,
                "-c:v",
                "copy",
                "-disposition:v:0",
                "attached_pic",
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
                *aac_args,
                "-movflags",
                "+faststart",
                "-f",
                "ipod",
                str(out_m4b),
            ]
        )

    total_dur_sec = sum(float(ch.get("duration_sec") or 0) for ch in chapters_meta)
    m4b_timeout = max(300, min(1800, int(total_dur_sec * 0.25) + 180))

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

    # Retry without cover art if cover stream caused mux error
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
            chapter_paths, chapters_meta, out_m4b, book_title, ffmpeg_bin, work_dir, cover_data=None
        )
    logger.warning(
        "M4B creation failed: %s", proc.stderr.decode("utf-8", errors="ignore")[:250]
    )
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
    Full Audiobook generation pipeline:
      1. Extract structured chapters + clean narration script.
      2. Synthesize text chunks concurrently (with disk caching & cancellation).
      3. Assemble per-chapter MP3s for instant web playback & seeking.
      4. Merge full MP3, build chapter-marked M4B (if ffmpeg available), and ZIP chapters.
    """
    t0 = time.perf_counter()
    outputs_root = Path(outputs_dir)
    job_audio_dir = outputs_root / "audiobooks" / job_id
    chapters_dir = job_audio_dir / "chapters"
    chapters_dir.mkdir(parents=True, exist_ok=True)

    ffmpeg_bin = shutil.which("ffmpeg")
    has_ffmpeg = bool(ffmpeg_bin)

    await _emit_progress(
        progress_cb,
        {
            "status": "extracting",
            "progress": 2.0,
            "message": "Đang tách chương & làm sạch kịch bản đọc (Narrator Prep)...",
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

    chunk_limit = CHUNK_LIMITS_BY_PROVIDER.get(config.provider, 1600)
    chapter_plans: List[Tuple[ChapterScript, List[str], bool]] = []
    total_chunks = 0
    for ch in chapters:
        body_chunks = chunk_chapter_paragraphs(ch.paragraphs, max_chars=chunk_limit)
        if not body_chunks:
            continue
        has_title_chunk = False
        chunks_for_ch = list(body_chunks)
        if config.announce_chapters and ch.title:
            title_spoken = ch.title.strip()
            if title_spoken and title_spoken[-1] not in ".!?…":
                title_spoken += "."
            chunks_for_ch.insert(0, title_spoken)
            has_title_chunk = True
        chapter_plans.append((ch, chunks_for_ch, has_title_chunk))
        total_chunks += len(chunks_for_ch)

    if total_chunks == 0:
        raise RuntimeError("Kịch bản sách nói trống sau khi làm sạch.")

    total_chapters = len(chapter_plans)
    await _emit_progress(
        progress_cb,
        {
            "status": "synthesizing",
            "progress": 5.0,
            "done_chunks": 0,
            "total_chunks": total_chunks,
            "chapters_done": 0,
            "total_chapters": total_chapters,
            "current_chapter": chapter_plans[0][0].title,
            "message": f"Đã chuẩn bị {total_chapters} chương ({total_chunks} đoạn đọc) — Bắt đầu tổng hợp giọng nói...",
            "ffmpeg_available": has_ffmpeg,
        },
    )

    if synthesizer is None:
        async def _default_synth(txt: str, cfg: AudiobookConfig) -> Tuple[bytes, str]:
            return await synthesize_text(
                txt,
                cfg,
                cache=cache,
                fallback_openai_key=fallback_openai_key,
                fallback_openai_base_url=fallback_openai_base_url,
                fallback_gemini_key=fallback_gemini_key,
                fallback_gemini_base_url=fallback_gemini_base_url,
            )

        synth_fn: SynthesizerFn = _default_synth
    else:
        synth_fn = synthesizer

    # Clean old chapters before regenerating
    for old_f in chapters_dir.glob("*.mp3"):
        try:
            old_f.unlink()
        except Exception:
            pass

    done_chunks = 0
    chapters_done = 0
    chapter_paths: List[Path] = []
    chapters_meta: List[Dict[str, Any]] = []
    cursor_sec = 0.0
    sem = asyncio.Semaphore(max(1, min(8, config.concurrency)))

    with tempfile.TemporaryDirectory(prefix=f"bth_audio_{job_id}_") as tmp_dir_str:
        work_dir = Path(tmp_dir_str)

        for ch_idx, (ch, chunks_list, has_title_chunk) in enumerate(chapter_plans, start=1):
            if cancel_event and cancel_event.is_set():
                return {"status": "cancelled"}

            chunk_results: List[Optional[Tuple[Path, str]]] = [None] * len(chunks_list)

            async def _synth_one(c_idx: int, c_text: str) -> None:
                nonlocal done_chunks
                if cancel_event and cancel_event.is_set():
                    return
                async with sem:
                    if cancel_event and cancel_event.is_set():
                        return
                    audio_bytes, audio_ext = await synth_fn(c_text, config)
                    c_path = work_dir / f"ch{ch_idx:03d}_ck{c_idx:04d}.{audio_ext}"
                    await asyncio.to_thread(c_path.write_bytes, audio_bytes)
                    chunk_results[c_idx] = (c_path, audio_ext)
                    done_chunks += 1
                    elapsed = max(0.1, time.perf_counter() - t0)
                    rate_cps = done_chunks / elapsed
                    remaining = max(0, total_chunks - done_chunks)
                    eta_s = round(remaining / rate_cps, 1) if rate_cps > 0 else None
                    pct = 5.0 + (done_chunks / total_chunks) * 82.0
                    await _emit_progress(
                        progress_cb,
                        {
                            "status": "synthesizing",
                            "progress": round(pct, 1),
                            "done_chunks": done_chunks,
                            "total_chunks": total_chunks,
                            "chapters_done": chapters_done,
                            "total_chapters": total_chapters,
                            "current_chapter": ch.title,
                            "eta_seconds": eta_s,
                            "message": (
                                f"Đang thu âm chương {ch_idx}/{total_chapters}: "
                                f"'{ch.title}' ({done_chunks}/{total_chunks} đoạn)..."
                            ),
                            "ffmpeg_available": has_ffmpeg,
                        },
                    )

            await asyncio.gather(*[_synth_one(i, t) for i, t in enumerate(chunks_list)])

            if cancel_event and cancel_event.is_set():
                return {"status": "cancelled"}

            ordered_files = [item for item in chunk_results if item is not None]
            if len(ordered_files) != len(chunks_list):
                raise RuntimeError(f"Thiếu đoạn âm thanh ở chương {ch_idx}: {ch.title}")

            ch_slug = _safe_filename(ch.title, max_len=48)
            ch_filename = f"{ch_idx:02d}_{ch_slug}.mp3"
            ch_mp3_path = chapters_dir / ch_filename

            await asyncio.to_thread(
                _assemble_chapter_mp3,
                ordered_files,
                ch_mp3_path,
                ffmpeg_bin,
                work_dir,
                has_title_chunk=has_title_chunk,
            )

            dur_sec = await asyncio.to_thread(_probe_duration_seconds, ch_mp3_path)
            chapter_paths.append(ch_mp3_path)
            chapters_meta.append(
                {
                    "index": ch_idx,
                    "title": ch.title,
                    "filename": ch_filename,
                    "duration_sec": dur_sec,
                    "start_sec": round(cursor_sec, 2),
                    "url": f"/api/audio/{job_id}/chapter/{ch_idx}",
                    "char_count": ch.char_count,
                }
            )
            cursor_sec += dur_sec
            chapters_done += 1

            await _emit_progress(
                progress_cb,
                {
                    "status": "synthesizing",
                    "progress": round(5.0 + (done_chunks / total_chunks) * 82.0, 1),
                    "done_chunks": done_chunks,
                    "total_chunks": total_chunks,
                    "chapters_done": chapters_done,
                    "total_chapters": total_chapters,
                    "current_chapter": ch.title,
                    "chapters": list(chapters_meta),
                    "total_duration_sec": round(cursor_sec, 2),
                    "ffmpeg_available": has_ffmpeg,
                },
            )

        if cancel_event and cancel_event.is_set():
            return {"status": "cancelled"}

        # Packaging phase: Full MP3 + Chapters ZIP + M4B with chapter markers
        await _emit_progress(
            progress_cb,
            {
                "status": "packaging",
                "progress": 90.0,
                "done_chunks": total_chunks,
                "total_chunks": total_chunks,
                "chapters_done": total_chapters,
                "total_chapters": total_chapters,
                "message": "Đang ghép bản sách nói MP3 đầy đủ, đóng gói ZIP chương & xuất M4B có mục lục...",
                "ffmpeg_available": has_ffmpeg,
            },
        )

        outputs: Dict[str, str] = {}
        output_files: Dict[str, str] = {}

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
            await asyncio.to_thread(_build_chapters_zip, chapter_paths, chapters_meta, zip_path)
            if zip_path.is_file():
                outputs["chapters_zip"] = f"/api/download/{zip_filename}"
                output_files["chapters_zip"] = zip_filename

        # 3. M4B with Chapter Markers & Cover Art (non-fatal bonus format: MP3 & ZIP are always preserved)
        m4b_skipped_note = ""
        if config.export_m4b and ffmpeg_bin and chapter_paths:
            await _emit_progress(
                progress_cb,
                {
                    "status": "packaging",
                    "progress": 95.0,
                    "outputs": dict(outputs),
                    "output_files": dict(output_files),
                    "message": "Đã xong MP3 & ZIP chương — Đang đóng gói thêm ấn phẩm M4B có mục lục...",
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
                    chapters_meta,
                    m4b_path,
                    book_title,
                    ffmpeg_bin,
                    work_dir,
                    cover_data,
                )
                if ok_m4b and m4b_path.is_file():
                    outputs["m4b"] = f"/api/download/{m4b_filename}"
                    output_files["m4b"] = m4b_filename
                else:
                    m4b_skipped_note = " (đã bỏ qua M4B do sách quá dài/ffmpeg lỗi — MP3 & ZIP vẫn đầy đủ)"
            except Exception as m4b_exc:
                logger.warning("Non-fatal M4B packaging error for job %s: %s", job_id, m4b_exc)
                try:
                    m4b_path.unlink(missing_ok=True)
                except Exception:
                    pass
                m4b_skipped_note = " (đã bỏ qua M4B do lỗi đóng gói — MP3 & ZIP vẫn đầy đủ)"

    elapsed_total = round(time.perf_counter() - t0, 1)
    total_dur = round(sum(float(c.get("duration_sec") or 0) for c in chapters_meta), 2)
    return {
        "status": "completed",
        "provider": config.provider,
        "model": config.effective_model(),
        "voice": config.effective_voice(),
        "rate": config.rate,
        "clean_script": config.clean_script,
        "strip_citations": config.strip_citations,
        "progress": 100.0,
        "done_chunks": total_chunks,
        "total_chunks": total_chunks,
        "chapters_done": total_chapters,
        "total_chapters": total_chapters,
        "current_chapter": "",
        "eta_seconds": 0,
        "elapsed_seconds": elapsed_total,
        "total_duration_sec": total_dur,
        "ffmpeg_available": has_ffmpeg,
        "chapters": chapters_meta,
        "outputs": outputs,
        "output_files": output_files,
        "error": None,
        "message": (
            f"Đã xuất bản sách nói ({total_chapters} chương · {int(total_dur // 60)}p {int(total_dur % 60)}s) "
            f"bằng giọng {config.effective_voice()} trong {elapsed_total}s!{m4b_skipped_note}"
        ),
    }
