import os
import hashlib
import hmac
from dotenv import load_dotenv
from urllib.parse import urlencode

load_dotenv()


def _env_str(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _env_int(name: str, default: int = 0) -> int:
    raw_value = os.getenv(name, str(default)).strip()
    try:
        return int(raw_value)
    except ValueError as exc:
        raise RuntimeError(f"Environment variable {name} must be an integer, got: {raw_value!r}") from exc

TG_BOT_TOKEN: str = _env_str("TG_BOT_TOKEN")
XAI_API_KEY: str = _env_str("XAI_API_KEY")
FIREWORKS_API_KEY: str = _env_str("FIREWORKS_API_KEY")
KIE_API_KEY: str = _env_str("KIE_API_KEY")
CARTESIA_API_KEY: str = _env_str("CARTESIA_API_KEY")
CARTESIA_VOICE_ID: str = _env_str("CARTESIA_VOICE_ID", "2b3bb17d-26b9-421f-b8ca-1dd92332279f")
OWNER_ID: int = _env_int("OWNER_ID", 0)
WEBAPP_BASE_URL: str = _env_str("WEBAPP_BASE_URL", "http://127.0.0.1:8081")
WEBAPP_SECRET: str = _env_str("WEBAPP_SECRET", "dev-chronos-webapp-secret")
KIE_CALLBACK_URL: str = _env_str("KIE_CALLBACK_URL", "https://example.com/kie-callback")

# --- Provider model IDs / backend profiles ---
# xAI: safer default is a fast non-reasoning profile for lower latency.
GROK_MODEL = _env_str("GROK_MODEL", "grok-4-1-fast-non-reasoning")
GROK_WEB_MODEL = _env_str("GROK_WEB_MODEL", "grok-4-1-fast-non-reasoning")
QWEN_MODEL = _env_str("QWEN_MODEL", "accounts/fireworks/models/qwen3p6-plus")

# Kie / WaveSpeed-compatible backend model ids.
IMAGE_BACKEND_MODEL = _env_str("IMAGE_BACKEND_MODEL", "grok-imagine/text-to-image")
IMAGE_BACKEND_MODEL_NANO = _env_str("IMAGE_BACKEND_MODEL_NANO", "google/nano-banana")
MUSIC_BACKEND_MODEL = _env_str("MUSIC_BACKEND_MODEL", "ai-music-api/generate")
TTS_BACKEND_MODEL = _env_str("TTS_BACKEND_MODEL", "elevenlabs/text-to-dialogue-v3")
TTS_BACKEND_VOICE_MODEL = _env_str("TTS_BACKEND_VOICE_MODEL", "eleven_multilingual_v3")
VOICE_DEFAULT_ID = _env_str("VOICE_DEFAULT_ID", "Rachel")

# --- API Endpoints ---
XAI_BASE_URL = "https://api.x.ai/v1"
FIREWORKS_BASE_URL = "https://api.fireworks.ai/inference/v1"
KIE_BASE_URL = "https://api.kie.ai/api/v1"

# --- Режимы ---
MODE_ORDINARY = "ordinary"
MODE_RP = "rp"
MODE_LABELS = {
    MODE_ORDINARY: "Чат",
    MODE_RP: "История",
}

TEXT_MODEL_OPTIONS = {
    "qwen": QWEN_MODEL,
    "grok": GROK_MODEL,
}
TEXT_MODEL_LABELS = {
    "qwen": "Qwen",
    "grok": "Grok",
}

IMAGE_MODEL_OPTIONS = {
    "grok-imagine": IMAGE_BACKEND_MODEL,
    "nano-banana": IMAGE_BACKEND_MODEL_NANO,
}
IMAGE_MODEL_LABELS = {
    "grok-imagine": "Grok Imagine",
    "nano-banana": "Nano Banana",
}

VOICE_MODEL_OPTIONS = {
    "rachel": "Rachel",
    "bella": "Bella",
    "adam": "Adam",
}
VOICE_MODEL_LABELS = {
    "rachel": "Rachel",
    "bella": "Bella",
    "adam": "Adam",
}

MUSIC_MODEL_OPTIONS = {
    "wavespeed-auto": MUSIC_BACKEND_MODEL,
    "suno-5.5": MUSIC_BACKEND_MODEL,  # legacy alias for older local profiles
}
MUSIC_MODEL_LABELS = {
    "wavespeed-auto": "WaveSpeed Auto",
    "suno-5.5": "Suno 5.5 (legacy)",
}

WEB_ACCESS_OPTIONS = {"off", "ask", "read"}
WEB_ACCESS_LABELS = {
    "off": "Выключен",
    "ask": "Спрашивать",
    "read": "Read-only",
}
RP_REALISM_OPTIONS = {"grounded", "balanced", "cinematic"}
RP_REALISM_LABELS = {
    "grounded": "Grounded",
    "balanced": "Balanced",
    "cinematic": "Cinematic",
}
RP_STYLE_OPTIONS = {"cinematic", "literary", "fast"}
RP_STYLE_LABELS = {
    "cinematic": "Cinematic",
    "literary": "Literary",
    "fast": "Fast",
}

SETTINGS_SELECT_OPTIONS = {
    "mode": {MODE_ORDINARY, MODE_RP},
    "ordinary_text_model": set(TEXT_MODEL_OPTIONS.keys()),
    "rp_text_model": set(TEXT_MODEL_OPTIONS.keys()),
    "image_model": set(IMAGE_MODEL_OPTIONS.keys()),
    "voice_model": set(VOICE_MODEL_OPTIONS.keys()),
    "music_model": set(MUSIC_MODEL_OPTIONS.keys()),
    "web_access_mode": set(WEB_ACCESS_OPTIONS),
    "rp_realism": set(RP_REALISM_OPTIONS),
    "rp_style": set(RP_STYLE_OPTIONS),
}


def build_webapp_url(user_id: int, token: str) -> str:
    query = urlencode({"uid": user_id, "token": token})
    return f"{WEBAPP_BASE_URL.rstrip('/')}/?{query}"


def build_webapp_token(user_id: int) -> str:
    return hmac.new(WEBAPP_SECRET.encode("utf-8"), str(user_id).encode("utf-8"), hashlib.sha256).hexdigest()


def validate_setting_value(key: str, value):
    if key == "tts_enabled":
        return value if isinstance(value, bool) else None

    if key == "rp_scenario":
        if value is None:
            return ""
        if not isinstance(value, str):
            return None
        return value.strip()[:4000]

    allowed_values = SETTINGS_SELECT_OPTIONS.get(key)
    if not allowed_values or not isinstance(value, str):
        return None

    normalized = value.strip()
    if normalized not in allowed_values:
        return None
    return normalized


def option_label(group: str, key: str) -> str:
    label_maps = {
        "mode": MODE_LABELS,
        "text": TEXT_MODEL_LABELS,
        "image": IMAGE_MODEL_LABELS,
        "voice": VOICE_MODEL_LABELS,
        "music": MUSIC_MODEL_LABELS,
        "web": WEB_ACCESS_LABELS,
        "rp_realism": RP_REALISM_LABELS,
        "rp_style": RP_STYLE_LABELS,
    }
    return label_maps.get(group, {}).get(key, key)


def webapp_enabled() -> bool:
    return WEBAPP_BASE_URL.lower().startswith("https://")


def validate_runtime_config() -> None:
    missing = []
    for key, value in {
        "TG_BOT_TOKEN": TG_BOT_TOKEN,
        "OWNER_ID": str(OWNER_ID),
        "WEBAPP_BASE_URL": WEBAPP_BASE_URL,
        "WEBAPP_SECRET": WEBAPP_SECRET,
    }.items():
        if not value:
            missing.append(key)

    if missing:
        keys = ", ".join(missing)
        raise RuntimeError(
            f"Missing required environment variables: {keys}. "
            "Copy .env.example, fill the values, and set the same variables in Railway."
        )

    if WEBAPP_SECRET == "dev-chronos-webapp-secret":
        raise RuntimeError(
            "WEBAPP_SECRET still uses the default development value. "
            "Set a long random secret before deploying."
        )
