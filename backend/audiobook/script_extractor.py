"""Chapter extraction, narrator script cleaning, cover extraction, and TTS chunking."""
from __future__ import annotations

import logging
import os
import re
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from bs4 import BeautifulSoup
import docx

logger = logging.getLogger(__name__)


@dataclass
class ChapterScript:
    index: int
    title: str
    paragraphs: List[str] = field(default_factory=list)

    @property
    def char_count(self) -> int:
        return sum(len(p) for p in self.paragraphs)

    @property
    def full_text(self) -> str:
        return "\n\n".join(self.paragraphs)


# Regexes for narrator script cleaning
_URL_RE = re.compile(r"\b(?:https?://|www\.)\S+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"\b[\w.\-+]+@[\w\-]+\.[\w.\-]+\b")
_DECORATIVE_LINE_RE = re.compile(r"^[\s\-_=*~•▪●◦◆◇■□│┃┄┅┈┉─━·.]{3,}$")
_PAGE_NUM_RE = re.compile(
    r"^\s*(?:[-–—|•·]*\s*)?(?:trang|page|p\.?|pp\.?)?\s*\d{1,5}(?:\s*(?:/|of|trên)\s*\d{1,5})?(?:\s*[-–—|•·]*)?\s*$",
    re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(r"</?(?:b|i|u|em|strong|sup|sub|span|br|p|div)[^>]*>", re.IGNORECASE)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_BOLD_ITALIC_RE = re.compile(r"(\*{1,3}|_{1,3})(.+?)\1")
_MD_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_BULLET_PREFIX_RE = re.compile(r"^\s*(?:[•▪●◦◆◇■□▸▹►▻\-–—*+]|☐|☑|✓|✔)\s+")
_CHAPTER_HEADING_RE = re.compile(
    r"^(?:"
    r"(?:chương|phần|mục|bài|chuyên\s+đề|phụ\s+lục)\s+(?:\d+|[IVXLCDM]+)\b"
    r"|(?:lời\s+nói\s+đầu|lời\s+mở\s+đầu|giới\s+thiệu|kết\s+luận|tổng\s+kết)\s*(?:[:\-–—].*)?$"
    r"|(?:chapter|part|unit|module|section|appendix)\s+(?:\d+|[IVXLCDM]+)\b"
    r"|(?:preface|foreword|introduction|conclusion|epilogue|prologue)\s*(?:[:\-–—].*)?$"
    r")",
    re.IGNORECASE,
)


def _is_plain_chapter_heading(text: str) -> bool:
    """True only for genuine standalone chapter/section headings, not full prose sentences."""
    s = (text or "").strip()
    if not s or len(s) > 120:
        return False
    # Prose sentences ending with sentence-final punctuation are body text, not headings
    if s.endswith((".", "!", "?", "…")) and len(s.split()) >= 7:
        return False
    return bool(_CHAPTER_HEADING_RE.match(s))

# Academic parenthetical citation, e.g. "(Smith, 2020)" or "(Hemmeter et al., 2016; Fox & Snyder, 2018)"
_CITATION_PAREN_RE = re.compile(
    r"\s*\("
    r"(?:[^()]{0,120}\b(?:19|20)\d{2}[a-z]?(?:\s*,\s*(?:p\.|pp\.|tr\.)?\s*\d+[-–\d]*)?)"
    r"(?:\s*;\s*[^()]{0,120}\b(?:19|20)\d{2}[a-z]?(?:\s*,\s*(?:p\.|pp\.|tr\.)?\s*\d+[-–\d]*)?)*"
    r"\)",
    re.IGNORECASE,
)


def clean_text_for_narration(
    text: str,
    *,
    clean_script: bool = True,
    strip_citations: bool = False,
) -> str:
    """Clean a paragraph so neural TTS narrates it smoothly without robotic artifacts."""
    if not text:
        return ""
    s = text.replace("\xa0", " ").replace("\u200b", "").replace("\ufeff", "")
    s = _HTML_TAG_RE.sub("", s)
    s = re.sub(r"[ \t]+", " ", s).strip()
    if not s:
        return ""

    if not clean_script:
        return s

    if _DECORATIVE_LINE_RE.match(s) or _PAGE_NUM_RE.match(s):
        return ""

    # Markdown cleanup (links keep label text)
    s = _MD_LINK_RE.sub(r"\1", s)
    s = _MD_INLINE_CODE_RE.sub(r"\1", s)
    s = _MD_BOLD_ITALIC_RE.sub(r"\2", s)
    s = re.sub(r"^#{1,6}\s+", "", s)
    s = re.sub(r"^>\s+", "", s)

    # Remove raw URLs and emails so TTS doesn't spell out "h-t-t-p-s..."
    s = _URL_RE.sub("", s)
    s = _EMAIL_RE.sub("", s)

    # Optional academic parenthetical citation stripping
    if strip_citations:
        s = _CITATION_PAREN_RE.sub("", s)

    # Clean bullet prefixes and ensure trailing punctuation for natural breathing
    had_bullet = bool(_BULLET_PREFIX_RE.match(s))
    s = _BULLET_PREFIX_RE.sub("", s)

    # Remove stray pipes / repeated punctuation / bracket artifacts
    s = re.sub(r"\s*\|\s*", ", ", s)
    s = re.sub(r"\(\s*[,;:\s]*\)", "", s)
    s = re.sub(r"\[\s*\]", "", s)
    s = re.sub(r"\s+([,.;:!?])", r"\1", s)
    s = re.sub(r"\s+", " ", s).strip(" \t\r\n-|")

    if not s or _PAGE_NUM_RE.match(s) or _DECORATIVE_LINE_RE.match(s):
        return ""

    # Skip lines with almost no alphanumeric content (e.g. stray punctuation/icons)
    if not re.search(r"[^\W_]", s, re.UNICODE):
        return ""

    if had_bullet and s[-1] not in ".!?…:;":
        s = s + "."

    return s


def _finalize_chapters(
    raw_chapters: List[Tuple[str, List[str]]],
    *,
    clean_script: bool = True,
    strip_citations: bool = False,
    fallback_title: str = "Toàn bộ nội dung",
) -> List[ChapterScript]:
    chapters: List[ChapterScript] = []
    for raw_title, raw_paras in raw_chapters:
        cleaned_paras: List[str] = []
        for p in raw_paras:
            cp = clean_text_for_narration(
                p, clean_script=clean_script, strip_citations=strip_citations
            )
            if cp:
                cleaned_paras.append(cp)
        if not cleaned_paras:
            continue
        title = clean_text_for_narration(raw_title, clean_script=True, strip_citations=False)
        if not title:
            title = f"Chương {len(chapters) + 1}"
        # Avoid repeating the chapter title verbatim as paragraph 0
        if cleaned_paras and cleaned_paras[0].rstrip(".!?…:").lower() == title.rstrip(".!?…:").lower():
            cleaned_paras = cleaned_paras[1:]
        if not cleaned_paras:
            continue
        chapters.append(
            ChapterScript(index=len(chapters) + 1, title=title[:140], paragraphs=cleaned_paras)
        )

    if not chapters and raw_chapters:
        all_p = [
            cp
            for _, ps in raw_chapters
            for p in ps
            if (cp := clean_text_for_narration(p, clean_script=clean_script, strip_citations=strip_citations))
        ]
        if all_p:
            chapters.append(ChapterScript(index=1, title=fallback_title, paragraphs=all_p))

    return chapters


def _extract_epub_chapters(
    input_path: str, *, clean_script: bool, strip_citations: bool
) -> List[ChapterScript]:
    raw_chapters: List[Tuple[str, List[str]]] = []
    with zipfile.ZipFile(input_path, "r") as zf:
        try:
            from ..translators.epub_translator import (
                TARGET_TAGS,
                _get_ordered_html_files_from_epub,
                _is_leaf_block_tag,
            )

            html_files = _get_ordered_html_files_from_epub(zf)
        except Exception:
            html_files = [
                n
                for n in zf.namelist()
                if n.lower().endswith((".xhtml", ".html", ".htm"))
                and not os.path.basename(n).startswith(".")
            ]
            TARGET_TAGS = ("p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote")
            _is_leaf_block_tag = lambda _t: True

        for fname in html_files:
            try:
                html_str = zf.read(fname).decode("utf-8", errors="ignore")
            except Exception:
                continue
            soup = BeautifulSoup(html_str, "html.parser")
            for skip in soup.find_all(["script", "style", "head", "nav"]):
                skip.decompose()
            # Skip bilingual source paragraphs so audiobook reads target language only
            for bi_src in soup.select(".bth-bilingual-src"):
                bi_src.decompose()

            body = soup.find("body") or soup
            cur_title = ""
            cur_paras: List[str] = []

            for tag in body.find_all(TARGET_TAGS):
                if not _is_leaf_block_tag(tag):
                    continue
                txt = re.sub(r"\s+", " ", tag.get_text(separator=" ", strip=True)).strip()
                if not txt:
                    continue
                tname = tag.name.lower()
                if tname in ("h1", "h2") and len(txt) <= 180:
                    if cur_paras:
                        raw_chapters.append((cur_title or f"Phần {len(raw_chapters) + 1}", cur_paras))
                        cur_paras = []
                    cur_title = txt
                else:
                    cur_paras.append(txt)

            if cur_paras:
                fallback = cur_title or os.path.splitext(os.path.basename(fname))[0]
                raw_chapters.append((fallback, cur_paras))

    return _finalize_chapters(
        raw_chapters, clean_script=clean_script, strip_citations=strip_citations
    )


def _extract_docx_chapters(
    input_path: str, *, clean_script: bool, strip_citations: bool
) -> List[ChapterScript]:
    doc = docx.Document(input_path)
    raw_chapters: List[Tuple[str, List[str]]] = []
    cur_title = ""
    cur_paras: List[str] = []

    for p in doc.paragraphs:
        txt = re.sub(r"\s+", " ", p.text or "").strip()
        if not txt:
            continue
        style_name = (p.style.name if p.style else "") or ""
        is_heading = style_name.lower().startswith(("heading 1", "heading 2", "title"))
        is_chapter_line = _is_plain_chapter_heading(txt)

        if (is_heading or is_chapter_line) and len(txt) <= 180:
            if cur_paras:
                raw_chapters.append((cur_title or f"Phần {len(raw_chapters) + 1}", cur_paras))
                cur_paras = []
            cur_title = txt
        else:
            cur_paras.append(txt)

    if cur_paras:
        raw_chapters.append((cur_title or f"Phần {len(raw_chapters) + 1}", cur_paras))

    # Fallback: if document body had almost no paragraphs (table-heavy layout), read table prose
    total_chars = sum(len(x) for _, ps in raw_chapters for x in ps)
    if total_chars < 200 and doc.tables:
        table_paras: List[str] = []
        seen = set()
        for tbl in doc.tables:
            for row in tbl.rows:
                for cell in row.cells:
                    cid = id(cell._tc)
                    if cid in seen:
                        continue
                    seen.add(cid)
                    for p in cell.paragraphs:
                        t = re.sub(r"\s+", " ", p.text or "").strip()
                        if len(t) >= 15:
                            table_paras.append(t)
        if table_paras:
            raw_chapters.append(("Nội dung bảng biểu", table_paras))

    return _finalize_chapters(
        raw_chapters, clean_script=clean_script, strip_citations=strip_citations
    )


def _detect_pdf_running_headers_footers(pages_blocks: List[List[Tuple[float, float, str]]], page_heights: List[float]) -> set:
    """Detect repeated top/bottom running headers & footers across pages (>= 30% of pages)."""
    n_pages = len(pages_blocks)
    if n_pages < 3:
        return set()
    edge_counts: Counter = Counter()
    for blocks, ph in zip(pages_blocks, page_heights):
        if ph <= 0:
            continue
        seen_on_page = set()
        for y0, y1, txt in blocks:
            if y0 <= ph * 0.10 or y1 >= ph * 0.90:
                norm = re.sub(r"\d+", "#", re.sub(r"\s+", " ", txt).strip()).lower()
                if 2 <= len(norm) <= 120 and norm not in seen_on_page:
                    seen_on_page.add(norm)
                    edge_counts[norm] += 1
    threshold = max(3, int(n_pages * 0.30))
    return {k for k, cnt in edge_counts.items() if cnt >= threshold}


def _extract_pdf_chapters(
    input_path: str, *, clean_script: bool, strip_citations: bool
) -> List[ChapterScript]:
    import fitz  # PyMuPDF

    with fitz.open(input_path) as pdf_doc:
        n_pages = len(pdf_doc)
        if n_pages == 0:
            return []

        toc = pdf_doc.get_toc() or []
        # Map 0-indexed page -> top-level bookmark title
        toc_starts: dict[int, str] = {}
        for item in toc:
            if len(item) >= 3:
                level, title, page_num = item[0], str(item[1] or "").strip(), int(item[2]) - 1
                if level <= 2 and 0 <= page_num < n_pages and title and page_num not in toc_starts:
                    toc_starts[page_num] = title

        pages_blocks: List[List[Tuple[float, float, str]]] = []
        page_heights: List[float] = []
        for page in pdf_doc:
            ph = float(page.rect.height or 792.0)
            page_heights.append(ph)
            raw_blocks = page.get_text("blocks") or []
            text_blocks = [b for b in raw_blocks if len(b) >= 7 and b[6] == 0]
            # Sort top-to-bottom, left-to-right
            text_blocks.sort(key=lambda b: (round(float(b[1]), 1), round(float(b[0]), 1)))
            pb: List[Tuple[float, float, str]] = []
            for b in text_blocks:
                txt = re.sub(r"\s+", " ", str(b[4] or "")).strip()
                if txt:
                    pb.append((float(b[1]), float(b[3]), txt))
            pages_blocks.append(pb)

    repeated_edges = (
        _detect_pdf_running_headers_footers(pages_blocks, page_heights)
        if clean_script
        else set()
    )

    raw_chapters: List[Tuple[str, List[str]]] = []
    cur_title = ""
    cur_paras: List[str] = []
    cur_section_start_page = 0
    pages_per_fallback_section = 12

    for p_idx, (blocks, ph) in enumerate(zip(pages_blocks, page_heights)):
        if p_idx in toc_starts:
            if cur_paras:
                raw_chapters.append((cur_title or f"Phần {len(raw_chapters) + 1}", cur_paras))
                cur_paras = []
            cur_title = toc_starts[p_idx]
            cur_section_start_page = p_idx
        elif not toc_starts and cur_paras and (p_idx - cur_section_start_page) >= pages_per_fallback_section:
            # Keep long bookmark-less PDFs navigable by splitting cleanly into sections
            if len(cur_paras) >= 8:
                raw_chapters.append(
                    (
                        cur_title or f"Phần {len(raw_chapters) + 1} (Trang {cur_section_start_page + 1}–{p_idx})",
                        cur_paras,
                    )
                )
                cur_paras = []
                cur_title = ""
                cur_section_start_page = p_idx

        for y0, y1, txt in blocks:
            if repeated_edges and (y0 <= ph * 0.10 or y1 >= ph * 0.90):
                norm = re.sub(r"\d+", "#", txt).lower()
                if norm in repeated_edges:
                    continue
            if (
                not toc_starts
                and _is_plain_chapter_heading(txt)
            ):
                if cur_paras:
                    raw_chapters.append((cur_title or f"Phần {len(raw_chapters) + 1}", cur_paras))
                    cur_paras = []
                cur_title = txt
                cur_section_start_page = p_idx
                continue
            cur_paras.append(txt)

    if cur_paras:
        fallback_lbl = (
            cur_title
            or (
                f"Phần {len(raw_chapters) + 1} (Trang {cur_section_start_page + 1}–{n_pages})"
                if n_pages > pages_per_fallback_section and not toc_starts
                else "Toàn bộ nội dung"
            )
        )
        raw_chapters.append((fallback_lbl, cur_paras))

    return _finalize_chapters(
        raw_chapters, clean_script=clean_script, strip_citations=strip_citations
    )


def _extract_txt_md_chapters(
    input_path: str, *, clean_script: bool, strip_citations: bool
) -> List[ChapterScript]:
    raw_text = ""
    for enc in ("utf-8-sig", "utf-8", "utf-16", "cp1252", "latin-1"):
        try:
            with open(input_path, "r", encoding=enc) as f:
                raw_text = f.read()
            break
        except UnicodeDecodeError:
            continue
    if not raw_text:
        with open(input_path, "r", encoding="utf-8", errors="replace") as f:
            raw_text = f.read()

    raw_text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    raw_chapters: List[Tuple[str, List[str]]] = []
    cur_title = ""
    cur_paras: List[str] = []
    buf: List[str] = []
    in_code = False

    def flush_buf() -> None:
        if not buf:
            return
        joined = " ".join(x.strip() for x in buf if x.strip())
        buf.clear()
        if joined:
            cur_paras.append(joined)

    for line in raw_text.split("\n"):
        st = line.strip()
        if st.startswith("```") or st.startswith("~~~"):
            flush_buf()
            in_code = not in_code
            continue
        if in_code:
            continue
        if not st:
            flush_buf()
            continue

        md_h = re.match(r"^(#{1,2})\s+(.+)$", st)
        is_chap = (md_h is not None) or _is_plain_chapter_heading(st)
        if is_chap:
            flush_buf()
            heading = md_h.group(2).strip() if md_h else st
            if cur_paras:
                raw_chapters.append((cur_title or f"Phần {len(raw_chapters) + 1}", cur_paras))
                cur_paras = []
            cur_title = heading
            continue

        buf.append(st)

    flush_buf()
    if cur_paras:
        raw_chapters.append((cur_title or "Toàn bộ nội dung", cur_paras))

    return _finalize_chapters(
        raw_chapters, clean_script=clean_script, strip_citations=strip_citations
    )


def extract_book_chapters(
    input_path: str,
    *,
    clean_script: bool = True,
    strip_citations: bool = False,
) -> List[ChapterScript]:
    """Extract clean, narratable chapters from EPUB, DOCX, PDF, TXT, or MD."""
    if not os.path.isfile(input_path):
        raise FileNotFoundError(f"Không tìm thấy file sách để tạo sách nói: {input_path}")

    ext = os.path.splitext(input_path)[1].lower()
    if ext == ".epub":
        return _extract_epub_chapters(
            input_path, clean_script=clean_script, strip_citations=strip_citations
        )
    if ext == ".docx":
        return _extract_docx_chapters(
            input_path, clean_script=clean_script, strip_citations=strip_citations
        )
    if ext == ".pdf":
        return _extract_pdf_chapters(
            input_path, clean_script=clean_script, strip_citations=strip_citations
        )
    return _extract_txt_md_chapters(
        input_path, clean_script=clean_script, strip_citations=strip_citations
    )


def extract_book_cover(input_path: str) -> Optional[Tuple[bytes, str]]:
    """Best-effort extract cover image bytes + extension ('jpg'/'png') for M4B cover art."""
    if not input_path or not os.path.isfile(input_path):
        return None
    ext = os.path.splitext(input_path)[1].lower()
    try:
        if ext == ".epub":
            with zipfile.ZipFile(input_path, "r") as zf:
                img_names = [
                    n
                    for n in zf.namelist()
                    if n.lower().endswith((".jpg", ".jpeg", ".png"))
                ]
                # Prefer files with "cover" in name
                img_names.sort(key=lambda n: (0 if "cover" in n.lower() else 1, len(n)))
                for name in img_names[:3]:
                    data = zf.read(name)
                    if len(data) >= 2048:
                        img_ext = "png" if name.lower().endswith(".png") else "jpg"
                        return data, img_ext
        elif ext == ".pdf":
            import fitz

            with fitz.open(input_path) as doc:
                if len(doc) > 0:
                    pix = doc[0].get_pixmap(dpi=110)
                    return pix.tobytes("jpeg"), "jpg"
    except Exception as exc:
        logger.debug("Cover extraction skipped for %s: %s", input_path, exc)
    return None


_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")


def chunk_chapter_paragraphs(
    paragraphs: List[str],
    *,
    max_chars: int = 1600,
) -> List[str]:
    """Pack paragraphs into sentence-safe chunks under `max_chars` for stable TTS synthesis."""
    max_chars = max(250, int(max_chars))
    chunks: List[str] = []
    cur: List[str] = []
    cur_len = 0

    def flush() -> None:
        nonlocal cur_len
        if cur:
            chunks.append("\n\n".join(cur))
            cur.clear()
            cur_len = 0

    for para in paragraphs:
        p = para.strip()
        if not p:
            continue
        if len(p) <= max_chars:
            if cur and cur_len + len(p) + 2 > max_chars:
                flush()
            cur.append(p)
            cur_len += len(p) + 2
            continue

        # Long paragraph: split cleanly at sentence boundaries
        flush()
        sentences = _SENTENCE_SPLIT_RE.split(p)
        s_buf: List[str] = []
        s_len = 0
        for sent in sentences:
            sent = sent.strip()
            if not sent:
                continue
            if len(sent) > max_chars:
                # Very long run-on sentence: split on commas/semicolons or spaces
                if s_buf:
                    chunks.append(" ".join(s_buf))
                    s_buf.clear()
                    s_len = 0
                words = sent.split(" ")
                w_buf: List[str] = []
                w_len = 0
                for w in words:
                    if w_buf and w_len + len(w) + 1 > max_chars:
                        chunks.append(" ".join(w_buf))
                        w_buf = [w]
                        w_len = len(w)
                    else:
                        w_buf.append(w)
                        w_len += len(w) + 1
                if w_buf:
                    chunks.append(" ".join(w_buf))
                continue

            if s_buf and s_len + len(sent) + 1 > max_chars:
                chunks.append(" ".join(s_buf))
                s_buf = [sent]
                s_len = len(sent)
            else:
                s_buf.append(sent)
                s_len += len(sent) + 1
        if s_buf:
            chunks.append(" ".join(s_buf))

    flush()
    return chunks


def build_chapter_outline(
    chapters: List[ChapterScript],
    *,
    rate: float = 1.0,
) -> List[Dict[str, Any]]:
    """Estimate duration & character counts per chapter for pre-generation Studio UI."""
    # Vietnamese narration averages ~13.5 chars/sec at 1.0x including natural pauses
    chars_per_sec = max(6.0, 13.5 * max(0.6, min(1.6, float(rate or 1.0))))
    outline: List[Dict[str, Any]] = []
    for ch in chapters:
        cc = ch.char_count
        outline.append(
            {
                "index": ch.index,
                "title": ch.title,
                "char_count": cc,
                "paragraph_count": len(ch.paragraphs),
                "est_duration_sec": round(max(2.0, cc / chars_per_sec), 1),
            }
        )
    return outline


def extract_opening_excerpt(
    input_path: str,
    *,
    clean_script: bool = True,
    strip_citations: bool = False,
    max_chars: int = 340,
) -> str:
    """Extract a crisp 1-2 paragraph opening excerpt from a book for Real-Book Voice Audition."""
    chapters = extract_book_chapters(
        input_path, clean_script=clean_script, strip_citations=strip_citations
    )
    for ch in chapters:
        parts: List[str] = []
        total = 0
        if ch.title:
            t = ch.title.strip()
            if t and t[-1] not in ".!?…":
                t += "."
            parts.append(t)
            total += len(t)
        for p in ch.paragraphs:
            p = p.strip()
            if len(p) < 25:
                continue
            if total + len(p) + 2 > max_chars and len(parts) >= 2:
                break
            parts.append(p)
            total += len(p) + 2
            if total >= max_chars * 0.65:
                break
        if len(parts) >= 2 or total >= 80:
            excerpt = "\n\n".join(parts)
            return excerpt[:max_chars].rsplit(" ", 1)[0] if len(excerpt) > max_chars else excerpt
    return ""

