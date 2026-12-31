"""3-tier Read-Along timestamp alignment, sync JSON manifests, and SRT/VTT subtitle export."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")


def _spoken_weight(text: str) -> float:
    """Estimate relative spoken duration weight for proportional sentence timing."""
    s = (text or "").strip()
    if not s:
        return 1.0
    chars = len(s)
    major_pauses = sum(s.count(ch) for ch in ".!?…") * 6.0
    minor_pauses = sum(s.count(ch) for ch in ",;:—–") * 3.0
    return max(1.0, float(chars) + major_pauses + minor_pauses)


def calibrate_sentence_cues(
    text: str,
    *,
    start_sec: float,
    duration_sec: float,
    paragraph_index: int,
    native_cues: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """
    Build zero-drift sentence cues anchored strictly to `[start_sec, start_sec + duration_sec]`.
    Uses Tier-1/Tier-2 `native_cues` when provided (rescaled cleanly to measured duration),
    or Tier-3 weighted sentence interpolation otherwise.
    """
    dur = max(0.05, float(duration_sec or 0.0))
    end_sec = start_sec + dur

    if native_cues:
        valid = [
            c for c in native_cues
            if isinstance(c, dict) and str(c.get("text") or "").strip()
        ]
        if valid:
            raw_end = max(
                float(c.get("end") or (float(c.get("start") or 0.0) + float(c.get("duration") or 0.0)))
                for c in valid
            )
            scale = (dur / raw_end) if raw_end > 0.05 else 1.0
            out: List[Dict[str, Any]] = []
            for c in valid:
                c_start = max(0.0, float(c.get("start") or 0.0)) * scale
                c_end = float(c.get("end") or (float(c.get("start") or 0.0) + float(c.get("duration") or 0.0))) * scale
                c_end = max(c_start + 0.05, min(dur, c_end))
                out.append(
                    {
                        "p_idx": paragraph_index,
                        "start": round(start_sec + c_start, 3),
                        "end": round(start_sec + c_end, 3),
                        "text": str(c["text"]).strip(),
                    }
                )
            if out:
                out[-1]["end"] = round(end_sec, 3)
                return out

    # Tier 3: Proportional weighted sentence interpolation anchored to exact measured clip duration
    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split((text or "").strip()) if s.strip()]
    if not sentences:
        return []
    weights = [_spoken_weight(s) for s in sentences]
    total_w = sum(weights) or 1.0
    cursor = start_sec
    cues: List[Dict[str, Any]] = []
    for idx, (sent, w) in enumerate(zip(sentences, weights)):
        seg_dur = dur * (w / total_w)
        c_end = end_sec if idx == len(sentences) - 1 else min(end_sec, cursor + seg_dur)
        cues.append(
            {
                "p_idx": paragraph_index,
                "start": round(cursor, 3),
                "end": round(max(cursor + 0.05, c_end), 3),
                "text": sent,
            }
        )
        cursor = c_end
    return cues


def build_chapter_sync_manifest(
    *,
    chapter_index: int,
    title: str,
    provider: str,
    voice: str,
    segments_timeline: List[Dict[str, Any]],
    total_duration_sec: float,
    timing_precision: str = "calibrated_sentence",
    segments_meta: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Assemble a lightweight Read-Along JSON manifest `{paragraphs, cues, segments}` for a chapter.
    `segments_timeline` items: {text, p_idx, is_title, start, duration, native_cues, seg_idx?}
    """
    para_map: Dict[int, Dict[str, Any]] = {}
    cues: List[Dict[str, Any]] = []

    for idx, item in enumerate(segments_timeline):
        txt = str(item.get("text") or "").strip()
        if not txt:
            continue
        p_idx = int(item.get("p_idx") or 0)
        is_title = bool(item.get("is_title"))
        if p_idx not in para_map:
            para_map[p_idx] = {"p_idx": p_idx, "is_title": is_title, "text": txt}
        else:
            para_map[p_idx]["text"] = f"{para_map[p_idx]['text']} {txt}"

        seg_cues = calibrate_sentence_cues(
            txt,
            start_sec=float(item.get("start") or 0.0),
            duration_sec=float(item.get("duration") or 0.0),
            paragraph_index=p_idx,
            native_cues=item.get("native_cues"),
        )
        has_seg_idx = "seg_idx" in item and item.get("seg_idx") is not None
        seg_idx_val = int(item.get("seg_idx", idx)) if has_seg_idx else None
        for c in seg_cues:
            c["id"] = len(cues)
            if seg_idx_val is not None:
                c["seg_idx"] = seg_idx_val
            cues.append(c)

    paragraphs = [para_map[k] for k in sorted(para_map.keys())]
    return {
        "version": 1,
        "chapter_index": int(chapter_index),
        "title": title,
        "duration_sec": round(float(total_duration_sec or 0.0), 2),
        "provider": provider,
        "voice": voice,
        "timing_precision": timing_precision,
        "paragraphs": paragraphs,
        "cues": cues,
        "segments": segments_meta or [],
    }


def write_sync_manifest(path: Path, manifest: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _format_ts(sec: float, *, vtt: bool = False) -> str:
    ms_total = max(0, int(round(float(sec) * 1000)))
    h = ms_total // 3_600_000
    m = (ms_total % 3_600_000) // 60_000
    s = (ms_total % 60_000) // 1000
    ms = ms_total % 1000
    sep = "." if vtt else ","
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def cues_to_srt(cues: List[Dict[str, Any]]) -> str:
    lines: List[str] = []
    for idx, c in enumerate(cues, start=1):
        start = _format_ts(float(c.get("start") or 0.0), vtt=False)
        end = _format_ts(float(c.get("end") or 0.0), vtt=False)
        txt = str(c.get("text") or "").strip()
        if not txt:
            continue
        lines.append(f"{idx}\n{start} --> {end}\n{txt}\n")
    return "\n".join(lines)


def cues_to_vtt(cues: List[Dict[str, Any]]) -> str:
    lines = ["WEBVTT", ""]
    for c in cues:
        start = _format_ts(float(c.get("start") or 0.0), vtt=True)
        end = _format_ts(float(c.get("end") or 0.0), vtt=True)
        txt = str(c.get("text") or "").strip()
        if not txt:
            continue
        lines.append(f"{start} --> {end}\n{txt}\n")
    return "\n".join(lines)
