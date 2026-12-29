from .builder import build_audiobook, ffmpeg_available
from .config import (
    DEFAULT_VOICES_BY_PROVIDER,
    PROVIDER_INFO,
    SUPPORTED_TTS_PROVIDERS,
    VOICE_CATALOG,
    AudiobookConfig,
    resolve_default_voice,
)
from .narration_director import (
    MOOD_STYLE_PRESETS,
    NarrationSegment,
    build_chapter_narration_segments,
    normalize_vietnamese_for_speech,
)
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
    "SUPPORTED_TTS_PROVIDERS",
    "VOICE_CATALOG",
    "PROVIDER_INFO",
    "DEFAULT_VOICES_BY_PROVIDER",
    "MOOD_STYLE_PRESETS",
    "resolve_default_voice",
    "ChapterScript",
    "NarrationSegment",
    "build_chapter_narration_segments",
    "normalize_vietnamese_for_speech",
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
    "ffmpeg_available",
]
