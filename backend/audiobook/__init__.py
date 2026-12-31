from .builder import build_audiobook, ffmpeg_available, regenerate_chapter_segment
from .config import (
    CASTING_ROLES,
    DEFAULT_VOICES_BY_PROVIDER,
    PROVIDER_INFO,
    SUPPORTED_TTS_PROVIDERS,
    VOICE_CATALOG,
    AudiobookConfig,
    resolve_default_voice,
)
from .delivery import (
    build_library_catalog,
    build_podcast_rss_xml,
    generate_svg_cover,
    get_or_create_book_cover,
)
from .narration_director import (
    MOOD_STYLE_PRESETS,
    NarrationSegment,
    apply_pronunciation_dict,
    build_chapter_narration_segments,
    normalize_pronunciation_dict,
    normalize_vietnamese_for_speech,
)
from .recap import extract_recap_excerpt, generate_catchup_recap
from .script_extractor import (
    ChapterScript,
    build_chapter_outline,
    chunk_chapter_paragraphs,
    clean_text_for_narration,
    extract_book_chapters,
    extract_book_cover,
    extract_opening_excerpt,
)
from .sync_timings import cues_to_srt, cues_to_vtt
from .tts_engines import (
    AudioChunkCache,
    synthesize_sample,
    synthesize_text,
    synthesize_text_with_timings,
)

__all__ = [
    "AudiobookConfig",
    "CASTING_ROLES",
    "SUPPORTED_TTS_PROVIDERS",
    "VOICE_CATALOG",
    "PROVIDER_INFO",
    "DEFAULT_VOICES_BY_PROVIDER",
    "MOOD_STYLE_PRESETS",
    "resolve_default_voice",
    "ChapterScript",
    "NarrationSegment",
    "normalize_pronunciation_dict",
    "apply_pronunciation_dict",
    "build_chapter_narration_segments",
    "normalize_vietnamese_for_speech",
    "extract_recap_excerpt",
    "generate_catchup_recap",
    "extract_book_chapters",
    "extract_book_cover",
    "extract_opening_excerpt",
    "build_chapter_outline",
    "clean_text_for_narration",
    "chunk_chapter_paragraphs",
    "AudioChunkCache",
    "synthesize_text",
    "synthesize_text_with_timings",
    "synthesize_sample",
    "cues_to_srt",
    "cues_to_vtt",
    "build_audiobook",
    "regenerate_chapter_segment",
    "ffmpeg_available",
    "generate_svg_cover",
    "get_or_create_book_cover",
    "build_library_catalog",
    "build_podcast_rss_xml",
]
