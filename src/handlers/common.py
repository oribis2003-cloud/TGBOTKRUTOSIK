import logging
from aiogram import Router, types, F
from aiogram.filters import Command, CommandStart
from aiogram.utils.keyboard import InlineKeyboardBuilder
from src.database.models import async_session
from src.database import repository as repo
from src.config import (
    IMAGE_MODEL_OPTIONS,
    MODE_ORDINARY,
    MODE_RP,
    MUSIC_MODEL_OPTIONS,
    OWNER_ID,
    RP_REALISM_OPTIONS,
    RP_STYLE_OPTIONS,
    TEXT_MODEL_OPTIONS,
    VOICE_MODEL_OPTIONS,
    WEB_ACCESS_OPTIONS,
    build_webapp_token,
    build_webapp_url,
    option_label,
    webapp_enabled,
)
from src.services.llm_router import chat, xai_web_search_answer
from src.services.web_search import format_search_context, search_public_web

logger = logging.getLogger(__name__)
router = Router()
pending_web_queries: dict[int, str] = {}


def message_context(message: types.Message) -> dict:
    return {
        "chat_id": message.chat.id,
        "message_thread_id": getattr(message, "message_thread_id", None),
    }


def callback_context(callback: types.CallbackQuery) -> dict:
    message = callback.message
    return {
        "chat_id": message.chat.id,
        "message_thread_id": getattr(message, "message_thread_id", None),
    }


def maybe_add_webapp_button(builder: InlineKeyboardBuilder, user_id: int, text: str):
    if not webapp_enabled():
        return
    builder.row(
        types.InlineKeyboardButton(
            text=text,
            web_app=types.WebAppInfo(url=build_webapp_url(user_id, build_webapp_token(user_id))),
        )
    )


def is_owner(user_id: int) -> bool:
    """OWNER_ID=0 означает доступ для всех (отладка). Иначе — только владелец."""
    return OWNER_ID == 0 or user_id == OWNER_ID


def get_main_menu_keyboard(current_mode: str, user_id: int):
    builder = InlineKeyboardBuilder()
    chat_text = "✅ Чат" if current_mode == MODE_ORDINARY else "Чат"
    life_text = "✅ История" if current_mode == MODE_RP else "История"
    builder.row(
        types.InlineKeyboardButton(text=chat_text, callback_data=f"set_mode_{MODE_ORDINARY}"),
        types.InlineKeyboardButton(text=life_text, callback_data=f"set_mode_{MODE_RP}"),
    )
    builder.row(types.InlineKeyboardButton(text="🎵 Музыка", callback_data="open_music_mode"))
    builder.row(
        types.InlineKeyboardButton(text="📚 Сессии", callback_data="open_sessions"),
        types.InlineKeyboardButton(text="⚙️ Настройки", callback_data="open_settings"),
    )
    return builder.as_markup()


def get_settings_hub_keyboard(user_id: int):
    builder = InlineKeyboardBuilder()
    builder.row(
        types.InlineKeyboardButton(text="🔁 Режим", callback_data="settings_mode"),
        types.InlineKeyboardButton(text="🔊 TTS", callback_data="settings_voice"),
    )
    builder.row(
        types.InlineKeyboardButton(text="🧠 Модели", callback_data="settings_models"),
        types.InlineKeyboardButton(text="🌐 Интернет", callback_data="settings_web"),
    )
    builder.row(
        types.InlineKeyboardButton(text="🎭 История", callback_data="settings_rp"),
    )
    maybe_add_webapp_button(builder, user_id, "⚙️ Web App панель")
    builder.row(
        types.InlineKeyboardButton(text="🧹 Очистить историю", callback_data="clear_history"),
        types.InlineKeyboardButton(text="🔊 TTS", callback_data="toggle_tts"),
    )
    return builder.as_markup()


def get_settings_section_keyboard(user_id: int):
    builder = InlineKeyboardBuilder()
    builder.row(types.InlineKeyboardButton(text="⬅️ Назад к настройкам", callback_data="settings_main"))
    maybe_add_webapp_button(builder, user_id, "⚙️ Открыть Web App")
    return builder.as_markup()


def get_models_section_keyboard(user_id: int):
    builder = InlineKeyboardBuilder()
    builder.row(
        types.InlineKeyboardButton(text="💬 Обычный текст", callback_data="settings_text_model_ordinary"),
        types.InlineKeyboardButton(text="🎭 Текст истории", callback_data="settings_text_model_rp"),
    )
    builder.row(
        types.InlineKeyboardButton(text="🎨 Фото", callback_data="settings_image_model"),
        types.InlineKeyboardButton(text="🎵 Музыка", callback_data="settings_music_model"),
    )
    builder.row(types.InlineKeyboardButton(text="⬅️ Назад к настройкам", callback_data="settings_main"))
    maybe_add_webapp_button(builder, user_id, "⚙️ Открыть Web App")
    return builder.as_markup()


def get_rp_section_keyboard(user_id: int):
    builder = InlineKeyboardBuilder()
    builder.row(
        types.InlineKeyboardButton(text="🎭 Модель истории", callback_data="settings_text_model_rp"),
        types.InlineKeyboardButton(text="⚖️ Реализм", callback_data="settings_rp_realism"),
    )
    builder.row(
        types.InlineKeyboardButton(text="✍️ Стиль", callback_data="settings_rp_style"),
    )
    builder.row(types.InlineKeyboardButton(text="⬅️ Назад к настройкам", callback_data="settings_main"))
    maybe_add_webapp_button(builder, user_id, "⚙️ Открыть Web App")
    return builder.as_markup()


def get_mode_section_keyboard(user_id: int, current_mode: str):
    builder = InlineKeyboardBuilder()
    builder.row(
        types.InlineKeyboardButton(
            text=("✅ Чат" if current_mode == MODE_ORDINARY else "Чат"),
            callback_data=f"set_mode_{MODE_ORDINARY}",
        ),
        types.InlineKeyboardButton(
            text=("✅ История" if current_mode == MODE_RP else "История"),
            callback_data=f"set_mode_{MODE_RP}",
        ),
    )
    builder.row(types.InlineKeyboardButton(text="⬅️ Назад к настройкам", callback_data="settings_main"))
    return builder.as_markup()


def get_voice_section_keyboard(user_id: int, tts_enabled: bool):
    builder = InlineKeyboardBuilder()
    builder.row(
        types.InlineKeyboardButton(
            text=("🔊 TTS: ON" if tts_enabled else "🔇 TTS: OFF"),
            callback_data="toggle_tts_refresh",
        )
    )
    builder.row(types.InlineKeyboardButton(text="🗣 Выбрать голос", callback_data="settings_voice_model"))
    builder.row(types.InlineKeyboardButton(text="⬅️ Назад к настройкам", callback_data="settings_main"))
    maybe_add_webapp_button(builder, user_id, "⚙️ Открыть Web App")
    return builder.as_markup()


def get_web_section_keyboard(user_id: int, current_mode: str):
    builder = InlineKeyboardBuilder()
    ordered_modes = ["off", "ask", "read"]
    for mode in ordered_modes:
        label = f"{'✅ ' if current_mode == mode else ''}{mode}"
        builder.row(types.InlineKeyboardButton(text=label, callback_data=f"set_web_mode_{mode}"))
    builder.row(types.InlineKeyboardButton(text="⬅️ Назад к настройкам", callback_data="settings_main"))
    maybe_add_webapp_button(builder, user_id, "⚙️ Открыть Web App")
    return builder.as_markup()


def get_choice_keyboard(user_id: int, callback_prefix: str, choices: list[tuple[str, str]], current_value: str):
    builder = InlineKeyboardBuilder()
    for key, label in choices:
        text = f"✅ {label}" if current_value == key else label
        builder.row(types.InlineKeyboardButton(text=text, callback_data=f"{callback_prefix}{key}"))
    builder.row(types.InlineKeyboardButton(text="⬅️ Назад к настройкам", callback_data="settings_main"))
    maybe_add_webapp_button(builder, user_id, "⚙️ Открыть Web App")
    return builder.as_markup()


def get_pending_web_keyboard(user_id: int):
    builder = InlineKeyboardBuilder()
    builder.row(
        types.InlineKeyboardButton(text="🌐 Разрешить один раз", callback_data="web_once_allow"),
        types.InlineKeyboardButton(text="✖️ Отмена", callback_data="web_once_cancel"),
    )
    maybe_add_webapp_button(builder, user_id, "⚙️ Панель управления")
    return builder.as_markup()


def get_sessions_keyboard(user_id: int, sessions, active_session_id: int | None):
    builder = InlineKeyboardBuilder()
    for chat_session in sessions[:12]:
        prefix = "🟢" if chat_session.id == active_session_id else "⚪"
        mode_label = "Жизнь" if chat_session.mode == MODE_RP else "Чат"
        builder.row(
            types.InlineKeyboardButton(
                text=f"{prefix} {mode_label}: {chat_session.title[:42]}",
                callback_data=f"switch_session_{chat_session.id}",
            )
        )
        builder.row(
            types.InlineKeyboardButton(
                text="🗃 Архивировать",
                callback_data=f"archive_session_{chat_session.id}",
            )
        )
    builder.row(
        types.InlineKeyboardButton(text="➕ Новый чат", callback_data=f"new_session_{MODE_ORDINARY}"),
        types.InlineKeyboardButton(text="➕ Новая жизнь", callback_data=f"new_session_{MODE_RP}"),
    )
    builder.row(types.InlineKeyboardButton(text="⬅️ Назад к меню", callback_data="sessions_back_to_menu"))
    return builder.as_markup()


def settings_summary_text(user) -> str:
    return (
        "⚙️ Текущие настройки\n\n"
        f"Режим: `{option_label('mode', user.mode)}`\n"
        f"TTS: `{'on' if user.tts_enabled else 'off'}`\n"
        f"Модель чата: `{option_label('text', user.ordinary_text_model)}`\n"
        f"Модель истории: `{option_label('text', user.rp_text_model)}`\n"
        f"Фото: `{option_label('image', user.image_model)}`\n"
        f"Голос: `{option_label('voice', user.voice_model)}`\n"
        f"Музыка: `{option_label('music', user.music_model)}`\n"
        f"Интернет: `{option_label('web', user.web_access_mode)}`\n"
        f"Реализм истории: `{option_label('rp_realism', user.rp_realism)}`\n"
        f"Стиль истории: `{option_label('rp_style', user.rp_style)}`"
    )


def sessions_text(user, sessions) -> str:
    active = next((s for s in sessions if s.id == user.active_session_id), None)
    active_line = f"`{active.title}`" if active else "не выбрана"
    if not sessions:
        sessions_block = "Сессий пока нет."
    else:
        rows = []
        for chat_session in sessions[:12]:
            mode_label = "Жизнь" if chat_session.mode == MODE_RP else "Чат"
            marker = "🟢" if chat_session.id == user.active_session_id else "⚪"
            rows.append(f"{marker} {mode_label} — {chat_session.title}")
        sessions_block = "\n".join(rows)
    return (
        "📚 Сессии\n\n"
        f"Активная: {active_line}\n"
        f"Текущий режим: `{user.mode}`\n\n"
        f"{sessions_block}\n\n"
        "Можно переключаться между чатами и жизненными историями без потери контекста."
    )


def settings_hub_text(user) -> str:
    text = (
        "⚙️ Центр управления ботом\n\n"
        f"Режим: `{option_label('mode', user.mode)}`\n"
        f"TTS: `{'on' if user.tts_enabled else 'off'}`\n"
        f"Интернет: `{option_label('web', user.web_access_mode)}`\n\n"
        "Разделы ниже:\n"
        "• 🧠 Модели\n"
        "• 🔊 Голос\n"
        "• 🌐 Интернет\n"
        "• 🎭 История\n"
    )
    if webapp_enabled():
        text += "\nДополнительно доступна Web App панель."
    return text


def settings_models_text(user) -> str:
    return (
        "🧠 Модельный стек\n\n"
        f"Чат: `{option_label('text', user.ordinary_text_model)}`\n"
        f"История: `{option_label('text', user.rp_text_model)}`\n"
        f"Фото: `{option_label('image', user.image_model)}`\n"
        f"Музыка: `{option_label('music', user.music_model)}`\n\n"
        "Ниже можно быстро поменять отдельные группы прямо в Telegram."
    )


def settings_voice_text(user) -> str:
    return (
        "🎤 Голос и озвучка\n\n"
        f"Голосовая модель: `{option_label('voice', user.voice_model)}`\n"
        f"Авто-TTS: `{'on' if user.tts_enabled else 'off'}`\n\n"
        "Можно включить TTS здесь и выбрать голос прямо в Telegram."
    )


def settings_web_text(user) -> str:
    mode_explainer = {
        "off": "бот не выходит в интернет",
        "ask": "каждый веб-запрос требует подтверждения",
        "read": "поиск выполняется сразу в режиме read-only",
    }.get(user.web_access_mode, "режим не распознан")
    return (
        "🌐 Интернет и поиск\n\n"
        f"Текущий режим: `{option_label('web', user.web_access_mode)}`\n"
        f"Поведение: {mode_explainer}\n\n"
        "Команда: `/web запрос`\n"
        "Пример: `/web последние новости по aiogram`"
    )


def settings_rp_text(user) -> str:
    scenario = (user.rp_scenario or "не задан").strip()
    if len(scenario) > 400:
        scenario = scenario[:400] + "..."
    return (
        "🎭 Режим истории\n\n"
        f"Модель истории: `{option_label('text', user.rp_text_model)}`\n"
        f"Реализм: `{option_label('rp_realism', user.rp_realism)}`\n"
        f"Стиль: `{option_label('rp_style', user.rp_style)}`\n"
        f"Текущий сеттинг: `{scenario}`\n\n"
        "Команда старта: `/life ваши стартовые условия`"
    )


def settings_text_model_text(user) -> str:
    return (
        "🧠 Текстовые модели\n\n"
        f"Чат: `{option_label('text', user.ordinary_text_model)}`\n"
        f"История: `{option_label('text', user.rp_text_model)}`\n\n"
        "Выбери, что именно хочешь поменять."
    )


def settings_image_model_text(user) -> str:
    return f"🎨 Модель изображений\n\nТекущая: `{option_label('image', user.image_model)}`"


def settings_music_model_text(user) -> str:
    return f"🎵 Музыкальная модель\n\nТекущая: `{option_label('music', user.music_model)}`"


def settings_voice_model_text(user) -> str:
    return f"🎤 Голосовая модель\n\nТекущая: `{option_label('voice', user.voice_model)}`"


def settings_rp_realism_text(user) -> str:
    return f"🎭 Реализм истории\n\nТекущий: `{option_label('rp_realism', user.rp_realism)}`"


def settings_rp_style_text(user) -> str:
    return f"✍️ Стиль истории\n\nТекущий: `{option_label('rp_style', user.rp_style)}`"


def build_start_text(user, full_name: str, user_id: int) -> str:
    return (
        f"Привет, {full_name}! 👋\n"
        f"_Твой Telegram ID: `{user_id}`_\n\n"
        "Здесь есть 3 основных режима:\n"
        "1️⃣ **Чат** — общение, вопросы, поиск информации, фото и голосовые ответы.\n"
        "2️⃣ **История** — реалистичный сюжет с главным героем, выборами и сценами.\n"
        "3️⃣ **Музыка** — генерация инструменталов и песен с текстом по запросу.\n\n"
        f"Сейчас активен: **{option_label('mode', user.mode)}**\n\n"
        "Главное меню ниже:\n"
        "• **Сессии** — переключение между чатами и историями\n"
        "• **Настройки** — модели, голос, интернет и тонкие параметры\n\n"
        "Быстрые команды:\n"
        "• `/life старт` — новая история\n"
        "• `/music описание` — сгенерировать музыку\n"
        "• `/web запрос` — поиск в интернете"
    )


async def run_web_search_answer(target_message: types.Message, user_id: int, query: str):
    status = await target_message.answer("🌐 Ищу в открытом интернете...")
    try:
        async with async_session() as session:
            user = await repo.get_or_create_user(session, user_id, **message_context(target_message))

        if getattr(user, "ordinary_text_model", "qwen") == "grok":
            answer = await xai_web_search_answer(user_id, query, **message_context(target_message))
        else:
            results = await search_public_web(query, limit=5)
            context = format_search_context(query, results)
            answer = await chat(
                user_id,
                MODE_ORDINARY,
                f"Ответь на запрос пользователя, опираясь только на результаты веб-поиска: {query}",
                extra_system=f"{context}\n\nДай краткий grounded-ответ и перечисли источники в конце.",
                **message_context(target_message),
            )
        await status.edit_text(answer)
    except Exception as error:
        await status.edit_text(f"❌ Ошибка веб-поиска: {str(error)[:300]}")


@router.message(CommandStart())
async def cmd_start(message: types.Message):
    if not is_owner(message.from_user.id):
        return await message.answer("⛔ Бот только для владельца.")
    
    # Показываем ID пользователю — чтобы мог вписать в .env
    logger.info(f"User started bot: ID={message.from_user.id}, username={message.from_user.username}")
    
    async with async_session() as session:
        user = await repo.get_or_create_user(
            session,
            message.from_user.id,
            message.from_user.username,
            **message_context(message),
        )

    await message.answer(
        build_start_text(user, message.from_user.full_name, message.from_user.id),
        reply_markup=get_main_menu_keyboard(user.mode, message.from_user.id),
        parse_mode="Markdown",
    )


@router.message(Command("mode"))
async def cmd_mode(message: types.Message):
    if not is_owner(message.from_user.id): return
    async with async_session() as session:
        user = await repo.get_or_create_user(session, message.from_user.id, **message_context(message))
    await message.answer("Выбери режим работы:", reply_markup=get_mode_section_keyboard(message.from_user.id, user.mode))


@router.message(Command("menu"))
async def cmd_menu(message: types.Message):
    if not is_owner(message.from_user.id):
        return
    async with async_session() as session:
        user = await repo.get_or_create_user(session, message.from_user.id, **message_context(message))
    await message.answer(
        build_start_text(user, message.from_user.full_name, message.from_user.id),
        reply_markup=get_main_menu_keyboard(user.mode, message.from_user.id),
        parse_mode="Markdown",
    )


@router.message(Command("settings"))
async def cmd_settings(message: types.Message):
    if not is_owner(message.from_user.id):
        return
    async with async_session() as session:
        user = await repo.get_or_create_user(session, message.from_user.id, **message_context(message))
    await message.answer(
        settings_hub_text(user),
        parse_mode="Markdown",
        reply_markup=get_settings_hub_keyboard(message.from_user.id),
    )


@router.message(Command("sessions"))
async def cmd_sessions(message: types.Message):
    if not is_owner(message.from_user.id):
        return
    async with async_session() as session:
        user = await repo.get_or_create_user(session, message.from_user.id, **message_context(message))
        sessions = await repo.list_sessions(session, message.from_user.id, **message_context(message))
    await message.answer(
        sessions_text(user, sessions),
        parse_mode="Markdown",
        reply_markup=get_sessions_keyboard(message.from_user.id, sessions, user.active_session_id),
    )


@router.message(Command("newsession"))
async def cmd_newsession(message: types.Message):
    if not is_owner(message.from_user.id):
        return
    async with async_session() as session:
        user = await repo.get_or_create_user(session, message.from_user.id, **message_context(message))
        title = message.text.replace("/newsession", "", 1).strip()
        if user.mode == MODE_RP:
            title = title or "Новая жизнь"
            chat_session = await repo.create_session(
                session,
                message.from_user.id,
                MODE_RP,
                title=title,
                scenario=title,
                activate=True,
                **message_context(message),
            )
        else:
            title = title or "Новый чат"
            chat_session = await repo.create_session(
                session,
                message.from_user.id,
                MODE_ORDINARY,
                title=title,
                activate=True,
                **message_context(message),
            )
    await message.answer(
        f"✅ Создана новая сессия: `{chat_session.title}`",
        parse_mode="Markdown",
    )


@router.message(Command("models"))
async def cmd_models(message: types.Message):
    if not is_owner(message.from_user.id):
        return
    async with async_session() as session:
        user = await repo.get_or_create_user(session, message.from_user.id, **message_context(message))
    await message.answer(
        settings_models_text(user),
        parse_mode="Markdown",
        reply_markup=get_models_section_keyboard(message.from_user.id),
    )


@router.message(Command("voice"))
async def cmd_voice(message: types.Message):
    if not is_owner(message.from_user.id):
        return
    async with async_session() as session:
        user = await repo.get_or_create_user(session, message.from_user.id, **message_context(message))
    await message.answer(
        settings_voice_text(user),
        parse_mode="Markdown",
        reply_markup=get_voice_section_keyboard(message.from_user.id, user.tts_enabled),
    )


@router.message(Command("image_model"))
async def cmd_image_model(message: types.Message):
    if not is_owner(message.from_user.id):
        return
    async with async_session() as session:
        user = await repo.get_or_create_user(session, message.from_user.id, **message_context(message))
    await message.answer(
        settings_image_model_text(user),
        parse_mode="Markdown",
        reply_markup=get_choice_keyboard(
            message.from_user.id,
            "set_image_model_",
            [(key, option_label("image", key)) for key in IMAGE_MODEL_OPTIONS.keys()],
            user.image_model,
        ),
    )


@router.message(Command("music_model"))
async def cmd_music_model(message: types.Message):
    if not is_owner(message.from_user.id):
        return
    async with async_session() as session:
        user = await repo.get_or_create_user(session, message.from_user.id, **message_context(message))
    await message.answer(
        settings_music_model_text(user),
        parse_mode="Markdown",
        reply_markup=get_choice_keyboard(
            message.from_user.id,
            "set_music_model_",
            [(key, option_label("music", key)) for key in MUSIC_MODEL_OPTIONS.keys()],
            user.music_model,
        ),
    )


@router.message(Command("rpstyle"))
async def cmd_rp_style(message: types.Message):
    if not is_owner(message.from_user.id):
        return
    async with async_session() as session:
        user = await repo.get_or_create_user(session, message.from_user.id, **message_context(message))
    await message.answer(
        settings_rp_style_text(user),
        parse_mode="Markdown",
        reply_markup=get_choice_keyboard(
            message.from_user.id,
            "set_rp_style_",
            [(key, option_label("rp_style", key)) for key in RP_STYLE_OPTIONS],
            user.rp_style,
        ),
    )


@router.message(Command("rprealism"))
async def cmd_rp_realism(message: types.Message):
    if not is_owner(message.from_user.id):
        return
    async with async_session() as session:
        user = await repo.get_or_create_user(session, message.from_user.id, **message_context(message))
    await message.answer(
        settings_rp_realism_text(user),
        parse_mode="Markdown",
        reply_markup=get_choice_keyboard(
            message.from_user.id,
            "set_rp_realism_",
            [(key, option_label("rp_realism", key)) for key in RP_REALISM_OPTIONS],
            user.rp_realism,
        ),
    )


@router.message(Command("textmodel"))
async def cmd_text_model(message: types.Message):
    if not is_owner(message.from_user.id):
        return
    async with async_session() as session:
        user = await repo.get_or_create_user(session, message.from_user.id, **message_context(message))
    await message.answer(
        settings_text_model_text(user),
        parse_mode="Markdown",
        reply_markup=get_models_section_keyboard(message.from_user.id),
    )


@router.message(Command("web"))
async def cmd_web(message: types.Message):
    if not is_owner(message.from_user.id):
        return

    query = message.text.replace("/web", "", 1).strip()
    if not query:
        return await message.answer(
            "Использование: `/web ваш запрос`\nНапример: `/web последние новости по telegram web apps`",
            parse_mode="Markdown",
        )

    async with async_session() as session:
        user = await repo.get_or_create_user(session, message.from_user.id, **message_context(message))

    if user.web_access_mode == "off":
        return await message.answer(
            "🌐 Интернет у тебя сейчас выключен. Включи `ask` или `read` в панели управления."
        )

    if user.web_access_mode == "ask":
        pending_web_queries[message.from_user.id] = query
        return await message.answer(
            f"🌐 Запрос в интернет ждёт подтверждения:\n`{query}`",
            parse_mode="Markdown",
            reply_markup=get_pending_web_keyboard(message.from_user.id),
        )

    await run_web_search_answer(message, message.from_user.id, query)

@router.callback_query(F.data.startswith("set_mode_"))
async def callback_set_mode(callback: types.CallbackQuery):
    new_mode = callback.data.replace("set_mode_", "")
    async with async_session() as session:
        await repo.update_user_mode(session, callback.from_user.id, new_mode, **callback_context(callback))
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))
    
    await callback.answer(f"Режим изменен на {new_mode}")
    if "Выбор режима" in (callback.message.text or ""):
        await callback.message.edit_text(
            settings_mode_text(user),
            reply_markup=get_mode_section_keyboard(callback.from_user.id, user.mode),
            parse_mode="Markdown",
        )
        return

    await callback.message.edit_text(
        f"Режим переключен. Сейчас активен: **{option_label('mode', user.mode)}**",
        reply_markup=get_main_menu_keyboard(user.mode, callback.from_user.id),
        parse_mode="Markdown",
    )

@router.callback_query(F.data == "clear_history")
async def callback_clear_history(callback: types.CallbackQuery):
    async with async_session() as session:
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))
        active_session = await repo.get_active_session(
            session,
            callback.from_user.id,
            user.mode,
            create_if_missing=False,
            **callback_context(callback),
        )
        if active_session:
            await repo.clear_history(session, callback.from_user.id, session_id=active_session.id, **callback_context(callback))
    await callback.answer("История активной сессии очищена!")

@router.callback_query(F.data == "toggle_tts")
async def callback_toggle_tts(callback: types.CallbackQuery):
    async with async_session() as session:
        is_enabled = await repo.toggle_tts(session, callback.from_user.id)
    status = "включена" if is_enabled else "выключена"
    await callback.answer(f"Авто-озвучка {status}")


def settings_mode_text(user) -> str:
    return (
        "🔁 Выбор режима\n\n"
        f"Текущий режим: `{option_label('mode', user.mode)}`\n\n"
        "• `Чат` — свободное общение, поиск, помощь, фото, голос\n"
        "• `История` — реалистичный сюжет, герой, сцены и выборы"
    )


async def _refresh_choice_screen(callback: types.CallbackQuery, field_name: str):
    async with async_session() as session:
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))

    screens = {
        "ordinary_text_model": (
            settings_text_model_text(user),
            get_choice_keyboard(
                callback.from_user.id,
                "set_ordinary_text_model_",
                [(key, option_label("text", key)) for key in TEXT_MODEL_OPTIONS.keys()],
                user.ordinary_text_model,
            ),
        ),
        "rp_text_model": (
            settings_text_model_text(user),
            get_choice_keyboard(
                callback.from_user.id,
                "set_rp_text_model_",
                [(key, option_label("text", key)) for key in TEXT_MODEL_OPTIONS.keys()],
                user.rp_text_model,
            ),
        ),
        "image_model": (
            settings_image_model_text(user),
            get_choice_keyboard(
                callback.from_user.id,
                "set_image_model_",
                [(key, option_label("image", key)) for key in IMAGE_MODEL_OPTIONS.keys()],
                user.image_model,
            ),
        ),
        "music_model": (
            settings_music_model_text(user),
            get_choice_keyboard(
                callback.from_user.id,
                "set_music_model_",
                [(key, option_label("music", key)) for key in MUSIC_MODEL_OPTIONS.keys()],
                user.music_model,
            ),
        ),
        "voice_model": (
            settings_voice_model_text(user),
            get_choice_keyboard(
                callback.from_user.id,
                "set_voice_model_",
                [(key, option_label("voice", key)) for key in VOICE_MODEL_OPTIONS.keys()],
                user.voice_model,
            ),
        ),
        "rp_realism": (
            settings_rp_realism_text(user),
            get_choice_keyboard(
                callback.from_user.id,
                "set_rp_realism_",
                [(key, option_label("rp_realism", key)) for key in RP_REALISM_OPTIONS],
                user.rp_realism,
            ),
        ),
        "rp_style": (
            settings_rp_style_text(user),
            get_choice_keyboard(
                callback.from_user.id,
                "set_rp_style_",
                [(key, option_label("rp_style", key)) for key in RP_STYLE_OPTIONS],
                user.rp_style,
            ),
        ),
    }
    text, keyboard = screens[field_name]
    await callback.message.edit_text(text, parse_mode="Markdown", reply_markup=keyboard)


@router.callback_query(F.data == "open_music_mode")
async def callback_open_music_mode(callback: types.CallbackQuery):
    async with async_session() as session:
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))
    await callback.answer()
    await callback.message.edit_text(
        "🎵 Музыка\n\n"
        "Этот режим нужен для генерации инструменталов, атмосферных треков и песен с текстом.\n\n"
        "Быстрый старт:\n"
        "• `/music мягкий эмбиент для ночной дороги`\n"
        "• `/music тревожный саундтрек для допроса`\n"
        "• `/music тёплый лоуфай для вечерней сцены`\n"
        "• `/music electro house, женский вокал, текст про ночной город и одиночество`\n\n"
        "Qwen помогает собрать структуру, стиль и текст песни перед генерацией.",
        parse_mode="Markdown",
        reply_markup=get_main_menu_keyboard(user.mode, callback.from_user.id),
    )


@router.callback_query(F.data == "open_sessions")
async def callback_open_sessions(callback: types.CallbackQuery):
    async with async_session() as session:
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))
        sessions = await repo.list_sessions(session, callback.from_user.id, **callback_context(callback))
    await callback.answer()
    await callback.message.edit_text(
        sessions_text(user, sessions),
        parse_mode="Markdown",
        reply_markup=get_sessions_keyboard(callback.from_user.id, sessions, user.active_session_id),
    )


@router.callback_query(F.data == "open_settings")
async def callback_open_settings(callback: types.CallbackQuery):
    async with async_session() as session:
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))
    await callback.answer()
    await callback.message.edit_text(
        settings_hub_text(user),
        parse_mode="Markdown",
        reply_markup=get_settings_hub_keyboard(callback.from_user.id),
    )


@router.callback_query(F.data == "settings_main")
async def callback_settings_main(callback: types.CallbackQuery):
    async with async_session() as session:
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))
    await callback.answer()
    await callback.message.edit_text(
        settings_hub_text(user),
        parse_mode="Markdown",
        reply_markup=get_settings_hub_keyboard(callback.from_user.id),
    )


@router.callback_query(F.data == "settings_models")
async def callback_settings_models(callback: types.CallbackQuery):
    async with async_session() as session:
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))
    await callback.answer()
    await callback.message.edit_text(
        settings_models_text(user),
        parse_mode="Markdown",
        reply_markup=get_models_section_keyboard(callback.from_user.id),
    )


@router.callback_query(F.data == "settings_voice")
async def callback_settings_voice(callback: types.CallbackQuery):
    async with async_session() as session:
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))
    await callback.answer()
    await callback.message.edit_text(
        settings_voice_text(user),
        parse_mode="Markdown",
        reply_markup=get_voice_section_keyboard(callback.from_user.id, user.tts_enabled),
    )


@router.callback_query(F.data == "settings_text_model_ordinary")
async def callback_settings_text_model_ordinary(callback: types.CallbackQuery):
    await callback.answer()
    await _refresh_choice_screen(callback, "ordinary_text_model")


@router.callback_query(F.data == "settings_text_model_rp")
async def callback_settings_text_model_rp(callback: types.CallbackQuery):
    await callback.answer()
    await _refresh_choice_screen(callback, "rp_text_model")


@router.callback_query(F.data == "settings_image_model")
async def callback_settings_image_model(callback: types.CallbackQuery):
    await callback.answer()
    await _refresh_choice_screen(callback, "image_model")


@router.callback_query(F.data == "settings_music_model")
async def callback_settings_music_model(callback: types.CallbackQuery):
    await callback.answer()
    await _refresh_choice_screen(callback, "music_model")


@router.callback_query(F.data == "settings_voice_model")
async def callback_settings_voice_model(callback: types.CallbackQuery):
    await callback.answer()
    await _refresh_choice_screen(callback, "voice_model")


@router.callback_query(F.data == "settings_mode")
async def callback_settings_mode(callback: types.CallbackQuery):
    async with async_session() as session:
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))
    await callback.answer()
    await callback.message.edit_text(
        settings_mode_text(user),
        parse_mode="Markdown",
        reply_markup=get_mode_section_keyboard(callback.from_user.id, user.mode),
    )


@router.callback_query(F.data == "settings_web")
async def callback_settings_web(callback: types.CallbackQuery):
    async with async_session() as session:
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))
    await callback.answer()
    await callback.message.edit_text(
        settings_web_text(user),
        parse_mode="Markdown",
        reply_markup=get_web_section_keyboard(callback.from_user.id, user.web_access_mode),
    )


@router.callback_query(F.data == "settings_rp")
async def callback_settings_rp(callback: types.CallbackQuery):
    async with async_session() as session:
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))
    await callback.answer()
    await callback.message.edit_text(
        settings_rp_text(user),
        parse_mode="Markdown",
        reply_markup=get_rp_section_keyboard(callback.from_user.id),
    )


@router.callback_query(F.data == "settings_rp_realism")
async def callback_settings_rp_realism(callback: types.CallbackQuery):
    await callback.answer()
    await _refresh_choice_screen(callback, "rp_realism")


@router.callback_query(F.data == "settings_rp_style")
async def callback_settings_rp_style(callback: types.CallbackQuery):
    await callback.answer()
    await _refresh_choice_screen(callback, "rp_style")


@router.callback_query(F.data == "web_once_allow")
async def callback_web_once_allow(callback: types.CallbackQuery):
    query = pending_web_queries.pop(callback.from_user.id, None)
    if not query:
        await callback.answer("Нет ожидающего запроса.", show_alert=True)
        return

    await callback.answer("Разрешение получено")
    await callback.message.edit_text(f"🌐 Разрешён разовый поиск:\n`{query}`", parse_mode="Markdown")
    await run_web_search_answer(callback.message, callback.from_user.id, query)


@router.callback_query(F.data == "web_once_cancel")
async def callback_web_once_cancel(callback: types.CallbackQuery):
    pending_web_queries.pop(callback.from_user.id, None)
    await callback.answer("Запрос отменён")
    await callback.message.edit_text("🌐 Запрос в интернет отменён.")


@router.callback_query(F.data == "toggle_tts_refresh")
async def callback_toggle_tts_refresh(callback: types.CallbackQuery):
    async with async_session() as session:
        is_enabled = await repo.toggle_tts(session, callback.from_user.id)
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))
    await callback.answer(f"Авто-озвучка {'включена' if is_enabled else 'выключена'}")
    await callback.message.edit_text(
        settings_voice_text(user),
        parse_mode="Markdown",
        reply_markup=get_voice_section_keyboard(callback.from_user.id, user.tts_enabled),
    )


@router.callback_query(F.data.startswith("set_web_mode_"))
async def callback_set_web_mode(callback: types.CallbackQuery):
    new_mode = callback.data.replace("set_web_mode_", "")
    if new_mode not in WEB_ACCESS_OPTIONS:
        await callback.answer("Неизвестный режим", show_alert=True)
        return

    async with async_session() as session:
        user = await repo.update_user_settings(session, callback.from_user.id, web_access_mode=new_mode)

    await callback.answer(f"Интернет: {new_mode}")
    await callback.message.edit_text(
        settings_web_text(user),
        parse_mode="Markdown",
        reply_markup=get_web_section_keyboard(callback.from_user.id, user.web_access_mode),
    )


@router.callback_query(F.data.startswith("set_ordinary_text_model_"))
async def callback_set_ordinary_text_model(callback: types.CallbackQuery):
    new_value = callback.data.replace("set_ordinary_text_model_", "")
    if new_value not in TEXT_MODEL_OPTIONS:
        await callback.answer("Неизвестная модель", show_alert=True)
        return
    async with async_session() as session:
        await repo.update_user_settings(session, callback.from_user.id, ordinary_text_model=new_value)
    await callback.answer(f"Обычный текст: {option_label('text', new_value)}")
    await _refresh_choice_screen(callback, "ordinary_text_model")


@router.callback_query(F.data.startswith("set_rp_text_model_"))
async def callback_set_rp_text_model(callback: types.CallbackQuery):
    new_value = callback.data.replace("set_rp_text_model_", "")
    if new_value not in TEXT_MODEL_OPTIONS:
        await callback.answer("Неизвестная модель", show_alert=True)
        return
    async with async_session() as session:
        await repo.update_user_settings(session, callback.from_user.id, rp_text_model=new_value)
    await callback.answer(f"История: {option_label('text', new_value)}")
    await _refresh_choice_screen(callback, "rp_text_model")


@router.callback_query(F.data.startswith("set_image_model_"))
async def callback_set_image_model(callback: types.CallbackQuery):
    new_value = callback.data.replace("set_image_model_", "")
    if new_value not in IMAGE_MODEL_OPTIONS:
        await callback.answer("Неизвестная модель", show_alert=True)
        return
    async with async_session() as session:
        await repo.update_user_settings(session, callback.from_user.id, image_model=new_value)
    await callback.answer(f"Фото: {option_label('image', new_value)}")
    await _refresh_choice_screen(callback, "image_model")


@router.callback_query(F.data.startswith("set_music_model_"))
async def callback_set_music_model(callback: types.CallbackQuery):
    new_value = callback.data.replace("set_music_model_", "")
    if new_value not in MUSIC_MODEL_OPTIONS:
        await callback.answer("Неизвестная модель", show_alert=True)
        return
    async with async_session() as session:
        await repo.update_user_settings(session, callback.from_user.id, music_model=new_value)
    await callback.answer(f"Музыка: {option_label('music', new_value)}")
    await _refresh_choice_screen(callback, "music_model")


@router.callback_query(F.data.startswith("set_voice_model_"))
async def callback_set_voice_model(callback: types.CallbackQuery):
    new_value = callback.data.replace("set_voice_model_", "")
    if new_value not in VOICE_MODEL_OPTIONS:
        await callback.answer("Неизвестный голос", show_alert=True)
        return
    async with async_session() as session:
        await repo.update_user_settings(session, callback.from_user.id, voice_model=new_value)
    await callback.answer(f"Голос: {option_label('voice', new_value)}")
    await _refresh_choice_screen(callback, "voice_model")


@router.callback_query(F.data.startswith("set_rp_realism_"))
async def callback_set_rp_realism(callback: types.CallbackQuery):
    new_value = callback.data.replace("set_rp_realism_", "")
    if new_value not in RP_REALISM_OPTIONS:
        await callback.answer("Неизвестный режим", show_alert=True)
        return
    async with async_session() as session:
        await repo.update_user_settings(session, callback.from_user.id, rp_realism=new_value)
    await callback.answer(f"Реализм: {option_label('rp_realism', new_value)}")
    await _refresh_choice_screen(callback, "rp_realism")


@router.callback_query(F.data.startswith("set_rp_style_"))
async def callback_set_rp_style(callback: types.CallbackQuery):
    new_value = callback.data.replace("set_rp_style_", "")
    if new_value not in RP_STYLE_OPTIONS:
        await callback.answer("Неизвестный стиль", show_alert=True)
        return
    async with async_session() as session:
        await repo.update_user_settings(session, callback.from_user.id, rp_style=new_value)
    await callback.answer(f"Стиль: {option_label('rp_style', new_value)}")
    await _refresh_choice_screen(callback, "rp_style")


@router.callback_query(F.data == "sessions_back_to_menu")
async def callback_sessions_back_to_menu(callback: types.CallbackQuery):
    async with async_session() as session:
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))
    await callback.answer()
    await callback.message.edit_text(
        build_start_text(user, callback.from_user.full_name or "Пользователь", callback.from_user.id),
        parse_mode="Markdown",
        reply_markup=get_main_menu_keyboard(user.mode, callback.from_user.id),
    )


@router.callback_query(F.data.startswith("switch_session_"))
async def callback_switch_session(callback: types.CallbackQuery):
    session_id = int(callback.data.replace("switch_session_", ""))
    async with async_session() as session:
        switched = await repo.switch_active_session(session, callback.from_user.id, session_id, **callback_context(callback))
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))
        sessions = await repo.list_sessions(session, callback.from_user.id, **callback_context(callback))
    if not switched:
        await callback.answer("Сессия не найдена", show_alert=True)
        return
    await callback.answer(f"Активна: {switched.title}")
    await callback.message.edit_text(
        sessions_text(user, sessions),
        parse_mode="Markdown",
        reply_markup=get_sessions_keyboard(callback.from_user.id, sessions, user.active_session_id),
    )


@router.callback_query(F.data.startswith("archive_session_"))
async def callback_archive_session(callback: types.CallbackQuery):
    session_id = int(callback.data.replace("archive_session_", ""))
    async with async_session() as session:
        archived = await repo.archive_session(session, callback.from_user.id, session_id, **callback_context(callback))
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))
        sessions = await repo.list_sessions(session, callback.from_user.id, **callback_context(callback))
    if not archived:
        await callback.answer("Сессия не найдена", show_alert=True)
        return
    await callback.answer(f"Архивирована: {archived.title}")
    await callback.message.edit_text(
        sessions_text(user, sessions),
        parse_mode="Markdown",
        reply_markup=get_sessions_keyboard(callback.from_user.id, sessions, user.active_session_id),
    )


@router.callback_query(F.data.startswith("new_session_"))
async def callback_new_session(callback: types.CallbackQuery):
    mode = callback.data.replace("new_session_", "")
    if mode not in {MODE_ORDINARY, MODE_RP}:
        await callback.answer("Неизвестный режим", show_alert=True)
        return
    async with async_session() as session:
        title = "Новый чат" if mode == MODE_ORDINARY else "Новая жизнь"
        chat_session = await repo.create_session(
            session,
            callback.from_user.id,
            mode,
            title=title,
            scenario=title if mode == MODE_RP else None,
            activate=True,
            **callback_context(callback),
        )
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))
        sessions = await repo.list_sessions(session, callback.from_user.id, **callback_context(callback))
    await callback.answer(f"Создана сессия: {chat_session.title}")
    await callback.message.edit_text(
        sessions_text(user, sessions),
        parse_mode="Markdown",
        reply_markup=get_sessions_keyboard(callback.from_user.id, sessions, user.active_session_id),
    )
