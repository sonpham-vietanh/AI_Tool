"""Catch-Up AI Recap ("Nghe lại nhanh chỗ đang dở") for Flagship Audiobook OS."""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from .config import AudiobookConfig
from .narration_director import apply_pronunciation_dict, normalize_vietnamese_for_speech
from .tts_engines import synthesize_text

logger = logging.getLogger(__name__)

_MD_CLEAN_RE = re.compile(r"(?:^|\n)\s*(?:#{1,6}\s+|[-*•▪]\s+|\d+[.)]\s+)")
_MD_INLINE_RE = re.compile(r"[*_`~]+")
_SENT_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")


def _chapter_attr(ch: Any, attr: str, default: Any = "") -> Any:
    if isinstance(ch, dict):
        return ch.get(attr, default)
    return getattr(ch, attr, default)


def _chapter_text(ch: Any) -> str:
    txt = _chapter_attr(ch, "full_text", "")
    if txt:
        return str(txt).strip()
    paras = _chapter_attr(ch, "paragraphs", None) or []
    if isinstance(paras, list):
        return "\n\n".join(str(p).strip() for p in paras if str(p).strip())
    return ""


def _trim_tail_clean(text: str, limit: int) -> str:
    s = (text or "").strip()
    if len(s) <= limit:
        return s
    tail = s[-limit:]
    # Snap forward past a partial first word if possible
    sp = tail.find(" ")
    if 0 < sp < 40:
        tail = tail[sp + 1 :].strip()
    return tail


def _trim_head_clean(text: str, limit: int) -> str:
    s = (text or "").strip()
    if len(s) <= limit:
        return s
    head = s[:limit]
    # Prefer ending on a sentence boundary near the end, else word boundary
    last_punct = max(head.rfind("."), head.rfind("!"), head.rfind("?"), head.rfind("…"))
    if last_punct >= int(limit * 0.65):
        return head[: last_punct + 1].strip()
    sp = head.rfind(" ")
    if sp >= int(limit * 0.7):
        return head[:sp].strip()
    return head.strip()


def extract_recap_excerpt(
    chapters: List[Any],
    chapter_index: int,
    position_sec: float = 0.0,
    sync_manifest: Optional[Dict[str, Any]] = None,
    max_chars: int = 3200,
) -> Tuple[str, str]:
    """
    Extract the context the listener has heard up to `(chapter_index, position_sec)`:
    - Tail (~1000 chars) of the previous chapter when `chapter_index > 1`
    - Current chapter text up to `position_sec` using `sync_manifest["cues"]` when available,
      or a proportional prefix otherwise (minimum 900 chars).

    Returns `(chapter_title, excerpt_text[:max_chars])`.
    """
    if not chapters:
        return "", ""

    pos_sec = max(0.0, float(position_sec or 0.0))
    budget = max(200, int(max_chars or 3200))

    # Locate target chapter by ch.index, falling back to 1-based list position
    target_pos: Optional[int] = None
    for idx, ch in enumerate(chapters):
        ch_idx = _chapter_attr(ch, "index", None)
        if ch_idx is not None:
            try:
                if int(ch_idx) == int(chapter_index):
                    target_pos = idx
                    break
            except (TypeError, ValueError):
                pass

    if target_pos is None:
        if 1 <= int(chapter_index) <= len(chapters):
            target_pos = int(chapter_index) - 1
        elif int(chapter_index) < 1:
            target_pos = 0
        else:
            target_pos = len(chapters) - 1

    target_ch = chapters[target_pos]
    chapter_title = str(_chapter_attr(target_ch, "title", "") or f"Chương {chapter_index}").strip()
    cur_full = _chapter_text(target_ch)

    # Previous chapter tail (~1000 chars)
    prev_block = ""
    if int(chapter_index) > 1 and target_pos > 0:
        prev_ch = chapters[target_pos - 1]
        prev_title = str(_chapter_attr(prev_ch, "title", "") or f"Chương {int(chapter_index) - 1}").strip()
        prev_text = _chapter_text(prev_ch)
        if prev_text:
            prev_tail = _trim_tail_clean(prev_text, min(1000, max(300, budget // 3)))
            prev_block = f"[Cuối chương trước — {prev_title}]\n{prev_tail}"

    # Current chapter excerpt up to position_sec
    cur_excerpt = ""
    cues = sync_manifest.get("cues") if isinstance(sync_manifest, dict) else None
    if isinstance(cues, list) and cues:
        heard_texts: List[str] = []
        cutoff = pos_sec + 5.0
        for cue in cues:
            if not isinstance(cue, dict):
                continue
            try:
                c_start = float(cue.get("start") or 0.0)
            except (TypeError, ValueError):
                c_start = 0.0
            if c_start <= cutoff:
                t = str(cue.get("text") or "").strip()
                if t:
                    heard_texts.append(t)
        if heard_texts:
            cur_excerpt = " ".join(heard_texts)
        else:
            # Position is before first cue — take first few cues as opening context
            opening = [str(c.get("text") or "").strip() for c in cues[:6] if isinstance(c, dict)]
            cur_excerpt = " ".join(t for t in opening if t)

    if not cur_excerpt and cur_full:
        est_duration = 0.0
        if isinstance(sync_manifest, dict):
            for key in ("total_duration_sec", "duration_sec", "duration"):
                try:
                    val = float(sync_manifest.get(key) or 0.0)
                    if val > 0:
                        est_duration = val
                        break
                except (TypeError, ValueError):
                    pass
        if est_duration <= 0:
            # ~14 Vietnamese spoken characters per second
            est_duration = max(len(cur_full) / 14.0, 60.0)
        ratio = min(1.0, max(0.0, pos_sec / max(est_duration, 60.0)))
        take_chars = min(len(cur_full), max(900, int(round(len(cur_full) * ratio))))
        cur_excerpt = _trim_head_clean(cur_full, take_chars)

    # Combine within max_chars, prioritizing the most recent content around position_sec
    cur_header = f"[Chương hiện tại — {chapter_title}]\n" if cur_excerpt else ""
    if prev_block and cur_excerpt:
        sep = "\n\n"
        prev_budget = min(len(prev_block), max(240, budget // 3))
        if len(prev_block) > prev_budget:
            prev_block = _trim_tail_clean(prev_block, prev_budget)
        cur_budget = max(120, budget - len(prev_block) - len(sep) - len(cur_header))
        if len(cur_excerpt) > cur_budget:
            if cur_budget >= 600:
                lead = _trim_head_clean(cur_excerpt, 240)
                tail = _trim_tail_clean(cur_excerpt, cur_budget - len(lead) - 5)
                cur_excerpt = f"{lead} ... {tail}"
            else:
                cur_excerpt = _trim_tail_clean(cur_excerpt, cur_budget)
        combined = f"{prev_block}{sep}{cur_header}{cur_excerpt}"
    elif cur_excerpt:
        cur_budget = max(100, budget - len(cur_header))
        if len(cur_excerpt) > cur_budget:
            cur_excerpt = _trim_tail_clean(cur_excerpt, cur_budget)
        combined = f"{cur_header}{cur_excerpt}"
    else:
        combined = prev_block

    return chapter_title, combined[:budget].strip()


def _clean_recap_output(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    s = _MD_CLEAN_RE.sub(" ", s)
    s = _MD_INLINE_RE.sub("", s)
    s = re.sub(r"\[[^\]]{1,40}\]", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    if s and s[-1] not in ".!?…":
        s += "."
    return s


def _format_mmss(sec: float) -> str:
    total = max(0, int(round(float(sec or 0.0))))
    mins, rem = divmod(total, 60)
    return f"{mins:02d}:{rem:02d}"


def _build_extractive_recap(
    book_title: str,
    chapter_index: int,
    chapter_title: str,
    position_sec: float,
    excerpt: str,
) -> str:
    """Offline deterministic recap fallback so catch-up NEVER crashes without an LLM."""
    ch_label = chapter_title or f"Chương {chapter_index}"
    book_ref = f' trong cuốn "{book_title.strip()}"' if (book_title or "").strip() else ""
    lead = f"Lần trước bạn đang nghe đến {ch_label}{book_ref}"
    if position_sec >= 10:
        lead += f", tại phút {_format_mmss(position_sec)}"
    lead += "."

    # Strip section markers like [Chương hiện tại — ...]
    body = re.sub(r"\[[^\]]+\]\s*", "", excerpt or "").strip()
    body = _clean_recap_output(body)
    sentences = [s.strip() for s in _SENT_SPLIT_RE.split(body) if len(s.strip()) >= 20]

    picked: List[str] = []
    word_budget = 58
    used_words = 0
    # Prefer the most recent sentences so the listener immediately reconnects with where they paused
    candidates = sentences[-3:] if len(sentences) > 3 else sentences
    for sent in candidates:
        w = len(sent.split())
        if picked and used_words + w > word_budget:
            break
        picked.append(sent)
        used_words += w

    outro = "Bây giờ chúng ta cùng nghe tiếp nhé."
    if picked:
        return f"{lead} {' '.join(picked)} {outro}"
    return f"{lead} Hãy cùng quay lại mạch nội dung và nghe tiếp ngay bây giờ nhé."


async def generate_catchup_recap(
    llm_client: Any,
    book_title: str,
    chapters: List[Any],
    chapter_index: int,
    position_sec: float = 0.0,
    sync_manifest: Optional[Dict[str, Any]] = None,
    tts_config: Optional[AudiobookConfig] = None,
    tts_cache: Optional[Any] = None,
    speak: bool = True,
    fallback_openai_key: str = "",
    fallback_openai_base_url: str = "",
    fallback_gemini_key: str = "",
    fallback_gemini_base_url: str = "",
) -> Dict[str, Any]:
    """
    Generate a 60-90 word (~25-35s spoken) Vietnamese catch-up recap of what the listener
    has heard up to `(chapter_index, position_sec)`, and optionally synthesize audio via TTS.
    Never raises on LLM or TTS failure — falls back gracefully.
    """
    chapter_title, excerpt = extract_recap_excerpt(
        chapters,
        chapter_index,
        position_sec=position_sec,
        sync_manifest=sync_manifest,
    )

    sys_prompt = (
        "Bạn là người dẫn chuyện sách nói tiếng Việt trầm ấm, gần gũi và súc tích. "
        "Hãy tóm tắt ngắn gọn trong khoảng 60 đến 90 từ (khoảng 25–35 giây khi đọc thành tiếng) "
        "những nội dung chính mà người nghe đã nghe đến thời điểm tạm dừng. "
        "Bắt đầu tự nhiên bằng cụm từ 'Lần trước bạn đang nghe đến...'. "
        "Chỉ trả về một đoạn văn xuôi tiếng Việt mượt mà để đọc thành tiếng: "
        "KHÔNG dùng markdown, KHÔNG gạch đầu dòng, KHÔNG tiêu đề, KHÔNG ký hiệu đặc biệt."
    )
    user_prompt = (
        f"Tên sách: {book_title or 'Sách nói'}\n"
        f"Chương đang nghe: Chương {chapter_index} — {chapter_title}\n"
        f"Vị trí tạm dừng: {_format_mmss(position_sec)}\n\n"
        f"Trích đoạn nội dung người nghe đã nghe đến đây:\n{excerpt or '(Chưa có trích đoạn chi tiết)'}\n\n"
        "Hãy viết lời nhắc ngắn 60–90 từ để giúp người nghe nhớ lại mạch sách và sẵn sàng nghe tiếp."
    )

    recap_text = ""
    used_llm = False

    provider = str(getattr(getattr(llm_client, "config", None), "provider", "") or "").strip().lower()
    if llm_client is not None and provider != "google_free":
        try:
            raw_reply = ""
            if hasattr(llm_client, "_call_llm_with_rotation"):
                raw_reply = await llm_client._call_llm_with_rotation(sys_prompt, user_prompt)
            elif hasattr(llm_client, "translate_text"):
                raw_reply = await llm_client.translate_text(user_prompt, context=sys_prompt)
            cleaned = _clean_recap_output(str(raw_reply or ""))
            if len(cleaned) >= 20:
                recap_text = cleaned
                used_llm = True
        except Exception as exc:
            logger.warning("Catch-up recap LLM failed, using extractive fallback: %s", exc)

    if not recap_text:
        recap_text = _build_extractive_recap(
            book_title, chapter_index, chapter_title, position_sec, excerpt
        )

    audio_bytes: Optional[bytes] = None
    audio_ext = ""
    audio_error: Optional[str] = None

    if speak and tts_config is not None and recap_text:
        try:
            spoken = normalize_vietnamese_for_speech(
                recap_text,
                lang_code=tts_config.target_lang_code,
                strip_english_gloss=tts_config.strip_english_gloss,
            )
            if tts_config.pronunciation_dict:
                spoken = apply_pronunciation_dict(spoken, tts_config.pronunciation_dict)
            audio_bytes, audio_ext = await synthesize_text(
                spoken,
                tts_config,
                role="NARRATION",
                cache=tts_cache,
                fallback_openai_key=fallback_openai_key,
                fallback_openai_base_url=fallback_openai_base_url,
                fallback_gemini_key=fallback_gemini_key,
                fallback_gemini_base_url=fallback_gemini_base_url,
                max_retries=2,
            )
        except Exception as exc:
            logger.warning("Catch-up recap TTS synthesis failed: %s", exc)
            audio_bytes = None
            audio_ext = ""
            audio_error = str(exc)

    return {
        "recap_text": recap_text,
        "chapter_index": int(chapter_index),
        "chapter_title": chapter_title,
        "position_sec": round(max(0.0, float(position_sec or 0.0)), 2),
        "used_llm": used_llm,
        "audio_bytes": audio_bytes,
        "audio_ext": audio_ext,
        "audio_error": audio_error,
    }
