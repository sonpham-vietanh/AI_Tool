"""Audiobook delivery helpers: luxury SVG covers, library catalog, and private Podcast RSS feeds."""
from __future__ import annotations

import email.utils
import hashlib
import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union
from xml.sax.saxutils import escape as _sax_escape

from .script_extractor import extract_book_cover

logger = logging.getLogger(__name__)

ITUNES_NS = "http://www.itunes.com/dtds/podcast-1.0.dtd"
ET.register_namespace("itunes", ITUNES_NS)

# Control chars disallowed in XML 1.0 (anything < 0x20 except \t, \n, \r)
_XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Warm-luxury Fonos-style editorial palettes
_COVER_PALETTES: Tuple[Dict[str, str], ...] = (
    {
        "name": "charcoal",
        "bg_top": "#24211E",
        "bg_bot": "#12100E",
        "glow": "#3E3326",
        "accent": "#D4AF37",
        "accent_soft": "#9C8138",
        "text": "#F7F1E6",
        "muted": "#CBBFA9",
    },
    {
        "name": "royal_navy",
        "bg_top": "#162A46",
        "bg_bot": "#0A1424",
        "glow": "#25426B",
        "accent": "#DFC178",
        "accent_soft": "#9B844B",
        "text": "#F5F2EA",
        "muted": "#BFC8D8",
    },
    {
        "name": "forest_emerald",
        "bg_top": "#143328",
        "bg_bot": "#091A14",
        "glow": "#204F3E",
        "accent": "#D8B66E",
        "accent_soft": "#947B46",
        "text": "#F4F1E8",
        "muted": "#BED2C7",
    },
    {
        "name": "burgundy_mahogany",
        "bg_top": "#3E1721",
        "bg_bot": "#1B090E",
        "glow": "#5E2433",
        "accent": "#E0BA74",
        "accent_soft": "#9E7E48",
        "text": "#F8F2E8",
        "muted": "#D8C2B8",
    },
    {
        "name": "espresso_brown",
        "bg_top": "#322219",
        "bg_bot": "#170F0B",
        "glow": "#4E3627",
        "accent": "#D9B16C",
        "accent_soft": "#9A7B48",
        "text": "#F7F0E6",
        "muted": "#D2C2B0",
    },
)

_AUDIO_OUTPUT_KEYS = frozenset(
    {"audiobook_mp3", "audiobook_m4b", "audiobook_zip", "mp3", "m4b", "chapters_zip", "stream_full"}
)
_AUDIO_EXTS = frozenset({".mp3", ".m4b", ".m4a", ".wav", ".ogg", ".zip"})


def _clean_xml_text(value: str) -> str:
    return _XML_ILLEGAL_RE.sub("", str(value or ""))


def _xml_escape(value: str) -> str:
    return _sax_escape(_clean_xml_text(value), {'"': "&quot;", "'": "&apos;"})


def _safe_job_id(job_id: Any) -> str:
    raw = Path(str(job_id or "book")).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", raw).strip(".")
    return cleaned or "book"


def _extract_author(job: Dict[str, Any]) -> str:
    meta = job.get("book_meta")
    if isinstance(meta, dict):
        author = meta.get("author")
        if isinstance(author, str) and author.strip():
            return author.strip()
        authors = meta.get("authors")
        if isinstance(authors, list):
            joined = ", ".join(str(a).strip() for a in authors if str(a or "").strip())
            if joined:
                return joined
        elif isinstance(authors, str) and authors.strip():
            return authors.strip()
    direct = job.get("author")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    return ""


def _wrap_lines(text: str, max_chars: int, max_lines: int) -> List[str]:
    """Word-wrap Vietnamese/Unicode titles cleanly without mid-word breaks unless necessary."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []
    words = cleaned.split(" ")
    lines: List[str] = []
    current = ""
    truncated = False

    for idx, word in enumerate(words):
        if len(word) > max_chars:
            # Break extraordinarily long single token cleanly
            if current:
                lines.append(current)
                current = ""
                if len(lines) >= max_lines:
                    truncated = True
                    break
            while len(word) > max_chars:
                lines.append(word[:max_chars])
                word = word[max_chars:]
                if len(lines) >= max_lines:
                    truncated = True
                    word = ""
                    break
            if truncated:
                break
            current = word
            continue

        candidate = f"{current} {word}".strip() if current else word
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                lines.append(current)
                if len(lines) >= max_lines:
                    truncated = True
                    current = ""
                    break
            current = word

    if current and len(lines) < max_lines:
        lines.append(current)
    elif current:
        truncated = True

    if truncated and lines:
        last = lines[-1].rstrip(" ,;:-–—")
        if len(last) >= max_chars:
            last = last[: max(1, max_chars - 1)].rstrip()
        if not last.endswith("…"):
            lines[-1] = f"{last}…"

    return lines


def generate_svg_cover(title: str, subtitle: str = "", seed: str = "") -> bytes:
    """
    Generate a crisp, warm-luxury Fonos-style 600x900 SVG book cover (UTF-8 bytes)
    with deterministic editorial color palette, subtle gold borders, and clean Vietnamese typography.
    """
    clean_title = _clean_xml_text(title).strip() or "Sách Nói"
    clean_sub = _clean_xml_text(subtitle).strip()
    palette_seed = (seed or clean_title or "book").encode("utf-8")
    digest = hashlib.sha256(palette_seed).digest()
    pal = _COVER_PALETTES[digest[0] % len(_COVER_PALETTES)]

    # Scale title typography gracefully to length
    t_len = len(clean_title)
    if t_len <= 20:
        title_size, max_chars, line_h = 52, 14, 66
    elif t_len <= 42:
        title_size, max_chars, line_h = 44, 17, 58
    elif t_len <= 72:
        title_size, max_chars, line_h = 37, 21, 50
    else:
        title_size, max_chars, line_h = 32, 25, 44

    title_lines = _wrap_lines(clean_title, max_chars=max_chars, max_lines=5) or ["Sách Nói"]
    sub_lines = _wrap_lines(clean_sub, max_chars=34, max_lines=2) if clean_sub else []

    # Center title block vertically in the editorial focal zone (y ~ 240..560)
    block_h = len(title_lines) * line_h
    title_start_y = int(round(400 - (block_h / 2) + (title_size * 0.72)))
    title_start_y = max(235, min(370, title_start_y))

    title_tspans = []
    for i, line in enumerate(title_lines):
        y = title_start_y + i * line_h
        title_tspans.append(
            f'    <text x="308" y="{y}" text-anchor="middle" '
            f'font-family="Georgia, \'Times New Roman\', \'Noto Serif\', serif" '
            f'font-size="{title_size}" font-weight="600" letter-spacing="0.4" '
            f'fill="{pal["text"]}">{_xml_escape(line)}</text>'
        )
    title_svg = "\n".join(title_tspans)

    divider_y = title_start_y + (len(title_lines) - 1) * line_h + 52
    divider_y = min(650, max(440, divider_y))

    sub_svg_parts: List[str] = []
    for i, sline in enumerate(sub_lines):
        sy = divider_y + 44 + i * 32
        sub_svg_parts.append(
            f'    <text x="308" y="{sy}" text-anchor="middle" '
            f'font-family="Georgia, \'Times New Roman\', \'Noto Serif\', serif" '
            f'font-style="italic" font-size="22" fill="{pal["muted"]}">{_xml_escape(sline)}</text>'
        )
    sub_svg = "\n".join(sub_svg_parts)

    svg = f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="600" height="900" viewBox="0 0 600 900" role="img" aria-label="{_xml_escape(clean_title)}">
  <defs>
    <linearGradient id="bgGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{pal['bg_top']}" />
      <stop offset="100%" stop-color="{pal['bg_bot']}" />
    </linearGradient>
    <radialGradient id="ambientGlow" cx="52%" cy="38%" r="58%">
      <stop offset="0%" stop-color="{pal['glow']}" stop-opacity="0.72" />
      <stop offset="100%" stop-color="{pal['bg_bot']}" stop-opacity="0" />
    </radialGradient>
    <linearGradient id="spineShade" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#000000" stop-opacity="0.46" />
      <stop offset="45%" stop-color="#000000" stop-opacity="0.16" />
      <stop offset="70%" stop-color="#FFFFFF" stop-opacity="0.06" />
      <stop offset="100%" stop-color="#000000" stop-opacity="0" />
    </linearGradient>
    <linearGradient id="goldLine" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{pal['accent']}" stop-opacity="0.15" />
      <stop offset="50%" stop-color="{pal['accent']}" stop-opacity="0.95" />
      <stop offset="100%" stop-color="{pal['accent']}" stop-opacity="0.15" />
    </linearGradient>
  </defs>

  <!-- Luxury hardcover base -->
  <rect width="600" height="900" fill="url(#bgGrad)" />
  <rect width="600" height="900" fill="url(#ambientGlow)" />
  <rect x="0" y="0" width="28" height="900" fill="url(#spineShade)" />

  <!-- Editorial double gold frame -->
  <rect x="34" y="34" width="532" height="832" rx="4" fill="none" stroke="{pal['accent']}" stroke-opacity="0.58" stroke-width="1.5" />
  <rect x="44" y="44" width="512" height="812" rx="2" fill="none" stroke="{pal['accent_soft']}" stroke-opacity="0.42" stroke-width="0.9" />

  <!-- Subtle gold corner ornaments -->
  <path d="M54 74 L54 54 L74 54" fill="none" stroke="{pal['accent']}" stroke-width="1.6" stroke-opacity="0.85" />
  <path d="M546 74 L546 54 L526 54" fill="none" stroke="{pal['accent']}" stroke-width="1.6" stroke-opacity="0.85" />
  <path d="M54 826 L54 846 L74 846" fill="none" stroke="{pal['accent']}" stroke-width="1.6" stroke-opacity="0.85" />
  <path d="M546 826 L546 846 L526 846" fill="none" stroke="{pal['accent']}" stroke-width="1.6" stroke-opacity="0.85" />

  <!-- Top editorial kicker -->
  <text x="308" y="114" text-anchor="middle" font-family="'Segoe UI', 'Helvetica Neue', Arial, sans-serif" font-size="13" font-weight="600" letter-spacing="4.2" fill="{pal['accent']}" fill-opacity="0.92">SÁCH NÓI · TÔI LUYỆN</text>
  <line x1="218" y1="134" x2="398" y2="134" stroke="url(#goldLine)" stroke-width="1.2" />

  <!-- Book Title -->
  <g>
{title_svg}
  </g>

  <!-- Gold center diamond divider -->
  <g>
    <line x1="168" y1="{divider_y}" x2="288" y2="{divider_y}" stroke="url(#goldLine)" stroke-width="1.2" />
    <polygon points="308,{divider_y - 6} 314,{divider_y} 308,{divider_y + 6} 302,{divider_y}" fill="{pal['accent']}" fill-opacity="0.9" />
    <line x1="328" y1="{divider_y}" x2="448" y2="{divider_y}" stroke="url(#goldLine)" stroke-width="1.2" />
  </g>

  <!-- Subtitle / Author -->
  <g>
{sub_svg}
  </g>

  <!-- Bottom acoustic emblem & imprint -->
  <g transform="translate(308, 774)" stroke="{pal['accent']}" stroke-linecap="round" opacity="0.82">
    <line x1="-26" y1="-4" x2="-26" y2="4" stroke-width="2" />
    <line x1="-18" y1="-10" x2="-18" y2="10" stroke-width="2" />
    <line x1="-10" y1="-6" x2="-10" y2="6" stroke-width="2" />
    <line x1="0" y1="-14" x2="0" y2="14" stroke-width="2.2" />
    <line x1="10" y1="-6" x2="10" y2="6" stroke-width="2" />
    <line x1="18" y1="-10" x2="18" y2="10" stroke-width="2" />
    <line x1="26" y1="-4" x2="26" y2="4" stroke-width="2" />
  </g>
  <text x="308" y="818" text-anchor="middle" font-family="'Segoe UI', 'Helvetica Neue', Arial, sans-serif" font-size="11.5" letter-spacing="3.2" fill="{pal['muted']}" fill-opacity="0.72">AUDIOBOOK EDITION</text>
</svg>
"""
    return svg.encode("utf-8")


def get_or_create_book_cover(job: Dict[str, Any], outputs_dir: Path) -> Tuple[bytes, str]:
    """
    Return `(cover_bytes, media_type)` for a book job:
      1. Reuse cached `outputs_dir/audiobooks/<safe_job_id>/cover.{jpg,png}`.
      2. Extract from `job['input_file_path']` or any translated `.epub`/`.pdf` in `job['output_files']`
         and cache it on disk.
      3. Fall back to a deterministic warm-luxury SVG cover.
    """
    outputs_root = Path(outputs_dir)
    safe_id = _safe_job_id(job.get("id"))
    cover_dir = outputs_root / "audiobooks" / safe_id

    for fname, mime in (("cover.jpg", "image/jpeg"), ("cover.png", "image/png")):
        cached = cover_dir / fname
        try:
            if cached.is_file() and cached.stat().st_size >= 128:
                return cached.read_bytes(), mime
        except OSError:
            continue

    candidates: List[Path] = []
    seen: set[str] = set()

    def _add_candidate(p: Path) -> None:
        key = str(p)
        if key not in seen:
            seen.add(key)
            candidates.append(p)

    in_path = job.get("input_file_path")
    if isinstance(in_path, str) and in_path.strip():
        p_in = Path(in_path.strip())
        if p_in.is_file():
            _add_candidate(p_in)

    out_files = job.get("output_files")
    if isinstance(out_files, dict):
        try:
            resolved_root = outputs_root.resolve()
        except OSError:
            resolved_root = outputs_root
        ordered_keys = ["primary", "mono", "bilingual"] + [
            k for k in out_files.keys() if k not in ("primary", "mono", "bilingual")
        ]
        for key in ordered_keys:
            fn = out_files.get(key)
            if not isinstance(fn, str) or not fn.strip():
                continue
            cand = outputs_root / Path(fn.strip()).name
            if cand.suffix.lower() not in (".epub", ".pdf"):
                continue
            try:
                cand_resolved = cand.resolve()
                if cand_resolved.parent == resolved_root and cand_resolved.is_file():
                    _add_candidate(cand_resolved)
            except OSError:
                continue

    for cand in candidates:
        extracted = extract_book_cover(str(cand))
        if extracted and extracted[0]:
            raw_bytes, ext = extracted
            ext_norm = "png" if str(ext).lower() == "png" else "jpg"
            mime = "image/png" if ext_norm == "png" else "image/jpeg"
            try:
                cover_dir.mkdir(parents=True, exist_ok=True)
                target = cover_dir / f"cover.{ext_norm}"
                tmp = target.with_suffix(f".{ext_norm}.tmp.{os.getpid()}")
                tmp.write_bytes(raw_bytes)
                os.replace(tmp, target)
            except OSError as exc:
                logger.debug("Could not cache extracted cover for %s: %s", safe_id, exc)
            return raw_bytes, mime

    title = str(job.get("title") or "Sách Nói").strip() or "Sách Nói"
    subtitle = _extract_author(job) or str(job.get("target_lang") or "").strip()
    return generate_svg_cover(title, subtitle, seed=safe_id), "image/svg+xml; charset=utf-8"


def _build_visual_attachments(job: Dict[str, Any], base: str) -> List[Dict[str, str]]:
    """Collect Fonos-style visual attachments (translated PDF / DOCX / EPUB / TXT / MD)."""
    attachments: List[Dict[str, str]] = []
    seen_urls: set[str] = set()
    outputs = job.get("outputs") if isinstance(job.get("outputs"), dict) else {}
    output_files = job.get("output_files") if isinstance(job.get("output_files"), dict) else {}

    # Merge outputs with fallback download URLs derived from output_files
    entries: List[Tuple[str, str]] = []
    preferred_order = ("primary", "mono", "bilingual", "docx")
    all_keys = list(preferred_order) + [
        k for k in list(outputs.keys()) + list(output_files.keys()) if k not in preferred_order
    ]
    seen_keys: set[str] = set()
    for key in all_keys:
        if key in seen_keys or key in _AUDIO_OUTPUT_KEYS:
            continue
        seen_keys.add(key)
        url = outputs.get(key)
        if not isinstance(url, str) or not url.strip():
            fn = output_files.get(key)
            if isinstance(fn, str) and fn.strip():
                url = f"/api/download/{Path(fn.strip()).name}"
            else:
                continue
        url = url.strip()
        ext = Path(url.split("?", 1)[0]).suffix.lower()
        if ext in _AUDIO_EXTS:
            continue
        entries.append((key, url))

    for key, raw_url in entries:
        full_url = f"{base}{raw_url}" if (base and raw_url.startswith("/")) else raw_url
        if full_url in seen_urls:
            continue
        seen_urls.add(full_url)

        ext = Path(raw_url.split("?", 1)[0]).suffix.lower().lstrip(".")
        kind = ext or key
        ext_upper = ext.upper() if ext else key.upper()

        if key == "docx" or kind == "docx":
            label = "Tài liệu Word (DOCX)"
        elif key == "bilingual":
            label = f"Bản Song ngữ ({ext_upper})"
        elif key == "mono":
            label = f"Bản dịch đơn ngữ ({ext_upper})"
        elif key == "primary":
            label = (
                f"Bản dịch Song ngữ ({ext_upper})"
                if job.get("bilingual")
                else f"Bản dịch ({ext_upper})"
            )
        else:
            label = f"Tài liệu đính kèm ({ext_upper})"

        attachments.append({"label": label, "kind": kind, "url": full_url})

    return attachments


def _iter_jobs(
    jobs: Union[Dict[str, Dict[str, Any]], List[Dict[str, Any]]]
) -> Iterable[Dict[str, Any]]:
    if isinstance(jobs, dict):
        for j in jobs.values():
            if isinstance(j, dict):
                yield j
    elif isinstance(jobs, list):
        for j in jobs:
            if isinstance(j, dict):
                yield j


def _is_chapter_ready(c: Any) -> bool:
    if not isinstance(c, dict):
        return False
    st = str(c.get("status") or "").strip().lower()
    if st == "ready":
        return True
    # Legacy v1 audiobook chapters had filename/url without an explicit 'status' field
    if not st and (c.get("filename") or c.get("stream_url") or c.get("url")):
        return True
    return False


def build_library_catalog(
    jobs: Union[Dict[str, Dict[str, Any]], List[Dict[str, Any]]],
    base_url: str = "",
) -> List[Dict[str, Any]]:
    """
    Build the Fonos-style Audiobook & Translated Book Library catalog.
    Includes completed jobs or any job with ready audiobook chapters, sorted with
    ready audiobooks first and newest `created_at` descending.
    """
    base = (base_url or "").rstrip("/")
    catalog: List[Dict[str, Any]] = []

    for job in _iter_jobs(jobs):
        job_id = str(job.get("id") or "").strip()
        if not job_id:
            continue
        ab = job.get("audiobook") if isinstance(job.get("audiobook"), dict) else {}
        raw_chapters = ab.get("chapters") if isinstance(ab.get("chapters"), list) else []
        ready_chapters = sorted(
            [c for c in raw_chapters if _is_chapter_ready(c)],
            key=lambda c: int(c.get("index") or 0),
        )

        is_completed = job.get("status") == "completed"
        if not is_completed and not ready_chapters:
            continue

        raw_ab_status = str(ab.get("status") or "").strip().lower()
        total_chapters = int(ab.get("total_chapters") or len(ready_chapters))
        if raw_ab_status in ("queued", "extracting", "synthesizing", "packaging"):
            ab_status = "synthesizing"
        elif ready_chapters:
            if raw_ab_status == "completed" or (
                raw_ab_status != "partial" and total_chapters > 0 and len(ready_chapters) >= total_chapters
            ):
                ab_status = "ready"
            else:
                ab_status = "partial"
        else:
            ab_status = "none"

        title = str(job.get("title") or "Untitled").strip() or "Untitled"
        fmt = str(job.get("format") or "").strip().lower()
        target_lang = str(job.get("target_lang") or job.get("target_lang_code") or "Tiếng Việt")
        try:
            created_at = float(job.get("created_at") or 0.0)
        except (TypeError, ValueError):
            created_at = 0.0

        chapters_out: List[Dict[str, Any]] = []
        for pos, c in enumerate(ready_chapters, start=1):
            c_idx = int(c.get("index") or pos)
            has_sync = bool(c.get("has_sync"))
            stream_url = (
                c.get("stream_url")
                or c.get("url")
                or f"/api/audio/{job_id}/chapter/{c_idx}"
            )
            sync_url = c.get("sync_url") or (
                f"/api/audio/{job_id}/chapter/{c_idx}/sync" if has_sync else None
            )
            chapters_out.append(
                {
                    "index": c_idx,
                    "title": str(c.get("title") or f"Chương {c_idx}"),
                    "duration_sec": round(float(c.get("duration_sec") or 0.0), 2),
                    "stream_url": stream_url,
                    "sync_url": sync_url,
                    "has_sync": has_sync,
                }
            )

        ab_outputs = ab.get("outputs") if isinstance(ab.get("outputs"), dict) else {}
        downloads = {
            k: v
            for k, v in ab_outputs.items()
            if k in ("mp3", "m4b", "chapters_zip", "stream_full") and v
        }

        catalog.append(
            {
                "id": job_id,
                "title": title,
                "author": _extract_author(job),
                "format": fmt,
                "target_lang": target_lang,
                "created_at": created_at,
                "cover_url": f"{base}/api/books/{job_id}/cover",
                "listen_url": f"{base}/listen/{job_id}",
                "rss_url": f"{base}/api/podcast/{job_id}/feed.xml",
                "has_audiobook": bool(ready_chapters),
                "audiobook_status": ab_status,
                "provider": str(ab.get("provider") or ""),
                "voice": str(ab.get("voice") or ""),
                "total_duration_sec": float(ab.get("total_duration_sec") or 0.0),
                "chapters_done": len(ready_chapters),
                "total_chapters": total_chapters,
                "chapters": chapters_out,
                "downloads": downloads,
                "attachments": _build_visual_attachments(job, base),
            }
        )

    catalog.sort(
        key=lambda item: (
            0 if item["has_audiobook"] else 1,
            0 if item["audiobook_status"] == "ready" else 1,
            -float(item["created_at"]),
        )
    )
    return catalog


def _format_itunes_duration(seconds: Any) -> str:
    try:
        total = max(0, int(round(float(seconds or 0.0))))
    except (TypeError, ValueError):
        total = 0
    hours = total // 3600
    minutes = (total % 3600) // 60
    secs = total % 60
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def build_podcast_rss_xml(
    jobs_list: List[Dict[str, Any]],
    outputs_dir: Path,
    base_url: str,
    *,
    feed_title: str = "Thư Viện Sách Nói — Tôi Luyện",
    feed_description: str = "Sách nói giáo dục & phát triển bản thân",
    single_book: bool = False,
) -> str:
    """
    Generate valid RSS 2.0 + iTunes Podcast XML for Apple Podcasts / Overcast / Pocket Casts.
    Uses `xml.etree.ElementTree` for guaranteed safe XML escaping.
    """
    outputs_root = Path(outputs_dir)
    base = (base_url or "").rstrip("/")
    itunes = lambda tag: f"{{{ITUNES_NS}}}{tag}"

    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")

    first_job = jobs_list[0] if jobs_list else None
    first_id = str(first_job.get("id") or "") if isinstance(first_job, dict) else ""

    if single_book and first_id:
        channel_link = f"{base}/listen/{first_id}" if base else f"/listen/{first_id}"
        channel_image = f"{base}/api/books/{first_id}/cover"
        author = _extract_author(first_job) or "Thư Viện Sách Nói — Tôi Luyện"
    else:
        channel_link = f"{base}/listen" if base else "/listen"
        channel_image = (
            f"{base}/api/books/{first_id}/cover"
            if first_id
            else f"{base}/api/books/default/cover"
        )
        author = "Thư Viện Sách Nói — Tôi Luyện"

    ET.SubElement(channel, "title").text = _clean_xml_text(feed_title)
    ET.SubElement(channel, "link").text = _clean_xml_text(channel_link)
    ET.SubElement(channel, "description").text = _clean_xml_text(feed_description)
    ET.SubElement(channel, "language").text = "vi"
    ET.SubElement(channel, itunes("author")).text = _clean_xml_text(author)
    ET.SubElement(channel, itunes("image"), {"href": _clean_xml_text(channel_image)})
    ET.SubElement(channel, itunes("explicit")).text = "false"

    now_ts = time.time()

    for job in jobs_list:
        if not isinstance(job, dict):
            continue
        job_id = str(job.get("id") or "").strip()
        if not job_id:
            continue
        safe_id = _safe_job_id(job_id)
        book_title = _clean_xml_text(str(job.get("title") or "Sách nói").strip() or "Sách nói")
        ab = job.get("audiobook") if isinstance(job.get("audiobook"), dict) else {}
        raw_chapters = ab.get("chapters") if isinstance(ab.get("chapters"), list) else []
        ready_chapters = sorted(
            [c for c in raw_chapters if _is_chapter_ready(c)],
            key=lambda c: int(c.get("index") or 0),
        )
        if not ready_chapters:
            continue

        try:
            job_created_ts = float(job.get("created_at") or now_ts)
        except (TypeError, ValueError):
            job_created_ts = now_ts

        chapters_dir = outputs_root / "audiobooks" / safe_id / "chapters"

        for pos, ch in enumerate(ready_chapters, start=1):
            ch_idx = int(ch.get("index") or pos)
            ch_title = _clean_xml_text(str(ch.get("title") or f"Chương {ch_idx}").strip())
            item_title = ch_title if single_book else f"{book_title} — {ch_title}"

            # Resolve exact chapter MP3 byte size when present on disk
            file_size = 0
            fname = ch.get("filename")
            if isinstance(fname, str) and fname.strip():
                ch_path = chapters_dir / Path(fname.strip()).name
                try:
                    if ch_path.is_file():
                        file_size = ch_path.stat().st_size
                except OSError:
                    file_size = 0

            try:
                pub_ts = float(ch.get("built_at") or (job_created_ts + ch_idx))
            except (TypeError, ValueError):
                pub_ts = job_created_ts + ch_idx

            item = ET.SubElement(channel, "item")
            ET.SubElement(item, "title").text = item_title
            ET.SubElement(item, "description").text = f"{book_title} — {ch_title}"
            ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = f"bth:{job_id}:ch:{ch_idx}"
            ET.SubElement(item, "pubDate").text = email.utils.formatdate(pub_ts, usegmt=True)
            ET.SubElement(item, itunes("duration")).text = _format_itunes_duration(
                ch.get("duration_sec")
            )
            ET.SubElement(
                item,
                "enclosure",
                {
                    "url": f"{base}/api/audio/{job_id}/chapter/{ch_idx}",
                    "length": str(file_size),
                    "type": "audio/mpeg",
                },
            )

    xml_body = ET.tostring(rss, encoding="unicode")
    return f'<?xml version="1.0" encoding="UTF-8"?>\n{xml_body}'
