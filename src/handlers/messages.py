import io
import re
import asyncio
import logging
from aiogram import Router, types, F, Bot
from src.database.models import async_session
from src.database import repository as repo
from src.services.llm_router import chat
from src.services.kie_api import kie
from src.services import cartesia_tts
from src.handlers.common import is_owner

logger = logging.getLogger(__name__)
router = Router()

def message_context(message: types.Message) -> dict:
    return {
        "chat_id": message.chat.id,
        "message_thread_id": getattr(message, "message_thread_id", None),
    }


# Паттерны для перехвата тегов генерации
IMAGE_TAG_RE = re.compile(r'\[GEN_IMAGE:\s*(.+?)\]', re.IGNORECASE)
MUSIC_TAG_RE = re.compile(r'\[GEN_MUSIC:\s*(.+?)\]', re.IGNORECASE)
EXPLICIT_IMAGE_REQUEST_RE = re.compile(
    r"(сделай|создай|сгенерируй|нарисуй|покажи|хочу|нужн[ао]?|make|create|generate|draw)\s+.{0,40}(фото|картин|изображен|арт|визуал|image|photo|picture|art)",
    re.IGNORECASE | re.DOTALL,
)


async def keep_action(bot: Bot, chat_id: int, action: str, stop_event: asyncio.Event):
    """Повторяет chat_action каждые 4 секунды пока stop_event не установлен."""
    while not stop_event.is_set():
        try:
            await bot.send_chat_action(chat_id, action)
        except Exception:
            pass
        await asyncio.sleep(4)


def strip_tags(text: str) -> str:
    """Убирает теги [GEN_IMAGE:] и [GEN_MUSIC:] из текста для отображения."""
    text = IMAGE_TAG_RE.sub('', text)
    text = MUSIC_TAG_RE.sub('', text)
    return text.strip()


def user_explicitly_requested_image(text: str) -> bool:
    normalized = (text or "").strip()
    if not normalized:
        return False
    return bool(EXPLICIT_IMAGE_REQUEST_RE.search(normalized))


async def process_media_tags(
    bot: Bot,
    chat_id: int,
    reply_text: str,
    image_model: str | None = None,
    music_model: str | None = None,
    allow_image_generation: bool = True,
    message_thread_id: int | None = None,
):
    """
    Ищет теги [GEN_IMAGE: ...] и [GEN_MUSIC: ...] в ответе LLM.
    Автоматически генерирует и отправляет медиа.
    """
    # Обработка изображений
    image_matches = IMAGE_TAG_RE.findall(reply_text) if allow_image_generation else []
    for img_prompt in image_matches:
        img_prompt = img_prompt.strip()
        if not img_prompt:
            continue
        status_msg = await bot.send_message(chat_id, "🎨 Генерирую изображение...", message_thread_id=message_thread_id)
        stop = asyncio.Event()
        action_task = asyncio.create_task(keep_action(bot, chat_id, "upload_photo", stop))
        try:
            image_urls = await kie.generate_images(img_prompt, image_size="16:9", model=image_model)
            stop.set()
            await action_task
            await status_msg.delete()
            if len(image_urls) == 1:
                await bot.send_photo(chat_id, photo=image_urls[0], caption=f"✨ {img_prompt[:200]}", message_thread_id=message_thread_id)
            else:
                media = []
                for index, image_url in enumerate(image_urls[:10]):
                    caption = f"✨ {img_prompt[:200]}" if index == 0 else None
                    media.append(types.InputMediaPhoto(media=image_url, caption=caption))
                await bot.send_media_group(chat_id, media=media, message_thread_id=message_thread_id)
        except Exception as e:
            stop.set()
            await action_task
            await status_msg.edit_text(f"⚠️ Ошибка генерации фото: {str(e)[:300]}")

    # Обработка музыки
    music_matches = MUSIC_TAG_RE.findall(reply_text)
    for music_prompt in music_matches:
        music_prompt = music_prompt.strip()
        if not music_prompt:
            continue
        status_msg = await bot.send_message(chat_id, "🎵 Генерирую музыку...", message_thread_id=message_thread_id)
        stop = asyncio.Event()
        action_task = asyncio.create_task(keep_action(bot, chat_id, "upload_voice", stop))
        try:
            music_url = await kie.generate_music(music_prompt, model=music_model)
            stop.set()
            await action_task
            await status_msg.delete()
            await bot.send_audio(chat_id, audio=music_url, caption=f"🎼 {music_prompt[:200]}", message_thread_id=message_thread_id)
        except Exception as e:
            stop.set()
            await action_task
            await status_msg.edit_text(f"⚠️ Ошибка генерации музыки: {str(e)[:300]}")


@router.message(F.text & ~F.text.startswith("/"))
async def handle_text(message: types.Message, bot: Bot):
    if not is_owner(message.from_user.id): return

    async with async_session() as session:
        user = await repo.get_or_create_user(
            session,
            message.from_user.id,
            chat_id=message.chat.id,
            message_thread_id=getattr(message, "message_thread_id", None),
        )

    # Статус: думаю
    status_msg = await message.reply("🧠 Думаю...")
    stop = asyncio.Event()
    action_task = asyncio.create_task(keep_action(bot, message.chat.id, "typing", stop))

    try:
        reply_text = await chat(
            message.from_user.id,
            user.mode,
            message.text,
            extra_system=user.rp_scenario,
            **message_context(message),
        )
        stop.set()
        await action_task

        # Убираем теги из текста для отображения
        clean_text = strip_tags(reply_text)

        # Отправляем текст
        if user.tts_enabled and clean_text:
            await status_msg.edit_text("🔊 Озвучиваю ответ...")
            stop2 = asyncio.Event()
            action_task2 = asyncio.create_task(keep_action(bot, message.chat.id, "record_voice", stop2))
            try:
                # Cartesia (основной) → ElevenLabs (fallback)
                voice_bytes = None
                try:
                    voice_bytes = await cartesia_tts.synthesize(clean_text, mood="neutral")
                except Exception as e:
                    logger.warning(f"Cartesia TTS failed: {e}, fallback на ElevenLabs...")
                    voice_bytes = await kie.text_to_speech(clean_text, voice_id=user.voice_model)

                if not voice_bytes:
                    raise Exception("Оба TTS провайдера не доступны")

                stop2.set()
                await action_task2
                voice_file = types.BufferedInputFile(voice_bytes, filename="answer.ogg")
                await status_msg.delete()
                await message.reply_voice(voice=voice_file, caption=clean_text[:1024])
            except Exception as e:
                stop2.set()
                await action_task2
                await status_msg.delete()
                await message.reply(f"{clean_text}\n\n⚠️ TTS: {str(e)[:200]}")
        elif clean_text:
            await status_msg.delete()
            await message.reply(clean_text)
        else:
            await status_msg.delete()

        # Обрабатываем теги генерации медиа
        allow_image_generation = user.mode != "ordinary" or user_explicitly_requested_image(message.text)
        await process_media_tags(
            bot,
            message.chat.id,
            reply_text,
            image_model=user.image_model,
            music_model=user.music_model,
            allow_image_generation=allow_image_generation,
            message_thread_id=getattr(message, "message_thread_id", None),
        )

    except Exception as e:
        stop.set()
        await action_task
        await status_msg.edit_text(f"❌ Ошибка: {str(e)[:500]}")


@router.message(F.voice)
async def handle_voice(message: types.Message, bot: Bot):
    if not is_owner(message.from_user.id): return

    status_msg = await message.reply("🎤 Распознаю голос...")
    file_id = message.voice.file_id
    file = await bot.get_file(file_id)
    voice_io = io.BytesIO()
    await bot.download_file(file.file_path, voice_io)
    voice_bytes = voice_io.getvalue()

    try:
        stop = asyncio.Event()
        action_task = asyncio.create_task(keep_action(bot, message.chat.id, "typing", stop))
        transcribed_text = await kie.speech_to_text(voice_bytes)
        stop.set()
        await action_task

        if not transcribed_text:
            return await status_msg.edit_text("❌ Не удалось распознать речь.")

        await status_msg.edit_text(f"🎤 Вы сказали: {transcribed_text}\n\n🧠 Думаю...")

        async with async_session() as session:
            user = await repo.get_or_create_user(
                session,
                message.from_user.id,
                chat_id=message.chat.id,
                message_thread_id=getattr(message, "message_thread_id", None),
            )

        stop2 = asyncio.Event()
        action_task2 = asyncio.create_task(keep_action(bot, message.chat.id, "typing", stop2))
        reply_text = await chat(
            message.from_user.id,
            user.mode,
            transcribed_text,
            extra_system=user.rp_scenario,
            **message_context(message),
        )
        stop2.set()
        await action_task2

        clean_text = strip_tags(reply_text)

        if user.tts_enabled and clean_text:
            await status_msg.edit_text(f"🎤 Вы сказали: {transcribed_text}\n\n🔊 Озвучиваю...")
            stop3 = asyncio.Event()
            action_task3 = asyncio.create_task(keep_action(bot, message.chat.id, "record_voice", stop3))
            try:
                # Cartesia (основной) → ElevenLabs (fallback)
                voice_reply_bytes = await cartesia_tts.synthesize(clean_text, mood="neutral")
                if not voice_reply_bytes:
                    voice_reply_bytes = await kie.text_to_speech(clean_text, voice_id=user.voice_model)
                stop3.set()
                await action_task3
                await status_msg.delete()
                voice_reply_file = types.BufferedInputFile(voice_reply_bytes, filename="answer.ogg")
                await message.reply_voice(voice=voice_reply_file, caption=clean_text[:1024])
            except Exception as e:
                stop3.set()
                await action_task3
                await status_msg.delete()
                await message.reply(f"{clean_text}\n\n⚠️ TTS: {str(e)[:200]}")
        elif clean_text:
            await status_msg.edit_text(f"🎤 Вы сказали: {transcribed_text}")
            await message.reply(clean_text)
        else:
            await status_msg.delete()

        # Обрабатываем теги генерации
        allow_image_generation = user.mode != "ordinary" or user_explicitly_requested_image(transcribed_text)
        await process_media_tags(
            bot,
            message.chat.id,
            reply_text,
            image_model=user.image_model,
            music_model=user.music_model,
            allow_image_generation=allow_image_generation,
            message_thread_id=getattr(message, "message_thread_id", None),
        )

    except Exception as e:
        await status_msg.edit_text(f"❌ Ошибка: {str(e)[:500]}")
