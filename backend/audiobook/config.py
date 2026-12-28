"""Configuration models and curated voice catalog for Audiobook (TTS) generation."""
from __future__ import annotations

from typing import Any, Dict, List

from pydantic import BaseModel, Field, field_validator


SUPPORTED_TTS_PROVIDERS = ("google_tts", "edge", "openai", "gemini", "elevenlabs")


PROVIDER_INFO: Dict[str, Dict[str, Any]] = {
    "google_tts": {
        "id": "google_tts",
        "label": "Google Voice (Tiếng Việt · Ổn định 100% · Miễn phí)",
        "requires_key": False,
        "default_model": "google-tts",
        "models": ["google-tts"],
        "description": "Giọng đọc Google Tiếng Việt rõ ràng, ổn định tuyệt đối trên VPS, miễn phí, không cần API key và không bị chặn IP.",
    },
    "edge": {
        "id": "edge",
        "label": "Edge TTS (Microsoft Neural — tự dự phòng Google nếu bị chặn IP)",
        "requires_key": False,
        "default_model": "edge-neural",
        "models": ["edge-neural"],
        "description": "Giọng đọc Neural tiếng Việt (Hoài My / Nam Minh). Tự động chuyển dự phòng sang Google Voice nếu Microsoft chặn IP máy chủ.",
    },
    "openai": {
        "id": "openai",
        "label": "OpenAI TTS / Gateway (/audio/speech)",
        "requires_key": True,
        "default_model": "tts-1-hd",
        "models": ["tts-1-hd", "tts-1", "gpt-4o-mini-tts"],
        "description": "Giọng đọc chuẩn studio của OpenAI (hoặc Gateway tương thích /audio/speech). Tự dùng lại Kho 1 nếu để trống key riêng.",
    },
    "gemini": {
        "id": "gemini",
        "label": "Google Gemini TTS (Studio Neural)",
        "requires_key": True,
        "default_model": "gemini-3.8-flash-tts",
        "models": [
            "gemini-3.8-flash-tts",
            "gemini-2.5-flash-preview-tts",
            "gemini-2.5-pro-preview-tts",
        ],
        "description": "Giọng đọc biểu cảm thế hệ mới từ Google Gemini TTS. Tự dùng lại Kho 2 (Gemini Key) nếu để trống key riêng.",
    },
    "elevenlabs": {
        "id": "elevenlabs",
        "label": "ElevenLabs Studio (Đa ngôn ngữ)",
        "requires_key": True,
        "default_model": "eleven_multilingual_v2",
        "models": ["eleven_multilingual_v2", "eleven_flash_v2_5", "eleven_turbo_v2_5"],
        "description": "Giọng đọc truyền cảm cao cấp (hỗ trợ dán Voice ID tùy chỉnh của bạn).",
    },
}


VOICE_CATALOG: Dict[str, List[Dict[str, str]]] = {
    "google_tts": [
        {"id": "vi", "name": "Tiếng Việt (Nữ · Chuẩn rõ ràng, ổn định 100%)", "lang": "vi", "gender": "female"},
        {"id": "en", "name": "English (Clear Standard Narrator)", "lang": "en", "gender": "female"},
        {"id": "zh-CN", "name": "中文 (Standard Mandarin)", "lang": "zh", "gender": "female"},
        {"id": "ja", "name": "日本語 (Standard Japanese)", "lang": "ja", "gender": "female"},
        {"id": "ko", "name": "한국어 (Standard Korean)", "lang": "ko", "gender": "female"},
        {"id": "fr", "name": "Français (Standard French)", "lang": "fr", "gender": "female"},
        {"id": "de", "name": "Deutsch (Standard German)", "lang": "de", "gender": "female"},
        {"id": "es", "name": "Español (Standard Spanish)", "lang": "es", "gender": "female"},
    ],
    "edge": [
        # Vietnamese
        {
            "id": "vi-VN-HoaiMyNeural",
            "name": "Hoài My (Nữ · Tiếng Việt — Ấm áp, chuẩn xuất bản)",
            "lang": "vi",
            "gender": "female",
        },
        {
            "id": "vi-VN-NamMinhNeural",
            "name": "Nam Minh (Nam · Tiếng Việt — Trầm ấm, rõ ràng)",
            "lang": "vi",
            "gender": "male",
        },
        # English
        {
            "id": "en-US-JennyNeural",
            "name": "Jenny (Female · English US — Warm & Clear)",
            "lang": "en",
            "gender": "female",
        },
        {
            "id": "en-US-GuyNeural",
            "name": "Guy (Male · English US — Natural Narrator)",
            "lang": "en",
            "gender": "male",
        },
        {
            "id": "en-US-AriaNeural",
            "name": "Aria (Female · English US — Expressive)",
            "lang": "en",
            "gender": "female",
        },
        {
            "id": "en-GB-SoniaNeural",
            "name": "Sonia (Female · English UK)",
            "lang": "en",
            "gender": "female",
        },
        # Other languages supported by app
        {"id": "zh-CN-XiaoxiaoNeural", "name": "Xiaoxiao (女 · 中文)", "lang": "zh", "gender": "female"},
        {"id": "zh-CN-YunxiNeural", "name": "Yunxi (男 · 中文)", "lang": "zh", "gender": "male"},
        {"id": "ja-JP-NanamiNeural", "name": "Nanami (女性 · 日本語)", "lang": "ja", "gender": "female"},
        {"id": "ko-KR-SunHiNeural", "name": "SunHi (여성 · 한국어)", "lang": "ko", "gender": "female"},
        {"id": "fr-FR-DeniseNeural", "name": "Denise (Femme · Français)", "lang": "fr", "gender": "female"},
        {"id": "de-DE-KatjaNeural", "name": "Katja (Weiblich · Deutsch)", "lang": "de", "gender": "female"},
        {"id": "es-ES-ElviraNeural", "name": "Elvira (Mujer · Español)", "lang": "es", "gender": "female"},
    ],
    "openai": [
        {"id": "nova", "name": "Nova (Nữ · Ấm áp, kể chuyện tự nhiên)", "lang": "multi", "gender": "female"},
        {"id": "shimmer", "name": "Shimmer (Nữ · Nhẹ nhàng, sư phạm)", "lang": "multi", "gender": "female"},
        {"id": "coral", "name": "Coral (Nữ · Rõ ràng, hiện đại)", "lang": "multi", "gender": "female"},
        {"id": "sage", "name": "Sage (Trung tính · Điềm tĩnh, học thuật)", "lang": "multi", "gender": "neutral"},
        {"id": "alloy", "name": "Alloy (Trung tính · Cân bằng)", "lang": "multi", "gender": "neutral"},
        {"id": "echo", "name": "Echo (Nam · Rõ nét)", "lang": "multi", "gender": "male"},
        {"id": "onyx", "name": "Onyx (Nam · Trầm sâu, trang trọng)", "lang": "multi", "gender": "male"},
        {"id": "fable", "name": "Fable (Truyền cảm · Kể chuyện)", "lang": "multi", "gender": "neutral"},
    ],
    "gemini": [
        {"id": "Kore", "name": "Kore (Nữ · Sáng rõ, chuyên nghiệp)", "lang": "multi", "gender": "female"},
        {"id": "Aoede", "name": "Aoede (Nữ · Dịu dàng, dễ nghe)", "lang": "multi", "gender": "female"},
        {"id": "Leda", "name": "Leda (Nữ · Trẻ trung, sư phạm)", "lang": "multi", "gender": "female"},
        {"id": "Puck", "name": "Puck (Nam · Tự nhiên, gần gũi)", "lang": "multi", "gender": "male"},
        {"id": "Charon", "name": "Charon (Nam · Trầm ấm, học thuật)", "lang": "multi", "gender": "male"},
        {"id": "Fenrir", "name": "Fenrir (Nam · Mạnh mẽ, rõ chữ)", "lang": "multi", "gender": "male"},
        {"id": "Orus", "name": "Orus (Nam · Chững chạc)", "lang": "multi", "gender": "male"},
        {"id": "Zephyr", "name": "Zephyr (Nữ · Tươi sáng)", "lang": "multi", "gender": "female"},
    ],
    "elevenlabs": [
        {"id": "21m00Tcm4TlvDq8ikWAM", "name": "Rachel (Nữ · Ấm áp, đọc sách)", "lang": "multi", "gender": "female"},
        {"id": "EXAVITQu4vr4xnSDxMaL", "name": "Sarah (Nữ · Nhẹ nhàng, rõ ràng)", "lang": "multi", "gender": "female"},
        {"id": "pNInz6obpgDQGcFmaJgB", "name": "Adam (Nam · Trầm ấm, kể chuyện)", "lang": "multi", "gender": "male"},
        {"id": "ErXwobaYiN019PkySvjV", "name": "Antoni (Nam · Tự nhiên)", "lang": "multi", "gender": "male"},
    ],
}


DEFAULT_VOICES_BY_PROVIDER: Dict[str, str] = {
    "google_tts": "vi",
    "edge": "vi-VN-HoaiMyNeural",
    "openai": "nova",
    "gemini": "Kore",
    "elevenlabs": "21m00Tcm4TlvDq8ikWAM",
}


def resolve_default_voice(provider: str, target_lang_code: str = "vi") -> str:
    prov = (provider or "edge").strip().lower()
    lang = (target_lang_code or "vi").split("-")[0].strip().lower()
    if prov == "google_tts":
        for v in VOICE_CATALOG["google_tts"]:
            if v["lang"] == lang:
                return v["id"]
        return "vi"
    if prov == "edge":
        for v in VOICE_CATALOG["edge"]:
            if v["lang"] == lang:
                return v["id"]
        return "vi-VN-HoaiMyNeural"
    return DEFAULT_VOICES_BY_PROVIDER.get(prov, "vi-VN-HoaiMyNeural")


def resolve_effective_voice(provider: str, voice: str, target_lang_code: str = "vi") -> str:
    """Return a valid voice for the given provider, falling back cleanly if mismatched."""
    prov = (provider or "edge").strip().lower()
    v = (voice or "").strip()
    if not v:
        return resolve_default_voice(prov, target_lang_code)
    known = {item["id"] for item in VOICE_CATALOG.get(prov, [])}
    if v in known:
        return v
    # Allow custom Edge voice names (e.g. "vi-VN-...Neural") or custom ElevenLabs voice IDs
    if prov == "edge" and "Neural" in v:
        return v
    if prov == "elevenlabs" and len(v) >= 12 and " " not in v:
        return v
    if prov in ("openai", "gemini") and len(v) <= 40 and "Neural" not in v and "-" not in v:
        return v
    return resolve_default_voice(prov, target_lang_code)


class AudiobookConfig(BaseModel):
    provider: str = Field(default="edge")
    voice: str = Field(default="vi-VN-HoaiMyNeural")
    model: str = Field(default="")
    api_key: str = Field(default="")
    base_url: str = Field(default="")
    rate: float = Field(default=1.0, ge=0.6, le=1.6)
    pitch: str = Field(default="+0Hz")
    target_lang_code: str = Field(default="vi")
    clean_script: bool = Field(default=True)
    strip_citations: bool = Field(default=False)
    announce_chapters: bool = Field(default=True)
    export_m4b: bool = Field(default=True)
    export_chapter_zip: bool = Field(default=True)
    concurrency: int = Field(default=4, ge=1, le=8)
    style_instruction: str = Field(
        default="warm, clear, steady, professional educational audiobook narration"
    )

    @field_validator("provider", mode="before")
    @classmethod
    def _norm_provider(cls, v: Any) -> str:
        s = str(v or "edge").strip().lower()
        if s not in SUPPORTED_TTS_PROVIDERS:
            return "edge"
        return s

    @field_validator("rate", mode="before")
    @classmethod
    def _clamp_rate(cls, v: Any) -> float:
        try:
            f = float(v)
        except (TypeError, ValueError):
            return 1.0
        return max(0.6, min(1.6, round(f, 2)))

    def effective_voice(self) -> str:
        return resolve_effective_voice(self.provider, self.voice, self.target_lang_code)

    def effective_model(self) -> str:
        m = (self.model or "").strip()
        if m:
            return m
        return PROVIDER_INFO.get(self.provider, {}).get("default_model", "edge-neural")
