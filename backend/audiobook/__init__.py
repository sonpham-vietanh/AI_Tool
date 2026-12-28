from .builder import build_audiobook, ffmpeg_available
from .config import (
    DEFAULT_VOICES_BY_PROVIDER,
    PROVIDER_INFO,
    VOICE_CATALOG,
    AudiobookConfig,
    resolve_default_voice,
)
from .script_extractor import (
    ChapterScript,
    chunk_chapter_paragraphs,
    clean_text_for_narration,
    extract_book_chapters,
    extract_book_cover,
)
from .tts_engines import AudioChunkCache, synthesize_sample, synthesize_text

__all__ = [
    "AudiobookConfig",
    "VOICE_CATALOG",
    "PROVIDER_INFO",
    "DEFAULT_VOICES_BY_PROVIDER",
    "resolve_default_voice",
    "ChapterScript",
    "extract_book_chapters",
    "extract_book_cover",
    "clean_text_for_narration",
    "chunk_chapter_paragraphs",
    "AudioChunkCache",
    "synthesize_text",
    "synthesize_sample",
    "build_audiobook",
    "ffmpeg_available",
]
