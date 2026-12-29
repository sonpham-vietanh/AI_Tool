"""Studio audio mastering (ACX/Audible voice chain), room-tone pauses, chimes & fast M4B muxing."""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Warm, non-fatiguing studio voice mastering filter chain (verified FFmpeg syntax)
# 1. highpass=80Hz: strip sub-rumble before compression
# 2. Warmth (+1.5dB @ 160Hz), de-mud (-2dB @ 320Hz), vocal presence (+1.5dB @ 3.2kHz)
# 3. deesser: gently tame Vietnamese 's/x/ch' sibilance
# 4. acompressor: smooth sentence-to-sentence level glue (2.5:1)
VOICE_MASTER_PRE_CHAIN = (
    "highpass=f=80:poles=2,"
    "equalizer=f=160:t=q:w=1.0:g=1.5,"
    "equalizer=f=320:t=q:w=1.2:g=-2.0,"
    "equalizer=f=3200:t=q:w=1.4:g=1.5,"
    "deesser=i=0.22:m=0.40:f=0.5:s=o,"
    "acompressor=threshold=-20dB:ratio=2.5:attack=15:release=220:knee=4:makeup=1.5"
)

# Fast single-pass studio chain (avoids single-pass dynamic loudnorm pumping; alimiter level=disabled)
VOICE_MASTER_FAST_CHAIN = (
    f"{VOICE_MASTER_PRE_CHAIN},"
    "alimiter=limit=0.707:attack=5:release=50:level=disabled"
)


def _run_ffmpeg(cmd: List[str], timeout: int = 300) -> subprocess.CompletedProcess:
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


def make_room_tone_mp3(
    path: Path,
    duration_ms: int,
    ffmpeg_bin: str,
    *,
    sample_rate: int = 24000,
    bitrate: str = "96k",
) -> bool:
    """
    Generate warm synthetic room-tone (-64 dB low-passed brown noise) instead of jarring
    digital zero silence so pauses between sentences/paragraphs feel natural and studio-grade.
    """
    dur_s = max(0.05, float(duration_ms) / 1000.0)
    path.parent.mkdir(parents=True, exist_ok=True)
    proc = _run_ffmpeg(
        [
            ffmpeg_bin,
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"anoisesrc=d={dur_s:.3f}:c=brown:r={sample_rate}:a=0.00063",
            "-af",
            "lowpass=f=350,highpass=f=50",
            "-c:a",
            "libmp3lame",
            "-b:a",
            bitrate,
            "-ar",
            str(sample_rate),
            "-ac",
            "1",
            str(path),
        ],
        timeout=30,
    )
    if proc.returncode == 0 and path.is_file() and path.stat().st_size > 32:
        return True
    # Fallback to anullsrc if anoisesrc is unavailable in minimal ffmpeg builds
    proc2 = _run_ffmpeg(
        [
            ffmpeg_bin,
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=r={sample_rate}:cl=mono",
            "-t",
            f"{dur_s:.3f}",
            "-c:a",
            "libmp3lame",
            "-b:a",
            bitrate,
            "-ar",
            str(sample_rate),
            "-ac",
            "1",
            str(path),
        ],
        timeout=30,
    )
    return proc2.returncode == 0 and path.is_file()


def ensure_chapter_chime_mp3(
    cache_dir: Path,
    ffmpeg_bin: str,
    *,
    sample_rate: int = 24000,
    bitrate: str = "96k",
) -> Optional[Path]:
    """
    Pre-render & cache a warm 1.8s Fonos/Audible-style harmonic harp/bell chapter chime
    (C5 + G5 + D6 with smooth exponential decay) once on disk.
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    chime_path = cache_dir / f"_studio_chime_v1_{sample_rate}.mp3"
    if chime_path.is_file() and chime_path.stat().st_size > 256:
        return chime_path
    proc = _run_ffmpeg(
        [
            ffmpeg_bin,
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            (
                "aevalsrc='(1-exp(-80*t))*("
                "0.55*sin(2*PI*523.25*t)*exp(-2.4*t)+"
                "0.30*sin(2*PI*783.99*t)*exp(-3.0*t)+"
                "0.15*sin(2*PI*1174.66*t)*exp(-3.8*t))'"
                f":s={sample_rate}:d=1.8"
            ),
            "-af",
            "lowpass=f=3000,aecho=0.8:0.86:55|110:0.32|0.16,volume=-16dB,afade=t=out:st=1.35:d=0.45",
            "-c:a",
            "libmp3lame",
            "-b:a",
            bitrate,
            "-ar",
            str(sample_rate),
            "-ac",
            "1",
            str(chime_path),
        ],
        timeout=30,
    )
    if proc.returncode == 0 and chime_path.is_file() and chime_path.stat().st_size > 256:
        return chime_path
    return None


def transcode_segment_with_microfade(
    src: Path,
    dst: Path,
    ffmpeg_bin: str,
    *,
    sample_rate: int = 24000,
    bitrate: str = "96k",
    duration_sec: Optional[float] = None,
) -> bool:
    """
    Normalize a synthesized speech clip to uniform MP3 with a 15ms micro fade-in/out
    so chunk joins never click or pop.
    """
    af_parts = ["afade=t=in:st=0:d=0.015"]
    if duration_sec and duration_sec > 0.08:
        st = max(0.02, duration_sec - 0.015)
        af_parts.append(f"afade=t=out:st={st:.3f}:d=0.015")
    proc = _run_ffmpeg(
        [
            ffmpeg_bin,
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(src),
            "-vn",
            "-af",
            ",".join(af_parts),
            "-c:a",
            "libmp3lame",
            "-b:a",
            bitrate,
            "-ar",
            str(sample_rate),
            "-ac",
            "1",
            str(dst),
        ],
        timeout=120,
    )
    return proc.returncode == 0 and dst.is_file() and dst.stat().st_size > 64


def _parse_loudnorm_json(stderr_text: str) -> Optional[Dict[str, str]]:
    """Extract the JSON block printed by ffmpeg loudnorm=print_format=json."""
    matches = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", stderr_text, re.DOTALL)
    if not matches:
        return None
    try:
        data = json.loads(matches[-1])
        if all(k in data for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")):
            return {k: str(v) for k, v in data.items()}
    except Exception:
        return None
    return None


def master_chapter_audio(
    raw_audio: Path,
    out_mp3: Path,
    ffmpeg_bin: str,
    *,
    out_m4a: Optional[Path] = None,
    mode: str = "studio",
    sample_rate: int = 24000,
    mp3_bitrate: str = "96k",
    aac_bitrate: str = "64k",
) -> Tuple[bool, bool]:
    """
    Master a stitched chapter audio file to studio audiobook loudness (-18 LUFS / -3 dBTP)
    and output MP3 (+ optional AAC .m4a for <2s zero-re-encode M4B assembly!).

    Returns (mp3_ok, m4a_ok).
    """
    norm_mode = (mode or "studio").strip().lower()
    af_chain: Optional[str] = None

    if norm_mode == "studio":
        # Try 2-pass linear loudnorm (transparent, zero pumping); fall back to fast chain if measurement fails
        p1 = _run_ffmpeg(
            [
                ffmpeg_bin,
                "-nostdin",
                "-hide_banner",
                "-i",
                str(raw_audio),
                "-af",
                f"{VOICE_MASTER_PRE_CHAIN},loudnorm=I=-18:TP=-3.0:LRA=11:print_format=json",
                "-f",
                "null",
                "-",
            ],
            timeout=240,
        )
        metrics = _parse_loudnorm_json(p1.stderr.decode("utf-8", errors="ignore")) if p1.returncode == 0 else None
        if metrics and metrics.get("input_i") not in ("-inf", "inf", "nan"):
            af_chain = (
                f"{VOICE_MASTER_PRE_CHAIN},"
                f"loudnorm=I=-18:TP=-3.0:LRA=11:"
                f"measured_I={metrics['input_i']}:"
                f"measured_TP={metrics['input_tp']}:"
                f"measured_LRA={metrics['input_lra']}:"
                f"measured_thresh={metrics['input_thresh']}:"
                f"offset={metrics['target_offset']}:linear=true,"
                f"aresample={sample_rate}"
            )
        else:
            af_chain = VOICE_MASTER_FAST_CHAIN
    elif norm_mode == "fast":
        af_chain = VOICE_MASTER_FAST_CHAIN
    else:
        af_chain = None

    # Encode mastered MP3 (and if out_m4a requested, produce both in one pass or two quick passes)
    cmd_mp3: List[str] = [
        ffmpeg_bin,
        "-nostdin",
        "-loglevel",
        "warning",
        "-y",
        "-i",
        str(raw_audio),
    ]
    if af_chain:
        cmd_mp3.extend(["-af", af_chain])
    cmd_mp3.extend(
        [
            "-vn",
            "-c:a",
            "libmp3lame",
            "-b:a",
            mp3_bitrate,
            "-ar",
            str(sample_rate),
            "-ac",
            "1",
            str(out_mp3),
        ]
    )
    proc_mp3 = _run_ffmpeg(cmd_mp3, timeout=300)
    mp3_ok = proc_mp3.returncode == 0 and out_mp3.is_file() and out_mp3.stat().st_size > 128

    if not mp3_ok and af_chain:
        # Fallback without deesser/EQ if an older ffmpeg build lacks a filter
        logger.warning(
            "Studio filter chain failed, falling back to basic encode: %s",
            proc_mp3.stderr.decode("utf-8", errors="ignore")[:200],
        )
        proc_fb = _run_ffmpeg(
            [
                ffmpeg_bin,
                "-nostdin",
                "-loglevel",
                "warning",
                "-y",
                "-i",
                str(raw_audio),
                "-vn",
                "-c:a",
                "libmp3lame",
                "-b:a",
                mp3_bitrate,
                "-ar",
                str(sample_rate),
                "-ac",
                "1",
                str(out_mp3),
            ],
            timeout=300,
        )
        mp3_ok = proc_fb.returncode == 0 and out_mp3.is_file() and out_mp3.stat().st_size > 128

    m4a_ok = False
    if out_m4a is not None and mp3_ok:
        # Encode chapter .m4a directly from the already-mastered MP3 (fast, uniform AAC-LC for <2s M4B concat!)
        proc_m4a = _run_ffmpeg(
            [
                ffmpeg_bin,
                "-nostdin",
                "-loglevel",
                "warning",
                "-y",
                "-i",
                str(out_mp3),
                "-vn",
                "-threads",
                "0",
                "-c:a",
                "aac",
                "-aac_coder",
                "fast",
                "-b:a",
                aac_bitrate,
                "-ar",
                str(sample_rate),
                "-ac",
                "1",
                "-movflags",
                "+faststart",
                str(out_m4a),
            ],
            timeout=300,
        )
        m4a_ok = proc_m4a.returncode == 0 and out_m4a.is_file() and out_m4a.stat().st_size > 128

    return mp3_ok, m4a_ok
