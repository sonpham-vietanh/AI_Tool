"""Configuration models and curated voice catalog for Flagship Audiobook (TTS) generation."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator


CASTING_ROLES: List[Dict[str, str]] = [
    {"id": "CHAPTER_TITLE", "label": "Tiêu đề chương"},
    {"id": "SUBHEADING", "label": "Đề mục phụ"},
    {"id": "QUOTE", "label": "Trích dẫn"},
    {"id": "DIALOGUE", "label": "Hội thoại nhân vật"},
    {"id": "KEY_TAKEAWAY", "label": "Ý chính / Ghi chú"},
]

_VALID_CASTING_ROLE_IDS = {role["id"] for role in CASTING_ROLES}


from .voice_clones import VIENEU_LOCAL_PRESETS, is_cloned_voice_id

SUPPORTED_TTS_PROVIDERS = (
    "vieneu_local",
    "gemini",
    "vieneu",
    "vbee",
    "azure",
    "fpt",
    "elevenlabs",
    "openai",
    "edge",
    "google_tts",
)


PROVIDER_INFO: Dict[str, Dict[str, Any]] = {
    "vieneu_local": {
        "id": "vieneu_local",
        "label": "🎙️ VieNeu-TTS Nội bộ (Miễn phí 0-Key · 48kHz · Clone Giọng Riêng)",
        "requires_key": False,
        "default_model": "v3-turbo-onnx",
        "models": ["v3-turbo-onnx"],
        "description": "Chạy trực tiếp trên server của bạn (không cần API key, không qua app ngoài): hỗ trợ tải file 5–15 giây để mô phỏng giọng riêng (TVC / giọng thật) + 9 giọng Việt 48kHz chuẩn phòng thu.",
    },
    "gemini": {
        "id": "gemini",
        "label": "Google Gemini 3.8 TTS (9.5/10 · Nhấn nhá cảm xúc · Có Free Tier)",
        "requires_key": True,
        "default_model": "gemini-3.8-flash-tts",
        "models": [
            "gemini-3.8-flash-tts",
            "gemini-3.8-flash-lite-tts",
            "gemini-2.5-flash-preview-tts",
            "gemini-2.5-pro-preview-tts",
        ],
        "description": "Giọng đọc AI biểu cảm hàng đầu từ Google Gemini 3.8 TTS: nhấn nhá tự nhiên, ngắt nhịp có hồn, hỗ trợ chỉ dẫn phong cách đọc. Tự dùng lại Kho 2 (Gemini Key) nếu để trống key riêng.",
    },
    "vieneu": {
        "id": "vieneu",
        "label": "VieNeu v4 Cloud (9.3/10 · Giọng Việt Bắc/Trung/Nam · ~15k–24kđ/cuốn)",
        "requires_key": True,
        "default_model": "tts-1",
        "models": ["tts-1"],
        "description": "Engine sách nói chuyên biệt cho tiếng Việt (api.vieneu.io): giọng kể chuyện tự nhiên 3 miền, đọc mượt từ tiếng Anh xen kẽ, gói nạp trả trước siêu tiết kiệm.",
    },
    "vbee": {
        "id": "vbee",
        "label": "Vbee Studio TTS (9.5/10 · Chuẩn Fonos / Voiz FM · Hỗ trợ SSML)",
        "requires_key": True,
        "default_model": "vbee-studio",
        "models": ["vbee-studio"],
        "description": "Giọng đọc phòng thu thương mại hàng đầu Việt Nam (Ngọc Huyền, Thảo Trinh, Phú Thăng, Minh Hoàng), hỗ trợ SSML ngắt nhịp và điều chỉnh độ nhấn giọng.",
    },
    "azure": {
        "id": "azure",
        "label": "Microsoft Azure Speech Chính Chủ (Miễn phí 500k ký tự/tháng · Full SSML)",
        "requires_key": True,
        "default_model": "azure-neural",
        "models": ["azure-neural"],
        "description": "API chính chủ Microsoft (gói F0 miễn phí ~5 cuốn sách/tháng), giọng Hoài My / Nam Minh / Multilingual HD kèm đầy đủ SSML <break> & <prosody>, không bao giờ bị chặn IP VPS.",
    },
    "fpt": {
        "id": "fpt",
        "label": "FPT.AI TTS v5 (Miễn phí 100k ký tự/tháng · Giọng Việt bản xứ)",
        "requires_key": True,
        "default_model": "fpt-v5",
        "models": ["fpt-v5"],
        "description": "Giọng đọc bản xứ 3 miền của FPT.AI (Ban Mai, Lê Minh, Lan Nhi, Thu Minh, Mỹ An), có sẵn 100.000 ký tự miễn phí mỗi tháng và ổn định tuyệt đối trên VPS.",
    },
    "elevenlabs": {
        "id": "elevenlabs",
        "label": "ElevenLabs v3 / Flash v2.5 (9.2/10 · Kịch tính & Truyền cảm)",
        "requires_key": True,
        "default_model": "eleven_v3",
        "models": ["eleven_v3", "eleven_flash_v2_5", "eleven_turbo_v2_5"],
        "description": "Giọng đọc biểu cảm cao cấp (hỗ trợ tiếng Việt chuẩn trên eleven_v3 & eleven_flash_v2_5, cho phép dán Voice ID tùy chỉnh của bạn).",
    },
    "openai": {
        "id": "openai",
        "label": "OpenAI TTS / Gateway (gpt-4o-mini-tts · Hỗ trợ chỉ dẫn đọc)",
        "requires_key": True,
        "default_model": "gpt-4o-mini-tts",
        "models": ["gpt-4o-mini-tts", "tts-1-hd", "tts-1"],
        "description": "Giọng đọc chuẩn studio của OpenAI (gpt-4o-mini-tts hỗ trợ chỉ dẫn giọng kể chuyện). Tự dùng lại Kho 1 nếu để trống key riêng.",
    },
    "edge": {
        "id": "edge",
        "label": "Edge TTS (Microsoft Neural Miễn phí — tự dự phòng nếu VPS bị bóp)",
        "requires_key": False,
        "default_model": "edge-neural",
        "models": ["edge-neural"],
        "description": "Giọng Neural Hoài My / Nam Minh miễn phí không cần key. Lưu ý: IP máy chủ VPS đôi khi bị Microsoft giới hạn tốc độ; dùng Azure Speech chính chủ để ổn định 100%.",
    },
    "google_tts": {
        "id": "google_tts",
        "label": "Google Voice Dự Phòng (Miễn phí 0-Key · Đã nâng cấp ngắt nhịp)",
        "requires_key": False,
        "default_model": "google-tts",
        "models": ["google-tts"],
        "description": "Giọng Google cơ bản miễn phí không cần key (đã nâng cấp ngắt nghỉ câu/đoạn & hậu kỳ ấm giọng). Khuyên dùng Gemini 3.8 / VieNeu v4 / Vbee / Azure để có giọng kể chuyện truyền cảm nhất.",
    },
}


VOICE_CATALOG: Dict[str, List[Dict[str, str]]] = {
    "vieneu_local": list(VIENEU_LOCAL_PRESETS),
    "gemini": [
        {"id": "Sulafat", "name": "Sulafat (Nữ · Trầm ấm, kể chuyện sách nói — Khuyên dùng)", "lang": "multi", "gender": "female"},
        {"id": "Kore", "name": "Kore (Nữ · Sáng rõ, chuyên nghiệp, sư phạm)", "lang": "multi", "gender": "female"},
        {"id": "Aoede", "name": "Aoede (Nữ · Dịu dàng, truyền cảm, đọc trước khi ngủ)", "lang": "multi", "gender": "female"},
        {"id": "Leda", "name": "Leda (Nữ · Trẻ trung, gần gũi)", "lang": "multi", "gender": "female"},
        {"id": "Zephyr", "name": "Zephyr (Nữ · Tươi sáng, giàu năng lượng)", "lang": "multi", "gender": "female"},
        {"id": "Charon", "name": "Charon (Nam · Trầm ấm, học thuật, chững chạc)", "lang": "multi", "gender": "male"},
        {"id": "Puck", "name": "Puck (Nam · Tự nhiên, cuốn hút)", "lang": "multi", "gender": "male"},
        {"id": "Orus", "name": "Orus (Nam · Đĩnh đạc, rõ chữ)", "lang": "multi", "gender": "male"},
        {"id": "Fenrir", "name": "Fenrir (Nam · Mạnh mẽ, hùng biện)", "lang": "multi", "gender": "male"},
    ],
    "vieneu": [
        {"id": "duyen-ha-my", "name": "Duyên Hà My (Nữ · Kể chuyện tự nhiên, truyền cảm)", "lang": "vi", "gender": "female"},
        {"id": "ngoc-huyen", "name": "Ngọc Huyền (Nữ · Miền Bắc — Dịu dàng, chuẩn sách nói)", "lang": "vi", "gender": "female"},
        {"id": "truc-ly", "name": "Trúc Ly (Nữ · Miền Bắc — Rõ ràng, tự nhiên)", "lang": "vi", "gender": "female"},
        {"id": "my-duyen", "name": "Mỹ Duyên (Nữ · Miền Nam — Đọc truyện ấm áp)", "lang": "vi", "gender": "female"},
        {"id": "hai-dang", "name": "Hải Đăng (Nam · Miền Bắc — Trầm ấm, hiện đại)", "lang": "vi", "gender": "male"},
        {"id": "thien-minh", "name": "Thiện Minh (Nam · Miền Bắc — Phong cách kể chuyện)", "lang": "vi", "gender": "male"},
        {"id": "duc-tri", "name": "Đức Trí (Nam · Miền Nam — Đọc sách truyền cảm)", "lang": "vi", "gender": "male"},
        {"id": "quang-son", "name": "Quang Sơn (Nam · Miền Trung — Tự nhiên)", "lang": "vi", "gender": "male"},
    ],
    "vbee": [
        {"id": "hn_female_ngochuyen_full_48k-fhg", "name": "Ngọc Huyền (Nữ · Hà Nội — Ấm áp chuẩn Fonos)", "lang": "vi", "gender": "female"},
        {"id": "sg_female_thaotrinh_full_48k-fhg", "name": "Thảo Trinh (Nữ · Sài Gòn — Nhẹ nhàng, truyền cảm)", "lang": "vi", "gender": "female"},
        {"id": "hn_male_phuthang_news_48k-fhg", "name": "Phú Thăng (Nam · Hà Nội — Chững chạc, rõ chữ)", "lang": "vi", "gender": "male"},
        {"id": "sg_male_minhhoang_full_48k-fhg", "name": "Minh Hoàng (Nam · Sài Gòn — Trầm ấm, kể chuyện)", "lang": "vi", "gender": "male"},
        {"id": "hue_female_huonggiang_full_48k-fhg", "name": "Hương Giang (Nữ · Huế — Ngọt ngào, sâu lắng)", "lang": "vi", "gender": "female"},
    ],
    "azure": [
        {"id": "vi-VN-HoaiMyNeural", "name": "Hoài My (Nữ · Tiếng Việt — Ấm áp, hỗ trợ SSML)", "lang": "vi", "gender": "female"},
        {"id": "vi-VN-NamMinhNeural", "name": "Nam Minh (Nam · Tiếng Việt — Trầm ấm, hỗ trợ SSML)", "lang": "vi", "gender": "male"},
        {"id": "en-US-AvaMultilingualNeural", "name": "Ava Multilingual HD (Nữ · Đa ngôn ngữ tự nhấn nhá)", "lang": "multi", "gender": "female"},
        {"id": "en-US-AndrewMultilingualNeural", "name": "Andrew Multilingual HD (Nam · Đa ngôn ngữ trầm ấm)", "lang": "multi", "gender": "male"},
    ],
    "fpt": [
        {"id": "banmai", "name": "Ban Mai (Nữ · Miền Bắc — Dịu dàng, chuẩn đọc sách)", "lang": "vi", "gender": "female"},
        {"id": "thuminh", "name": "Thu Minh (Nữ · Miền Bắc — Sáng rõ, sư phạm)", "lang": "vi", "gender": "female"},
        {"id": "lannhi", "name": "Lan Nhi (Nữ · Miền Nam — Tự nhiên, gần gũi)", "lang": "vi", "gender": "female"},
        {"id": "linhsan", "name": "Linh San (Nữ · Miền Nam — Nhẹ nhàng)", "lang": "vi", "gender": "female"},
        {"id": "myan", "name": "Mỹ An (Nữ · Miền Trung — Truyền cảm)", "lang": "vi", "gender": "female"},
        {"id": "leminh", "name": "Lê Minh (Nam · Miền Bắc — Trầm ấm, mạch lạc)", "lang": "vi", "gender": "male"},
        {"id": "giahuy", "name": "Gia Huy (Nam · Miền Trung — Chững chạc)", "lang": "vi", "gender": "male"},
    ],
    "elevenlabs": [
        {"id": "21m00Tcm4TlvDq8ikWAM", "name": "Rachel (Nữ · Ấm áp, đọc sách)", "lang": "multi", "gender": "female"},
        {"id": "EXAVITQu4vr4xnSDxMaL", "name": "Sarah (Nữ · Nhẹ nhàng, rõ ràng)", "lang": "multi", "gender": "female"},
        {"id": "pNInz6obpgDQGcFmaJgB", "name": "Adam (Nam · Trầm ấm, kể chuyện)", "lang": "multi", "gender": "male"},
        {"id": "ErXwobaYiN019PkySvjV", "name": "Antoni (Nam · Tự nhiên)", "lang": "multi", "gender": "male"},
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
    "edge": [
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
        {"id": "zh-CN-XiaoxiaoNeural", "name": "Xiaoxiao (女 · 中文)", "lang": "zh", "gender": "female"},
        {"id": "zh-CN-YunxiNeural", "name": "Yunxi (男 · 中文)", "lang": "zh", "gender": "male"},
        {"id": "ja-JP-NanamiNeural", "name": "Nanami (女性 · 日本語)", "lang": "ja", "gender": "female"},
        {"id": "ko-KR-SunHiNeural", "name": "SunHi (여성 · 한국어)", "lang": "ko", "gender": "female"},
        {"id": "fr-FR-DeniseNeural", "name": "Denise (Femme · Français)", "lang": "fr", "gender": "female"},
        {"id": "de-DE-KatjaNeural", "name": "Katja (Weiblich · Deutsch)", "lang": "de", "gender": "female"},
        {"id": "es-ES-ElviraNeural", "name": "Elvira (Mujer · Español)", "lang": "es", "gender": "female"},
    ],
    "google_tts": [
        {"id": "vi", "name": "Tiếng Việt (Nữ · Cơ bản dự phòng, có ngắt nhịp)", "lang": "vi", "gender": "female"},
        {"id": "en", "name": "English (Clear Standard Narrator)", "lang": "en", "gender": "female"},
        {"id": "zh-CN", "name": "中文 (Standard Mandarin)", "lang": "zh", "gender": "female"},
        {"id": "ja", "name": "日本語 (Standard Japanese)", "lang": "ja", "gender": "female"},
        {"id": "ko", "name": "한국어 (Standard Korean)", "lang": "ko", "gender": "female"},
        {"id": "fr", "name": "Français (Standard French)", "lang": "fr", "gender": "female"},
        {"id": "de", "name": "Deutsch (Standard German)", "lang": "de", "gender": "female"},
        {"id": "es", "name": "Español (Standard Spanish)", "lang": "es", "gender": "female"},
    ],
}


DEFAULT_VOICES_BY_PROVIDER: Dict[str, str] = {
    "vieneu_local": "Ngọc Huyền",
    "gemini": "Sulafat",
    "vieneu": "duyen-ha-my",
    "vbee": "hn_female_ngochuyen_full_48k-fhg",
    "azure": "vi-VN-HoaiMyNeural",
    "fpt": "banmai",
    "elevenlabs": "21m00Tcm4TlvDq8ikWAM",
    "openai": "nova",
    "edge": "vi-VN-HoaiMyNeural",
    "google_tts": "vi",
}


def resolve_default_voice(provider: str, target_lang_code: str = "vi") -> str:
    prov = (provider or "edge").strip().lower()
    lang = (target_lang_code or "vi").split("-")[0].strip().lower()
    if prov in ("google_tts", "edge", "azure"):
        for v in VOICE_CATALOG.get(prov, []):
            if v["lang"] == lang:
                return v["id"]
        return DEFAULT_VOICES_BY_PROVIDER.get(prov, "vi-VN-HoaiMyNeural")
    return DEFAULT_VOICES_BY_PROVIDER.get(prov, "Sulafat")


_CUSTOM_VOICE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,79}$")


def resolve_effective_voice(provider: str, voice: str, target_lang_code: str = "vi") -> str:
    """Return a valid voice for the given provider, falling back cleanly if mismatched."""
    prov = (provider or "edge").strip().lower()
    v = (voice or "").strip()
    if not v:
        return resolve_default_voice(prov, target_lang_code)
    known = {item["id"] for item in VOICE_CATALOG.get(prov, [])}
    if v in known:
        return v
    # Reject known catalog voices belonging exclusively to another provider
    other_known = {
        item["id"]
        for other_prov, items in VOICE_CATALOG.items()
        if other_prov != prov
        for item in items
    }
    if v in other_known:
        return resolve_default_voice(prov, target_lang_code)
    # Allow custom provider voice IDs (cloned voices, custom Voice Design IDs, custom Azure/Edge voices)
    if prov == "vieneu_local":
        if is_cloned_voice_id(v):
            return v
        if "Neural" not in v and len(v) <= 64 and not any(ch in v for ch in ("/", "\\", "\n", "\r")):
            return v
    if prov in ("edge", "azure") and ("Neural" in v or bool(_CUSTOM_VOICE_ID_RE.fullmatch(v))):
        return v
    if prov == "elevenlabs" and len(v) >= 8 and bool(_CUSTOM_VOICE_ID_RE.fullmatch(v)) and "Neural" not in v:
        return v
    if prov == "gemini" and (
        v.startswith("voice_")
        or ("Neural" not in v and bool(_CUSTOM_VOICE_ID_RE.fullmatch(v)))
    ):
        return v
    if prov == "openai" and "Neural" not in v and bool(_CUSTOM_VOICE_ID_RE.fullmatch(v)):
        return v
    if prov in ("vieneu", "vbee", "fpt") and "Neural" not in v and bool(_CUSTOM_VOICE_ID_RE.fullmatch(v)):
        return v
    return resolve_default_voice(prov, target_lang_code)


class AudiobookConfig(BaseModel):
    provider: str = Field(default="edge")
    voice: str = Field(default="vi-VN-HoaiMyNeural")
    model: str = Field(default="")
    api_key: str = Field(default="")
    base_url: str = Field(default="")
    azure_region: str = Field(default="eastasia")
    vbee_app_id: str = Field(default="")
    rate: float = Field(default=0.95, ge=0.6, le=1.6)
    pitch: str = Field(default="+0Hz")
    target_lang_code: str = Field(default="vi")
    clean_script: bool = Field(default=True)
    strip_citations: bool = Field(default=False)
    strip_english_gloss: bool = Field(default=False)
    announce_chapters: bool = Field(default=True)
    narration_mood: str = Field(default="storytelling")
    pacing: str = Field(default="standard")
    mastering: str = Field(default="studio")
    chapter_chime: bool = Field(default=True)
    intro_outro: bool = Field(default=False)
    export_m4b: bool = Field(default=True)
    export_chapter_zip: bool = Field(default=True)
    chapter_indices: Optional[List[int]] = Field(default=None)
    resume: bool = Field(default=True)
    generate_sync: bool = Field(default=True)
    concurrency: int = Field(default=4, ge=1, le=8)
    style_instruction: str = Field(default="")
    voice_casting: Dict[str, str] = Field(default_factory=dict)
    pronunciation_dict: List[Dict[str, str]] = Field(default_factory=list)

    @field_validator("voice_casting", mode="before")
    @classmethod
    def _norm_voice_casting(cls, v: Any) -> Dict[str, str]:
        if not isinstance(v, dict):
            return {}
        out: Dict[str, str] = {}
        for raw_k, raw_val in v.items():
            k = str(raw_k or "").strip().upper()
            val = str(raw_val or "").strip()
            if k in _VALID_CASTING_ROLE_IDS and val:
                out[k] = val
        return out

    @field_validator("pronunciation_dict", mode="before")
    @classmethod
    def _norm_pronunciation_dict(cls, v: Any) -> List[Dict[str, str]]:
        if not isinstance(v, list):
            return []
        seen: Dict[str, int] = {}
        out: List[Dict[str, str]] = []
        for item in v:
            if not isinstance(item, dict):
                continue
            term = str(item.get("term") if item.get("term") is not None else item.get("src") or "").strip()
            spoken = str(item.get("spoken") if item.get("spoken") is not None else item.get("dst") or "").strip()
            if not term or not spoken:
                continue
            entry = {"term": term, "spoken": spoken}
            if term in seen:
                out[seen[term]] = entry
            else:
                seen[term] = len(out)
                out.append(entry)
        return out

    @field_validator("provider", mode="before")
    @classmethod
    def _norm_provider(cls, v: Any) -> str:
        s = str(v or "edge").strip().lower()
        if s not in SUPPORTED_TTS_PROVIDERS:
            return "edge"
        return s

    @field_validator("narration_mood", mode="before")
    @classmethod
    def _norm_mood(cls, v: Any) -> str:
        s = str(v or "storytelling").strip().lower()
        return s if s in ("storytelling", "educational", "focus", "bedtime") else "storytelling"

    @field_validator("pacing", mode="before")
    @classmethod
    def _norm_pacing(cls, v: Any) -> str:
        s = str(v or "standard").strip().lower()
        return s if s in ("relaxed", "standard", "brisk") else "standard"

    @field_validator("mastering", mode="before")
    @classmethod
    def _norm_mastering(cls, v: Any) -> str:
        s = str(v or "studio").strip().lower()
        return s if s in ("studio", "fast", "off") else "studio"

    @field_validator("rate", mode="before")
    @classmethod
    def _clamp_rate(cls, v: Any) -> float:
        try:
            f = float(v)
        except (TypeError, ValueError):
            return 0.95
        return max(0.6, min(1.6, round(f, 2)))

    def effective_voice(self) -> str:
        return resolve_effective_voice(self.provider, self.voice, self.target_lang_code)

    def voice_for_role(self, kind: str) -> str:
        k = (kind or "").strip().upper()
        cast_voice = (self.voice_casting.get(k) or "").strip()
        if cast_voice:
            return resolve_effective_voice(self.provider, cast_voice, self.target_lang_code)
        return self.effective_voice()

    def effective_model(self) -> str:
        m = (self.model or "").strip()
        if m:
            return m
        return PROVIDER_INFO.get(self.provider, {}).get("default_model", "edge-neural")

    def audio_fingerprint(self) -> str:
        """Stable config fingerprint for chapter-level resume cache validation."""
        parts = [
            "v2",
            self.provider,
            self.effective_model(),
            self.effective_voice(),
            f"{self.rate:.2f}",
            self.pitch,
            self.narration_mood,
            self.pacing,
            self.mastering,
            str(bool(self.chapter_chime)),
            str(bool(self.clean_script)),
            str(bool(self.strip_citations)),
            str(bool(self.strip_english_gloss)),
            str(bool(self.announce_chapters)),
        ]
        if self.intro_outro:
            parts.append("intro_outro=1")
        if self.voice_casting or self.pronunciation_dict:
            if self.voice_casting:
                parts.append(
                    "cast="
                    + json.dumps(
                        sorted(self.voice_casting.items()),
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                )
            if self.pronunciation_dict:
                norm_pd = sorted(
                    ((e.get("term", ""), e.get("spoken", "")) for e in self.pronunciation_dict),
                    key=lambda x: (x[0], x[1]),
                )
                parts.append(
                    "pron="
                    + json.dumps(norm_pd, ensure_ascii=False, separators=(",", ":"))
                )
        raw = "|".join(parts)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
