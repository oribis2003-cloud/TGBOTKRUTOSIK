import asyncio
from aiogram import Router, types, F, Bot
from aiogram.filters import Command
from aiogram.utils.keyboard import InlineKeyboardBuilder
from src.database.models import async_session
from src.database import repository as repo
from src.services.llm_router import chat
from src.services.kie_api import kie
from src.handlers.common import is_owner
from src.handlers.messages import keep_action
from src.config import MODE_RP

router = Router()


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


def rp_keyboard():
    builder = InlineKeyboardBuilder()
    builder.row(types.InlineKeyboardButton(text="🖼 Нарисовать сцену", callback_data="rp_draw_scene"))
    builder.row(types.InlineKeyboardButton(text="🪞 Фото героя в полный рост", callback_data="rp_draw_hero"))
    builder.row(types.InlineKeyboardButton(text="🔄 Начать заново", callback_data="rp_restart"))
    builder.row(types.InlineKeyboardButton(text="🎵 Музыка для атмосферы", callback_data="rp_music"))
    return builder.as_markup()


async def _start_life_mode(message: types.Message, bot: Bot, scenario: str):
    async with async_session() as session:
        session_title = scenario[:80].strip() or "Жизнь"
        await repo.create_session(
            session,
            message.from_user.id,
            MODE_RP,
            title=session_title,
            scenario=scenario,
            activate=True,
            **message_context(message),
        )

    msg = await message.answer(f"🌟 Собираю жизненную сцену...\n\nСтарт: {scenario}")
    stop = asyncio.Event()
    action_task = asyncio.create_task(keep_action(bot, message.chat.id, "typing", stop))

    try:
        first_scene = await chat(
            message.from_user.id, MODE_RP,
            f"Начни жизненную историю пользователя. Стартовые условия: {scenario}. Покажи первую реалистичную сцену, без фэнтези и фантастики.",
            extra_system=scenario,
            **message_context(message),
        )
        stop.set()
        await action_task
        await msg.delete()
        await message.answer(first_scene, reply_markup=rp_keyboard())
    except Exception as e:
        stop.set()
        await action_task
        await msg.edit_text(f"❌ Ошибка: {str(e)[:500]}")


@router.message(Command("life"))
async def cmd_life_start(message: types.Message, bot: Bot):
    if not is_owner(message.from_user.id): return

    scenario = message.text.replace("/life", "", 1).strip()
    if not scenario:
        return await message.answer(
            "🏙 Команда `/life` запускает реалистичную жизненную историю.\n"
            "Опиши стартовые условия, например:\n"
            "  `/life 23 года, съемная квартира, работа в кофейне, долги и сложные отношения с матерью`\n"
            "  `/life 31 год, развод, сын 8 лет, новая работа в офисе, переезд в другой район`\n"
            "  `/life 19 лет, первый курс, общежитие, мало денег и сильное желание доказать себе что-то`",
            parse_mode="Markdown"
        )

    await _start_life_mode(message, bot, scenario)


@router.message(Command("rp"))
async def cmd_rp_start(message: types.Message, bot: Bot):
    if not is_owner(message.from_user.id): return

    scenario = message.text.replace("/rp", "").strip()
    if not scenario:
        return await message.answer(
            "🎭 Команда `/rp` теперь работает как legacy alias для `/life`.\n"
            "Лучше использовать `/life`, например:\n"
            "  `/life 24 года, продавец в магазине, съёмная комната и тяжёлый разрыв`\n"
            "  `/life 35 лет, маленький бизнес, ипотека и кризис в браке`",
            parse_mode="Markdown"
        )
    await _start_life_mode(message, bot, scenario)


@router.callback_query(F.data == "rp_draw_scene")
async def rp_draw_scene(callback: types.CallbackQuery, bot: Bot):
    if not is_owner(callback.from_user.id): return

    await callback.answer("🎨 Рисую сцену...")
    msg = await callback.message.answer("🖼 Генерирую визуализацию текущей сцены...")
    
    stop = asyncio.Event()
    action_task = asyncio.create_task(keep_action(bot, callback.message.chat.id, "typing", stop))

    async with async_session() as session:
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))

    try:
        img_prompt = await chat(
            callback.from_user.id, MODE_RP,
            "Write one short raw English image prompt for the current RP scene. Keep it concise, visual, direct, no softening, no narration, no disclaimers, no long cinematic prose.",
            extra_system=user.rp_scenario,
            **callback_context(callback),
        )
        stop.set()
        await action_task

        await msg.edit_text("🎨 Рисую по описанию...")
        stop2 = asyncio.Event()
        action_task2 = asyncio.create_task(keep_action(bot, callback.message.chat.id, "upload_photo", stop2))

        image_urls = await kie.generate_images(img_prompt, image_size="16:9", model=user.image_model)
        stop2.set()
        await action_task2
        await msg.delete()
        if len(image_urls) == 1:
            await bot.send_photo(
                callback.message.chat.id,
                photo=image_urls[0],
                caption=f"🎭 {img_prompt[:200]}",
                message_thread_id=getattr(callback.message, "message_thread_id", None),
            )
        else:
            media = []
            for index, image_url in enumerate(image_urls[:10]):
                caption = f"🎭 {img_prompt[:200]}" if index == 0 else None
                media.append(types.InputMediaPhoto(media=image_url, caption=caption))
            await bot.send_media_group(
                callback.message.chat.id,
                media=media,
                message_thread_id=getattr(callback.message, "message_thread_id", None),
            )
    except Exception as e:
        stop.set()
        await action_task
        await msg.edit_text(f"❌ Ошибка: {str(e)[:500]}")


@router.callback_query(F.data == "rp_draw_hero")
async def rp_draw_hero(callback: types.CallbackQuery, bot: Bot):
    if not is_owner(callback.from_user.id): return

    await callback.answer("🪞 Делаю фото героя...")
    msg = await callback.message.answer("🪞 Генерирую фото главного героя в полный рост...")

    stop = asyncio.Event()
    action_task = asyncio.create_task(keep_action(bot, callback.message.chat.id, "typing", stop))

    async with async_session() as session:
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))

    try:
        hero_prompt = await chat(
            callback.from_user.id,
            MODE_RP,
            (
                "Write one short raw English image prompt for the MAIN HERO only. "
                "The shot must be full-body mirror selfie, realistic modern phone photo, natural proportions, visible face, clothes, hairstyle and body silhouette. "
                "Use only concrete visual details implied by the current RP setup. "
                "Do not soften, do not narrate, do not explain, do not add extra scene lore. "
                "One compact line only."
            ),
            extra_system=user.rp_scenario,
            **callback_context(callback),
        )
        stop.set()
        await action_task

        await msg.edit_text("🪞 Рисую героя по жёсткому prompt...")
        stop2 = asyncio.Event()
        action_task2 = asyncio.create_task(keep_action(bot, callback.message.chat.id, "upload_photo", stop2))

        image_urls = await kie.generate_images(hero_prompt, image_size="9:16", model=user.image_model)
        stop2.set()
        await action_task2
        await msg.delete()
        if len(image_urls) == 1:
            await bot.send_photo(
                callback.message.chat.id,
                photo=image_urls[0],
                caption=f"🪞 {hero_prompt[:200]}",
                message_thread_id=getattr(callback.message, "message_thread_id", None),
            )
        else:
            media = []
            for index, image_url in enumerate(image_urls[:10]):
                caption = f"🪞 {hero_prompt[:200]}" if index == 0 else None
                media.append(types.InputMediaPhoto(media=image_url, caption=caption))
            await bot.send_media_group(
                callback.message.chat.id,
                media=media,
                message_thread_id=getattr(callback.message, "message_thread_id", None),
            )
    except Exception as e:
        stop.set()
        await action_task
        await msg.edit_text(f"❌ Ошибка: {str(e)[:500]}")


@router.callback_query(F.data == "rp_music")
async def rp_music(callback: types.CallbackQuery, bot: Bot):
    if not is_owner(callback.from_user.id): return

    await callback.answer("🎵 Пишу музыку...")
    msg = await callback.message.answer("🎵 Генерирую атмосферную музыку...")
    
    stop = asyncio.Event()
    action_task = asyncio.create_task(keep_action(bot, callback.message.chat.id, "typing", stop))

    async with async_session() as session:
        user = await repo.get_or_create_user(session, callback.from_user.id, **callback_context(callback))

    try:
        music_prompt = await chat(
            callback.from_user.id, MODE_RP,
            "Опиши в 1 строке на английском музыкальный стиль и атмосферу текущей сцены нашей истории (например: 'dark cyberpunk ambient with rain sounds'). Только описание, ничего лишнего.",
            extra_system=user.rp_scenario,
            **callback_context(callback),
        )
        stop.set()
        await action_task

        await msg.edit_text("🎵 Создаю трек...")
        stop2 = asyncio.Event()
        action_task2 = asyncio.create_task(keep_action(bot, callback.message.chat.id, "upload_voice", stop2))

        music_url = await kie.generate_music(music_prompt, model=user.music_model)
        stop2.set()
        await action_task2
        await msg.delete()
        await bot.send_audio(
            callback.message.chat.id,
            audio=music_url,
            caption=f"🎼 {music_prompt[:200]}",
            message_thread_id=getattr(callback.message, "message_thread_id", None),
        )
    except Exception as e:
        stop.set()
        await action_task
        await msg.edit_text(f"❌ Ошибка: {str(e)[:500]}")


@router.callback_query(F.data == "rp_restart")
async def rp_restart(callback: types.CallbackQuery):
    if not is_owner(callback.from_user.id): return

    async with async_session() as session:
        active_session = await repo.get_active_session(
            session,
            callback.from_user.id,
            MODE_RP,
            create_if_missing=False,
            **callback_context(callback),
        )
        if active_session:
            await repo.clear_history(
                session,
                callback.from_user.id,
                session_id=active_session.id,
                **callback_context(callback),
            )

    await callback.answer("История сброшена!")
    await callback.message.answer(
        "🔄 История очищена. Используй `/life [стартовые условия]` чтобы начать новую жизненную историю.",
        parse_mode="Markdown"
    )
