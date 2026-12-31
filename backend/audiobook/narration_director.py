"""Ear-first Vietnamese & multilingual audiobook narration script director and rhythm engine."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Dict, List, Literal, Optional, Tuple

SegmentKind = Literal[
    "CHAPTER_TITLE",
    "SUBHEADING",
    "NARRATION",
    "LIST_ITEM",
    "QUOTE",
    "DIALOGUE",
    "KEY_TAKEAWAY",
    "SCENE_BREAK",
]

PacingPreset = Literal["relaxed", "standard", "brisk"]
MoodPreset = Literal["storytelling", "educational", "focus", "bedtime"]


@dataclass
class NarrationSegment:
    kind: SegmentKind
    text: str
    paragraph_index: int
    pause_before_ms: int = 0
    pause_after_ms: int = 620
    is_paragraph_end: bool = False
    is_title: bool = False
    spoken_text: str = ""


# Industry-standard ACX / Audible pause cadence (ms) tuned for Vietnamese audiobooks
BASE_PAUSES_MS: Dict[str, int] = {
    "CHAPTER_HEAD": 700,
    "CHAPTER_TITLE": 1750,
    "SUBHEADING_PRE": 1150,
    "SUBHEADING": 850,
    "SENTENCE": 520,
    "PARAGRAPH": 1050,
    "LIST_ITEM": 680,
    "QUOTE_PRE": 800,
    "QUOTE": 950,
    "DIALOGUE_PRE": 380,
    "DIALOGUE": 620,
    "KEY_TAKEAWAY": 920,
    "SCENE_BREAK": 2200,
    "CHAPTER_TAIL": 2600,
}

PACING_SCALE: Dict[str, float] = {
    "relaxed": 1.25,
    "standard": 1.0,
    "brisk": 0.72,
}

# Bounded narration style presets — keeps voice identity rock-solid across long books
MOOD_STYLE_PRESETS: Dict[str, Dict[str, Any]] = {
    "storytelling": {
        "label": "Trầm ấm · Kể chuyện (Khuyên dùng)",
        "gemini_base": "warm, calm, expressive Vietnamese audiobook narrator with natural storytelling cadence and gentle emphasis",
        "openai_base": (
            "Professional Vietnamese audiobook narrator. Warm, calm, expressive storytelling cadence, "
            "clear articulation, gentle emphasis on key phrases, consistent volume, unhurried breath pauses."
        ),
        "edge_rate_delta": -6,
        "edge_pitch": "-1Hz",
        "vbee_emphasis": 1.2,
        "elevenlabs_stability": 0.45,
        "elevenlabs_style": 0.35,
    },
    "educational": {
        "label": "Sư phạm · Rõ ràng, mạch lạc",
        "gemini_base": "clear, warm, composed Vietnamese educational audiobook narrator with crisp articulation and thoughtful pauses",
        "openai_base": (
            "Professional Vietnamese educational audiobook narrator. Crisp, clear articulation, "
            "warm instructional tone, measured steady pace, clear separation between concepts."
        ),
        "edge_rate_delta": -4,
        "edge_pitch": "+0Hz",
        "vbee_emphasis": 1.15,
        "elevenlabs_stability": 0.55,
        "elevenlabs_style": 0.25,
    },
    "focus": {
        "label": "Tập trung sâu · Điềm tĩnh",
        "gemini_base": "steady, neutral, composed Vietnamese narrator with smooth even pacing for deep study and focus",
        "openai_base": (
            "Composed Vietnamese non-fiction narrator. Smooth, steady, low-fatigue delivery, "
            "even volume, crisp clarity without theatrical spikes."
        ),
        "edge_rate_delta": 0,
        "edge_pitch": "+0Hz",
        "vbee_emphasis": 1.0,
        "elevenlabs_stability": 0.65,
        "elevenlabs_style": 0.15,
    },
    "bedtime": {
        "label": "Thư giãn · Đọc trước khi ngủ",
        "gemini_base": "soft, soothing, unhurried, gentle Vietnamese bedtime audiobook narrator with relaxed breathing pauses",
        "openai_base": (
            "Soothing, gentle Vietnamese audiobook narrator. Soft warm tone, unhurried slow cadence, "
            "relaxed pauses, comforting and serene delivery."
        ),
        "edge_rate_delta": -12,
        "edge_pitch": "-2Hz",
        "vbee_emphasis": 1.05,
        "elevenlabs_stability": 0.60,
        "elevenlabs_style": 0.20,
    },
}

ROLE_STYLE_DELTAS: Dict[str, Dict[str, Any]] = {
    "CHAPTER_TITLE": {
        "gemini": "calm, clear, authoritative, slightly slower",
        "openai": " Announce this chapter title clearly and unhurriedly.",
        "edge_rate_extra": -6,
        "edge_pitch_extra": -1,
    },
    "SUBHEADING": {
        "gemini": "clear, warm, unhurried section heading",
        "openai": " Read this section heading with composed clarity.",
        "edge_rate_extra": -4,
        "edge_pitch_extra": 0,
    },
    "NARRATION": {
        "gemini": "",  # Keep empty to avoid voice drift on long prose
        "openai": "",
        "edge_rate_extra": 0,
        "edge_pitch_extra": 0,
    },
    "LIST_ITEM": {
        "gemini": "clear, structured, steady pace",
        "openai": " Articulate this list point cleanly at a steady pace.",
        "edge_rate_extra": -2,
        "edge_pitch_extra": 0,
    },
    "QUOTE": {
        "gemini": "reflective, warm, intimate quoted passage",
        "openai": " Read this quoted passage with subtle reflective warmth.",
        "edge_rate_extra": -4,
        "edge_pitch_extra": -1,
    },
    "DIALOGUE": {
        "gemini": "natural, lively conversational dialogue with subtle character warmth",
        "openai": " Read this dialogue naturally with lively conversational inflection.",
        "edge_rate_extra": 0,
        "edge_pitch_extra": 1,
    },
    "KEY_TAKEAWAY": {
        "gemini": "thoughtful, deliberate, slightly slower with quiet emphasis",
        "openai": " Deliver this key insight slightly slower with quiet emphasis.",
        "edge_rate_extra": -5,
        "edge_pitch_extra": 0,
    },
}

# ------------------------------------------------------------------ Deterministic Vietnamese TN
_ROMAN_MAP: Dict[str, str] = {
    "I": "một",
    "II": "hai",
    "III": "ba",
    "IV": "bốn",
    "V": "năm",
    "VI": "sáu",
    "VII": "bảy",
    "VIII": "tám",
    "IX": "chín",
    "X": "mười",
    "XI": "mười một",
    "XII": "mười hai",
    "XIII": "mười ba",
    "XIV": "mười bốn",
    "XV": "mười lăm",
    "XVI": "mười sáu",
    "XVII": "mười bảy",
    "XVIII": "mười tám",
    "XIX": "mười chín",
    "XX": "hai mươi",
    "XXI": "hai mươi mốt",
}

_ROMAN_CONTEXT_RE = re.compile(
    r"\b(Chương|Phần|Mục|Bài|Tập|Quyển|Thế\s+kỷ|Thế\s+chiến|Giai\s+đoạn|Cấp\s+độ|Mức|Loại|Nhóm|Vua|Giáo\s+hoàng)\s+"
    r"(XXI|XX|XIX|XVIII|XVII|XVI|XV|XIV|XIII|XII|XI|IX|VIII|VII|VI|IV|X|V|III|II|I)\b",
    re.IGNORECASE,
)

_VI_ABBREV_RULES: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"\bTP\.?\s*HCM\b", re.IGNORECASE), "Thành phố Hồ Chí Minh"),
    (re.compile(r"\bTP\.\s*", re.IGNORECASE), "Thành phố "),
    (re.compile(r"\bPGS\.?\s*TS\.?\s*", re.IGNORECASE), "Phó giáo sư Tiến sĩ "),
    (re.compile(r"\bGS\.?\s*TS\.?\s*", re.IGNORECASE), "Giáo sư Tiến sĩ "),
    (re.compile(r"\bThS\.\s*"), "Thạc sĩ "),
    (re.compile(r"\bTS\.\s*"), "Tiến sĩ "),
    (re.compile(r"\bPGS\.\s*"), "Phó giáo sư "),
    (re.compile(r"\bGS\.\s*"), "Giáo sư "),
    (re.compile(r"\bĐH\s+"), "Đại học "),
    (re.compile(r"\bTHPT\b"), "trung học phổ thông"),
    (re.compile(r"\bTHCS\b"), "trung học cơ sở"),
    (re.compile(r"\bVD\s*:\s*", re.IGNORECASE), "Ví dụ: "),
    (re.compile(r"\bvd\.\s*", re.IGNORECASE), "ví dụ "),
    (re.compile(r"\bv\.v\.?", re.IGNORECASE), "vân vân"),
    (re.compile(r"\btr\.\s*(\d+)", re.IGNORECASE), r"trang \1"),
    (re.compile(r"\bSTT\b"), "số thứ tự"),
    (re.compile(r"\s*&\s*"), " và "),
]

_TIME_H_RE = re.compile(r"\b(\d{1,2})h(\d{2})\b", re.IGNORECASE)
_TIME_H0_RE = re.compile(r"\b(\d{1,2})h\b", re.IGNORECASE)
_DATE_RE = re.compile(r"\b([0-3]?\d)[/\-]([01]?\d)[/\-]((?:19|20)\d{2})\b")
_PCT_RANGE_RE = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*[-–—]\s*(\d+(?:[.,]\d+)?)\s*%")
_YEAR_RANGE_RE = re.compile(r"\b((?:19|20)\d{2})\s*[-–—]\s*((?:19|20)\d{2})\b")
_VND_RE = re.compile(r"\b(\d{1,3}(?:[.,]\d{3})+|\d+)\s*(?:đ|VNĐ|VND)\b", re.IGNORECASE)
_USD_RE = re.compile(r"\$\s*(\d+(?:[.,]\d+)?)")
_FOOTNOTE_BRACKET_RE = re.compile(r"(?<=\S)\s*\[\d{1,3}\]")
# Redundant parenthetical English glosses inside Vietnamese translation, e.g. "(active learning)"
_ENGLISH_GLOSS_PAREN_RE = re.compile(
    r"\s*\([A-Za-z][A-Za-z0-9\s\-/&',.]{1,55}\)"
)
_SCENE_BREAK_RE = re.compile(r"^\s*(?:\*\s*\*\s*\*|---\s*$|—\s*—\s*—|#\s*#\s*#)\s*$")
_QUOTE_WRAP_RE = re.compile(r'^[""«“].+[""»”]$')
_DIALOGUE_DASH_RE = re.compile(r'^(?:[—–]\s+\S|-\s*[“"«])')
_DIALOGUE_SPEAKER_RE = re.compile(r'^[A-ZĐÀ-ÝĂÂÊÔƠƯẠ-Ỹ][\w\s.]{0,28}:\s*[“"«]', re.UNICODE)
_DIALOGUE_CONVERSATIONAL_QUOTE_RE = re.compile(r'^[“"«].+[?!][”"»]$')
_SUBHEADING_PREFIX_RE = re.compile(r"^(?:\d+(?:\.\d+){1,3})\s+\S")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")


def _is_acronym_term(term: str) -> bool:
    """Short all-caps alphabetic acronyms (2-6 letters) are matched case-sensitively so 'AI' never hits Vietnamese 'ai'."""
    return 2 <= len(term) <= 6 and term.isalpha() and term.isupper()


def normalize_pronunciation_dict(
    entries: Optional[List[Dict[str, str]]],
) -> List[Dict[str, str]]:
    """Normalize pronunciation override entries accepting term/spoken or src/dst keys."""
    if not entries or not isinstance(entries, list):
        return []
    seen: Dict[str, int] = {}
    out: List[Dict[str, str]] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        term = str(item.get("term") if item.get("term") is not None else item.get("src") or "").strip()
        spoken = str(item.get("spoken") if item.get("spoken") is not None else item.get("dst") or "").strip()
        if not term or not spoken:
            continue
        term = unicodedata.normalize("NFC", term)
        spoken = unicodedata.normalize("NFC", spoken)
        entry = {"term": term, "spoken": spoken}
        if term in seen:
            out[seen[term]] = entry
        else:
            seen[term] = len(out)
            out.append(entry)
    return out


def apply_pronunciation_dict(
    text: str,
    entries: Optional[List[Dict[str, str]]],
) -> str:
    """
    Single-pass longest-first pronunciation substitution so replacements never cascade.
    - Word-boundary safe `(?<!\\w)...(?!\\w)` when term starts/ends with alphanumeric.
    - Short all-caps acronyms (2-6 uppercase letters, e.g. AI, PBC, TPOT) are matched case-sensitively.
    - Regular terms are matched case-insensitively.
    """
    if not text:
        return ""
    norm_entries = normalize_pronunciation_dict(entries)
    if not norm_entries:
        return text

    src = unicodedata.normalize("NFC", text)
    ordered = sorted(norm_entries, key=lambda e: len(e["term"]), reverse=True)

    exact_map: Dict[str, str] = {}
    lower_map: Dict[str, str] = {}
    patterns: List[str] = []

    for entry in ordered:
        term = entry["term"]
        spoken = entry["spoken"]
        escaped = re.escape(term)
        prefix = r"(?<!\w)" if term[0].isalnum() else ""
        suffix = r"(?!\w)" if term[-1].isalnum() else ""
        if _is_acronym_term(term):
            exact_map[term] = spoken
            patterns.append(f"{prefix}(?:{escaped}){suffix}")
        else:
            lower_map[term.lower()] = spoken
            patterns.append(f"{prefix}(?i:{escaped}){suffix}")

    if not patterns:
        return src

    combined = re.compile("|".join(patterns), re.UNICODE)

    def _replace(m: re.Match) -> str:
        matched = m.group(0)
        if matched in exact_map:
            return exact_map[matched]
        return lower_map.get(matched.lower(), matched)

    return combined.sub(_replace, src)


def normalize_vietnamese_for_speech(
    text: str,
    *,
    lang_code: str = "vi",
    strip_english_gloss: bool = False,
) -> str:
    """Deterministic ear-first normalization so Vietnamese TTS pronounces text naturally."""
    if not text:
        return ""
    s = unicodedata.normalize("NFC", text)
    s = s.replace("\u00ad", "").replace("\u200b", "").replace("\ufeff", "").replace("\xa0", " ")
    s = _FOOTNOTE_BRACKET_RE.sub("", s)

    if strip_english_gloss and lang_code.lower().startswith("vi"):
        # Remove redundant English glosses in parentheses while keeping normal Vietnamese parens
        def _maybe_strip_en(m: re.Match) -> str:
            inner = m.group(0).strip(" ()")
            # Keep short acronyms like (AI), (IQ), (STEM) if <= 5 uppercase chars? Usually safe to drop glosses >= 2 words
            if " " in inner or len(inner) >= 6:
                return ""
            return m.group(0)

        s = _ENGLISH_GLOSS_PAREN_RE.sub(_maybe_strip_en, s)

    if lang_code.lower().startswith("vi"):
        # Contextual Roman numerals
        s = _ROMAN_CONTEXT_RE.sub(
            lambda m: f"{m.group(1)} {_ROMAN_MAP.get(m.group(2).upper(), m.group(2))}",
            s,
        )
        # Dates: 25/12/2026 -> ngày 25 tháng 12 năm 2026
        def _fmt_date(m: re.Match) -> str:
            d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
            if 1 <= d <= 31 and 1 <= mo <= 12:
                return f"ngày {d} tháng {mo} năm {y}"
            return m.group(0)

        s = _DATE_RE.sub(_fmt_date, s)
        # Times: 15h30 -> 15 giờ 30 phút
        s = _TIME_H_RE.sub(r"\1 giờ \2 phút", s)
        s = _TIME_H0_RE.sub(r"\1 giờ", s)
        # Ranges: 10-15% -> từ 10 đến 15 phần trăm; 2020-2025 -> từ năm 2020 đến năm 2025
        s = _PCT_RANGE_RE.sub(r"từ \1 đến \2 phần trăm", s)
        s = _YEAR_RANGE_RE.sub(r"từ năm \1 đến năm \2", s)
        # Currency
        s = _VND_RE.sub(r"\1 đồng", s)
        s = _USD_RE.sub(r"\1 đô la Mỹ", s)
        # Abbreviations
        for pat, repl in _VI_ABBREV_RULES:
            s = pat.sub(repl, s)

    # Smooth punctuation for breathing pauses (avoid raw slashes / double dashes)
    s = re.sub(r"\s*[–—]\s*", " — ", s)
    s = re.sub(r"(?<=[^\W\d_])\s*/\s*(?=[^\W\d_])", ", ", s, flags=re.UNICODE)
    s = re.sub(r"\s+([,.;:!?])", r"\1", s)
    s = re.sub(r"([,;:])(?=\S)", r"\1 ", s)
    s = re.sub(r"\.{4,}", "…", s)
    s = re.sub(r"\s+", " ", s).strip()

    # Ensure terminal punctuation so TTS drops pitch naturally at the end of a segment
    if s and s[-1] not in ".!?…:;":
        s = s + "."
    return s


def split_into_breath_groups(text: str, max_words: int = 34) -> List[str]:
    """
    Break long translated Vietnamese prose into natural breath groups (1–2 sentences,
    <= ~34 words) so neural TTS never rushes through 70-word translationese walls.
    """
    s = (text or "").strip()
    if not s:
        return []
    sentences = [x.strip() for x in _SENTENCE_SPLIT_RE.split(s) if x.strip()]
    out: List[str] = []

    for sent in sentences:
        words = sent.split()
        if len(words) <= max_words:
            out.append(sent)
            continue
        # Split overly long sentence at strong clause boundaries (;  —  :  or comma near midpoint)
        clause_parts = re.split(r"(?<=[;:])\s+|\s+—\s+", sent)
        for part in clause_parts:
            part = part.strip()
            if not part:
                continue
            p_words = part.split()
            if len(p_words) <= max_words:
                if part[-1] not in ".!?…:;":
                    part += "."
                out.append(part)
                continue
            # Split at commas cleanly
            sub_clauses = [c.strip() for c in part.split(",") if c.strip()]
            buf: List[str] = []
            buf_words = 0
            for sc in sub_clauses:
                sc_w = len(sc.split())
                if buf and buf_words + sc_w > max_words:
                    piece = ", ".join(buf).strip()
                    if piece and piece[-1] not in ".!?…":
                        piece += "."
                    out.append(piece)
                    buf = [sc]
                    buf_words = sc_w
                else:
                    buf.append(sc)
                    buf_words += sc_w
            if buf:
                piece = ", ".join(buf).strip()
                if piece and piece[-1] not in ".!?…":
                    piece += "."
                out.append(piece)

    return [x for x in out if x]


def classify_paragraph_kind(
    text: str,
    *,
    is_bullet: bool = False,
) -> SegmentKind:
    s = (text or "").strip()
    if not s or _SCENE_BREAK_RE.match(s):
        return "SCENE_BREAK"
    if _DIALOGUE_DASH_RE.match(s) or _DIALOGUE_SPEAKER_RE.match(s):
        return "DIALOGUE"
    if is_bullet:
        return "LIST_ITEM"
    if _DIALOGUE_CONVERSATIONAL_QUOTE_RE.match(s) and len(s) <= 140:
        return "DIALOGUE"
    if _QUOTE_WRAP_RE.match(s) and len(s) >= 24:
        return "QUOTE"
    # Short standalone numbered or uppercase subheading
    if len(s) <= 95 and not s.endswith((".", "?", "!")) and (
        _SUBHEADING_PREFIX_RE.match(s) or s.isupper()
    ):
        return "SUBHEADING"
    return "NARRATION"


def compute_pause_ms(
    kind: SegmentKind,
    *,
    text: str = "",
    is_paragraph_end: bool = False,
    pacing: str = "standard",
) -> int:
    """Compute ACX-calibrated pause duration in ms scaled by pacing preset."""
    scale = PACING_SCALE.get((pacing or "standard").lower(), 1.0)
    if kind == "NARRATION":
        if is_paragraph_end:
            base = BASE_PAUSES_MS["PARAGRAPH"]
        else:
            words = len((text or "").split())
            # Slightly longer breath after denser sentences (460..760 ms)
            base = min(760, max(460, 440 + words * 10))
    else:
        base = BASE_PAUSES_MS.get(kind, BASE_PAUSES_MS["SENTENCE"])
    return max(180, int(round(base * scale)))


def build_chapter_narration_segments(
    title: str,
    paragraphs: List[str],
    *,
    lang_code: str = "vi",
    pacing: str = "standard",
    announce_chapters: bool = True,
    strip_english_gloss: bool = False,
    max_words_per_beat: int = 34,
    pronunciation_dict: Optional[List[Dict[str, str]]] = None,
) -> List[NarrationSegment]:
    """
    Convert a chapter's title + paragraphs into typed, breath-paced NarrationSegments.
    Every paragraph end and heading carries an explicit pause duration so audio never
    sounds breathless ("đọc liên thanh muốn tắt thở").
    """
    segments: List[NarrationSegment] = []
    scale = PACING_SCALE.get((pacing or "standard").lower(), 1.0)
    pron_entries = normalize_pronunciation_dict(pronunciation_dict)

    def _spoken_for(display_text: str) -> str:
        if not display_text:
            return ""
        return apply_pronunciation_dict(display_text, pron_entries) if pron_entries else display_text

    if announce_chapters and (title or "").strip():
        spoken_title = normalize_vietnamese_for_speech(
            title, lang_code=lang_code, strip_english_gloss=strip_english_gloss
        )
        if spoken_title:
            segments.append(
                NarrationSegment(
                    kind="CHAPTER_TITLE",
                    text=spoken_title,
                    paragraph_index=0,
                    pause_before_ms=0,
                    pause_after_ms=compute_pause_ms("CHAPTER_TITLE", pacing=pacing),
                    is_paragraph_end=True,
                    is_title=True,
                    spoken_text=_spoken_for(spoken_title),
                )
            )

    p_offset = 1 if segments else 0
    for idx, raw_para in enumerate(paragraphs):
        raw = (raw_para or "").strip()
        if not raw:
            continue
        p_idx = idx + p_offset

        if _SCENE_BREAK_RE.match(raw):
            segments.append(
                NarrationSegment(
                    kind="SCENE_BREAK",
                    text="",
                    paragraph_index=p_idx,
                    pause_before_ms=0,
                    pause_after_ms=int(round(BASE_PAUSES_MS["SCENE_BREAK"] * scale)),
                    is_paragraph_end=True,
                    spoken_text="",
                )
            )
            continue

        is_bullet = (
            not _DIALOGUE_DASH_RE.match(raw)
            and bool(re.match(r"^\s*(?:[•▪●◦◆◇■□▸▹►▻\-*+]|(?:\d{1,2}[.)]))\s+", raw))
        )
        kind = classify_paragraph_kind(raw, is_bullet=is_bullet)
        norm = normalize_vietnamese_for_speech(
            raw, lang_code=lang_code, strip_english_gloss=strip_english_gloss
        )
        if not norm:
            continue

        pause_before = 0
        if kind == "SUBHEADING":
            pause_before = int(round(BASE_PAUSES_MS["SUBHEADING_PRE"] * scale))
        elif kind == "QUOTE":
            pause_before = int(round(BASE_PAUSES_MS["QUOTE_PRE"] * scale))
        elif kind == "DIALOGUE":
            pause_before = int(round(BASE_PAUSES_MS["DIALOGUE_PRE"] * scale))

        if kind in ("SUBHEADING", "LIST_ITEM"):
            beats = [norm] if len(norm.split()) <= max_words_per_beat + 12 else split_into_breath_groups(norm, max_words=max_words_per_beat)
        else:
            beats = split_into_breath_groups(norm, max_words=max_words_per_beat)

        for b_i, beat in enumerate(beats):
            is_last = b_i == len(beats) - 1
            segments.append(
                NarrationSegment(
                    kind=kind,
                    text=beat,
                    paragraph_index=p_idx,
                    pause_before_ms=pause_before if b_i == 0 else 0,
                    pause_after_ms=compute_pause_ms(
                        kind,
                        text=beat,
                        is_paragraph_end=is_last,
                        pacing=pacing,
                    ),
                    is_paragraph_end=is_last,
                    is_title=(kind == "SUBHEADING"),
                    spoken_text=_spoken_for(beat),
                )
            )

    return segments


def pack_narration_beats(
    segments: List[NarrationSegment],
    *,
    max_chars: int = 420,
) -> List[NarrationSegment]:
    """
    Pack adjacent short NARRATION beats inside the *same* paragraph up to `max_chars`
    to minimize API calls while NEVER crossing paragraph boundaries, headings, quotes,
    or list items — preserving natural paragraph pauses and Read-Along accuracy!
    """
    if not segments:
        return []
    packed: List[NarrationSegment] = []
    for seg in segments:
        if (
            packed
            and seg.kind == "NARRATION"
            and packed[-1].kind == "NARRATION"
            and seg.paragraph_index == packed[-1].paragraph_index
            and seg.pause_before_ms == 0
            and not packed[-1].is_paragraph_end
            and len(packed[-1].text) + len(seg.text) + 1 <= max_chars
        ):
            prev_spoken = packed[-1].spoken_text or packed[-1].text
            cur_spoken = seg.spoken_text or seg.text
            has_spoken = bool(packed[-1].spoken_text or seg.spoken_text)
            packed[-1].text = f"{packed[-1].text} {seg.text}"
            if has_spoken:
                packed[-1].spoken_text = f"{prev_spoken} {cur_spoken}"
            packed[-1].pause_after_ms = seg.pause_after_ms
            packed[-1].is_paragraph_end = seg.is_paragraph_end
        else:
            packed.append(
                NarrationSegment(
                    kind=seg.kind,
                    text=seg.text,
                    paragraph_index=seg.paragraph_index,
                    pause_before_ms=seg.pause_before_ms,
                    pause_after_ms=seg.pause_after_ms,
                    is_paragraph_end=seg.is_paragraph_end,
                    is_title=seg.is_title,
                    spoken_text=seg.spoken_text,
                )
            )
    return packed


def resolve_style_for_role(mood: str, role: SegmentKind) -> Dict[str, Any]:
    """Return provider-ready style/prosody parameters for a (mood, segment_role) pair."""
    m = MOOD_STYLE_PRESETS.get((mood or "storytelling").lower(), MOOD_STYLE_PRESETS["storytelling"])
    r = ROLE_STYLE_DELTAS.get(role, ROLE_STYLE_DELTAS["NARRATION"])
    gemini_style = r["gemini"] or m["gemini_base"]
    openai_inst = m["openai_base"] + r["openai"]
    return {
        "gemini_style": gemini_style,
        "openai_instructions": openai_inst,
        "edge_rate_delta": int(m["edge_rate_delta"]) + int(r["edge_rate_extra"]),
        "edge_pitch": m["edge_pitch"],
        "vbee_emphasis": float(m["vbee_emphasis"]),
        "elevenlabs_stability": float(m["elevenlabs_stability"]),
        "elevenlabs_style": float(m["elevenlabs_style"]),
    }
