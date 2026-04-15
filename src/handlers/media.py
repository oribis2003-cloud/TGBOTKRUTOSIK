import asyncio
from aiogram import Router, types, F, Bot
from aiogram.filters import Command
from aiogram.filters.base import Filter
from aiogram.utils.keyboard import InlineKeyboardBuilder
from src.database.models import async_session
from src.database import repository as repo
from src.services.kie_api import kie
from src.handlers.common import is_owner
from src.handlers.messages import keep_action
from src.services.llm_router import build_music_generation_prompt, plan_music_request

router = Router()
music_wizard_state: dict[int, dict] = {}


def message_context(message: types.Message) -> dict:
    return {
        "chat_id": message.chat.id,
        "message_thread_id": getattr(message, "message_thread_id", None),
    }

MUSIC_GENRE_OPTIONS = {
    "lofi": "Lo-fi",
    "electro_house": "Electro House",
    "ambient": "Ambient",
    "cinematic": "Cinematic",
    "phonk": "Phonk",
    "indie_pop": "Indie Pop",
}

MUSIC_MOOD_OPTIONS = {
    "warm": "Тёплое",
    "melancholic": "Меланхоличное",
    "tense": "Тревожное",
    "romantic": "Романтичное",
    "dreamy": "Мечтательное",
    "dark": "Тёмное",
}

MUSIC_VOCAL_OPTIONS = {
    "instrumental": "Инструментал",
    "song": "С вокалом",
}


class MusicWizardIdeaFilter(Filter):
    async def __call__(self, message: types.Message) -> bool:
        state = music_wizard_state.get(message.from_user.id)
        if not state:
            return False
        if state.get("step") != "idea":
            return False
        text = (message.text or "").strip()
        return bool(text) and not text.startswith("/")


def _music_wizard_keyboard(step: str, current: dict | None = None):
    current = current or {}
    builder = InlineKeyboardBuilder()

    if step == "genre":
        for key, label in MUSIC_GENRE_OPTIONS.items():
            prefix = "✅ " if current.get("genre") == key else ""
            builder.row(types.InlineKeyboardButton(text=f"{prefix}{label}", callback_data=f"musicwiz_genre_{key}"))
    elif step == "mood":
        for key, label in MUSIC_MOOD_OPTIONS.items():
            prefix = "✅ " if current.get("mood") == key else ""
            builder.row(types.InlineKeyboardButton(text=f"{prefix}{label}", callback_data=f"musicwiz_mood_{key}"))
    elif step == "vocal":
        for key, label in MUSIC_VOCAL_OPTIONS.items():
            prefix = "✅ " if current.get("vocal_mode") == key else ""
            builder.row(types.InlineKeyboardButton(text=f"{prefix}{label}", callback_data=f"musicwiz_vocal_{key}"))

    if step in {"mood", "vocal"}:
        prev_step = "genre" if step == "mood" else "mood"
        builder.row(types.InlineKeyboardButton(text="⬅️ Назад", callback_data=f"musicwiz_back_{prev_step}"))
    builder.row(types.InlineKeyboardButton(text="✖️ Отмена", callback_data="musicwiz_cancel"))
    return builder.as_markup()


def _music_wizard_text(step: str, state: dict | None = None) -> str:
    state = state or {}
    if step == "genre":
        return (
            "🎵 Настройка трека\n\n"
            "Шаг 1 из 4: выбери жанр.\n"
            "Потом мы зададим настроение, тип трека и идею."
        )
    if step == "mood":
        genre = MUSIC_GENRE_OPTIONS.get(state.get("genre"), state.get("genre", "—"))
        return (
            "🎵 Настройка трека\n\n"
            f"Жанр: `{genre}`\n\n"
            "Шаг 2 из 4: выбери настроение."
        )
    if step == "vocal":
        genre = MUSIC_GENRE_OPTIONS.get(state.get("genre"), state.get("genre", "—"))
        mood = MUSIC_MOOD_OPTIONS.get(state.get("mood"), state.get("mood", "—"))
        return (
            "🎵 Настройка трека\n\n"
            f"Жанр: `{genre}`\n"
            f"Настроение: `{mood}`\n\n"
            "Шаг 3 из 4: это инструментал или песня с вокалом?"
        )
    if step == "idea":
        genre = MUSIC_GENRE_OPTIONS.get(state.get("genre"), state.get("genre", "—"))
        mood = MUSIC_MOOD_OPTIONS.get(state.get("mood"), state.get("mood", "—"))
        vocal = MUSIC_VOCAL_OPTIONS.get(state.get("vocal_mode"), state.get("vocal_mode", "—"))
        return (
            "🎵 Настройка трека\n\n"
            f"Жанр: `{genre}`\n"
            f"Настроение: `{mood}`\n"
            f"Тип: `{vocal}`\n\n"
            "Шаг 4 из 4: пришли одним сообщением идею трека.\n\n"
            "Примеры:\n"
            "• ночной город и одиночество\n"
            "• тревожная сцена допроса\n"
            "• текст про человека, который устал, но не сдаётся"
        )
    return "🎵 Настройка трека"


def _build_music_request_from_wizard(state: dict, idea_text: str) -> str:
    genre = MUSIC_GENRE_OPTIONS.get(state.get("genre"), state.get("genre", "music"))
    mood = MUSIC_MOOD_OPTIONS.get(state.get("mood"), state.get("mood", "atmospheric"))
    vocal_mode = state.get("vocal_mode", "instrumental")

    if vocal_mode == "song":
        return (
            f"Сделай песню с вокалом. Жанр: {genre}. "
            f"Настроение: {mood}. "
            f"Нужен сильный припев и внятная структура куплетов. "
            f"Идея или черновик текста: {idea_text}"
        )

    return (
        f"Сделай инструментальный трек. Жанр: {genre}. "
        f"Настроение: {mood}. "
        f"Сцена или идея: {idea_text}"
    )


async def _generate_music_from_request(message: types.Message, bot: Bot, user_id: int, prompt: str):
    msg = await message.answer("🎵 Собираю трек: сначала подготовлю структуру, потом отправлю в генерацию.")
    stop = asyncio.Event()
    action_task = asyncio.create_task(keep_action(bot, message.chat.id, "upload_voice", stop))

    try:
        async with async_session() as session:
            user = await repo.get_or_create_user(session, user_id, **message_context(message))
        plan = await plan_music_request(prompt)
        generation_prompt = build_music_generation_prompt(plan)
        music_url = await kie.generate_music(generation_prompt, model=user.music_model)
        stop.set()
        await action_task
        await msg.delete()
        caption_lines = [
            f"🎼 {plan['title']}",
            f"Режим: {'песня' if plan['mode'] == 'song' else 'инструментал'}",
            f"Идея: {plan['summary']}",
        ]
        if plan["mode"] == "song" and plan.get("lyrics"):
            preview = plan["lyrics"].splitlines()
            preview_text = "\n".join(line for line in preview[:6] if line.strip())[:500]
            if preview_text:
                caption_lines.append("")
                caption_lines.append("Фрагмент текста:")
                caption_lines.append(preview_text)
        await bot.send_audio(
            message.chat.id,
            audio=music_url,
            caption="\n".join(caption_lines)[:1024],
            message_thread_id=getattr(message, "message_thread_id", None),
        )
    except Exception as e:
        stop.set()
        await action_task
        await msg.edit_text(f"❌ Ошибка генерации музыки: {str(e)[:500]}")


@router.message(Command("image"))
async def cmd_image(message: types.Message, bot: Bot):
    if not is_owner(message.from_user.id): return

    prompt = message.text.replace("/image", "").strip()
    if not prompt:
        return await message.answer("Использование: `/image [описание картинки]`", parse_mode="Markdown")

    msg = await message.answer("🎨 Генерирую изображение...")
    stop = asyncio.Event()
    action_task = asyncio.create_task(keep_action(bot, message.chat.id, "upload_photo", stop))

    try:
        async with async_session() as session:
            user = await repo.get_or_create_user(session, message.from_user.id, **message_context(message))
        image_urls = await kie.generate_images(prompt, model=user.image_model)
        stop.set()
        await action_task
        await msg.delete()
        if len(image_urls) == 1:
            await bot.send_photo(
                message.chat.id,
                photo=image_urls[0],
                caption=f"✨ {prompt}",
                message_thread_id=getattr(message, "message_thread_id", None),
            )
        else:
            media = []
            for index, image_url in enumerate(image_urls[:10]):
                caption = f"✨ {prompt}" if index == 0 else None
                media.append(types.InputMediaPhoto(media=image_url, caption=caption))
            await bot.send_media_group(message.chat.id, media=media, message_thread_id=getattr(message, "message_thread_id", None))
    except Exception as e:
        stop.set()
        await action_task
        await msg.edit_text(f"❌ Ошибка генерации фото: {str(e)[:500]}")


@router.message(Command("music"))
async def cmd_music(message: types.Message, bot: Bot):
    if not is_owner(message.from_user.id): return

    prompt = message.text.replace("/music", "").strip()
    if not prompt:
        music_wizard_state[message.from_user.id] = {"step": "genre"}
        return await message.answer(
            _music_wizard_text("genre"),
            parse_mode="Markdown",
            reply_markup=_music_wizard_keyboard("genre"),
        )

    await _generate_music_from_request(message, bot, message.from_user.id, prompt)


@router.message(Command("music_cancel"))
async def cmd_music_cancel(message: types.Message):
    if not is_owner(message.from_user.id):
        return
    music_wizard_state.pop(message.from_user.id, None)
    await message.answer("🎵 Музыкальная настройка отменена.")


@router.callback_query(F.data.startswith("musicwiz_genre_"))
async def callback_musicwiz_genre(callback: types.CallbackQuery):
    key = callback.data.replace("musicwiz_genre_", "")
    if key not in MUSIC_GENRE_OPTIONS:
        await callback.answer("Неизвестный жанр", show_alert=True)
        return
    state = music_wizard_state.get(callback.from_user.id, {})
    state.update({"genre": key, "step": "mood"})
    music_wizard_state[callback.from_user.id] = state
    await callback.answer(f"Жанр: {MUSIC_GENRE_OPTIONS[key]}")
    await callback.message.edit_text(
        _music_wizard_text("mood", state),
        parse_mode="Markdown",
        reply_markup=_music_wizard_keyboard("mood", state),
    )


@router.callback_query(F.data.startswith("musicwiz_mood_"))
async def callback_musicwiz_mood(callback: types.CallbackQuery):
    key = callback.data.replace("musicwiz_mood_", "")
    if key not in MUSIC_MOOD_OPTIONS:
        await callback.answer("Неизвестное настроение", show_alert=True)
        return
    state = music_wizard_state.get(callback.from_user.id, {})
    state.update({"mood": key, "step": "vocal"})
    music_wizard_state[callback.from_user.id] = state
    await callback.answer(f"Настроение: {MUSIC_MOOD_OPTIONS[key]}")
    await callback.message.edit_text(
        _music_wizard_text("vocal", state),
        parse_mode="Markdown",
        reply_markup=_music_wizard_keyboard("vocal", state),
    )


@router.callback_query(F.data.startswith("musicwiz_vocal_"))
async def callback_musicwiz_vocal(callback: types.CallbackQuery):
    key = callback.data.replace("musicwiz_vocal_", "")
    if key not in MUSIC_VOCAL_OPTIONS:
        await callback.answer("Неизвестный тип", show_alert=True)
        return
    state = music_wizard_state.get(callback.from_user.id, {})
    state.update({"vocal_mode": key, "step": "idea"})
    music_wizard_state[callback.from_user.id] = state
    await callback.answer(f"Тип: {MUSIC_VOCAL_OPTIONS[key]}")
    await callback.message.edit_text(
        _music_wizard_text("idea", state),
        parse_mode="Markdown",
        reply_markup=_music_wizard_keyboard("vocal", state),
    )
    await callback.message.answer("✍️ Теперь пришли идею трека одним сообщением.")


@router.callback_query(F.data.startswith("musicwiz_back_"))
async def callback_musicwiz_back(callback: types.CallbackQuery):
    step = callback.data.replace("musicwiz_back_", "")
    state = music_wizard_state.get(callback.from_user.id, {})
    if step not in {"genre", "mood"}:
        await callback.answer("Шаг не найден", show_alert=True)
        return
    state["step"] = step
    music_wizard_state[callback.from_user.id] = state
    await callback.answer("Назад")
    await callback.message.edit_text(
        _music_wizard_text(step, state),
        parse_mode="Markdown",
        reply_markup=_music_wizard_keyboard(step, state),
    )


@router.callback_query(F.data == "musicwiz_cancel")
async def callback_musicwiz_cancel(callback: types.CallbackQuery):
    music_wizard_state.pop(callback.from_user.id, None)
    await callback.answer("Отменено")
    await callback.message.edit_text("🎵 Музыкальная настройка отменена.")


@router.message(MusicWizardIdeaFilter())
async def cmd_music_wizard_text(message: types.Message, bot: Bot):
    state = music_wizard_state.get(message.from_user.id)
    idea_text = (message.text or "").strip()

    music_wizard_state.pop(message.from_user.id, None)
    request = _build_music_request_from_wizard(state, idea_text)
    await _generate_music_from_request(message, bot, message.from_user.id, request)
