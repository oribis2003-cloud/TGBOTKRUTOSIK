"""Cartesia TTS — Sonic-3 (85ms latency, эмоции, русский язык)."""
import aiohttp
import logging
from src.config import CARTESIA_API_KEY, CARTESIA_VOICE_ID

logger = logging.getLogger(__name__)

# Маппинг настроения на эмоции Cartesia
MOOD_TO_EMOTION = {
    "joyful": "happy",
    "happy": "happy",
    "tense": "anxious",
    "anxious": "anxious",
    "mysterious": "mysterious",
    "mystery": "mysterious",
    "peaceful": "peaceful",
    "calm": "calm",
    "eerie": "scared",
    "scared": "scared",
    "fearful": "scared",
    "romantic": "affectionate",
    "affectionate": "affectionate",
    "angry": "angry",
    "hostile": "angry",
    "aggressive": "angry",
    "sad": "sad",
    "depressed": "sad",
    "excited": "excited",
    "enthusiastic": "excited",
    "surprised": "surprised",
    "curious": "curious",
    "distant": "distant",
    "neutral": "neutral",
}


async def synthesize(
    text: str,
    mood: str = "neutral",
    voice_id: str | None = None,
) -> bytes | None:
    """
    Синтез речи через Cartesia Sonic-3.
    Возвращает WAV-байты или None при ошибке.
    """
    if not text or not CARTESIA_API_KEY:
        logger.warning("Cartesia: нет текста или API-ключа")
        return None

    emotion = MOOD_TO_EMOTION.get(mood.lower(), "neutral")
    target_voice = voice_id or CARTESIA_VOICE_ID

    # Добавляем невербалику
    final_text = text
    if "смеется" in text.lower() or "смех" in text.lower():
        final_text = text + " [laughter]"

    url = "https://api.cartesia.ai/tts/bytes"
    headers = {
        "Cartesia-Version": "2024-06-10",
        "X-API-Key": CARTESIA_API_KEY,
        "Content-Type": "application/json",
    }
    payload = {
        "model_id": "sonic-3",
        "transcript": final_text[:2000],
        "voice": {"mode": "id", "id": target_voice},
        "output_format": {"container": "wav", "encoding": "pcm_s16le", "sample_rate": 44100},
        "language": "ru",
        "_experimental_voice_controls": {
            "speed": "normal",
            "emotion": [emotion],
        },
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                url, headers=headers, json=payload,
                timeout=aiohttp.ClientTimeout(total=15)
            ) as resp:
                if resp.status != 200:
                    err_text = await resp.text()
                    logger.error(f"Cartesia TTS Error {resp.status}: {err_text[:300]}")
                    return None
                return await resp.read()
    except Exception as e:
        logger.error(f"Cartesia TTS Exception: {e}")
        return None
