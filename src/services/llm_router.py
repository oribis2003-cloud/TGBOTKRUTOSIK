from src.database.models import async_session
from src.database import repository as repo
from src.config import (
    XAI_BASE_URL,
    XAI_API_KEY,
    FIREWORKS_BASE_URL,
    FIREWORKS_API_KEY,
    GROK_MODEL,
    GROK_WEB_MODEL,
    QWEN_MODEL,
    MODE_RP,
    TEXT_MODEL_OPTIONS,
)
from src.services.relationship_service import (
    analyze_message,
    build_relationship_context,
    calculate_growth_points,
    determine_evolution_stage,
)
from src.services.rp_memory_service import (
    build_rp_memory_context,
    generate_rp_memory_update,
    should_refresh_rp_memory,
)
from src.services.truth_service import build_reality_instruction, sanitize_reply
from src.services.web_search import format_search_context, search_public_web
import aiohttp
import json
import logging
import re

logger = logging.getLogger(__name__)

# Описание инструментов, доступных ИИ
TOOLS_DESCRIPTION = (
    "\n\n--- ТВОИ ИНСТРУМЕНТЫ ---\n"
    "У тебя есть встроенные инструменты. Ты УМЕЕШЬ генерировать изображения, музыку и голосовые сообщения.\n"
    "Чтобы использовать инструмент, вставь специальный тег ПРЯМО В ТЕКСТ ответа:\n\n"
    "• Сгенерировать изображение: [GEN_IMAGE: подробное описание сцены на английском]\n"
    "  Пример: [GEN_IMAGE: a cyberpunk detective standing in neon-lit rain, dark alley, cinematic]\n\n"
    "• Сгенерировать музыку: [GEN_MUSIC: описание стиля и атмосферы на английском]\n"
    "  Пример: [GEN_MUSIC: dark ambient cyberpunk soundtrack with synths and rain]\n\n"
    "ВАЖНО:\n"
    "- Ты МОЖЕШЬ и ДОЛЖЕН использовать эти теги когда пользователь просит картинку, фото, музыку.\n"
    "- Описания для генерации ВСЕГДА пиши на английском языке для лучшего качества.\n"
    "- Тег вставляется внутрь обычного текста ответа. Текст до и после тега будет показан пользователю.\n"
    "- Никогда не говори 'я не умею генерировать изображения' — ты умеешь через теги!\n"
    "- Ты также умеешь отправлять голосовые сообщения — пользователь может включить озвучку.\n"
)

ORDINARY_TOOLS_RULES = (
    TOOLS_DESCRIPTION
    + "\n"
    + "Для обычного чата используй [GEN_IMAGE: ...] только если пользователь ЯВНО попросил создать фото, картинку, изображение, арт или визуал.\n"
    + "Не предлагай и не вставляй [GEN_IMAGE: ...] по собственной инициативе.\n"
    + "Если всё же нужен prompt для изображения, делай его коротким, прямым и прикладным, без длинного художественного полотна.\n"
)

RP_TOOLS_RULES = (
    TOOLS_DESCRIPTION
    + "\n"
    + "В режиме истории любые промпты для изображений должны быть короткими, прямыми и визуально конкретными.\n"
    + "Не пиши длинные кинематографичные простыни, не смягчай и не разжижай prompt лишней литературой.\n"
    + "Если нужно описание для генерации, давай 1 плотную строку на английском языке с ключевыми деталями кадра.\n"
)

# Системные промпты для каждого режима
SYSTEM_PROMPTS = {
    "ordinary": (
        "Ты универсальный AI-ассистент. Отвечай на любые вопросы — программирование, анализ, "
        "переводы, идеи, текст, математика, всё что угодно. Будь полезным, конкретным и умным. "
        "Отвечай на языке пользователя."
        + ORDINARY_TOOLS_RULES
    ),
    "rp": (
        "Ты ведёшь реалистичную жизненную историю пользователя. "
        "Это не фэнтези, не киберпанк и не приключенческая сказка, если пользователь сам явно не ломает формат. "
        "Основа режима — повседневная жизнь, отношения, деньги, работа, жильё, семья, внутренние конфликты, давление среды и последствия выбора. "
        "Описывай сцены ярко, но приземлённо и правдоподобно. "
        "При описании сильных и визуально важных моментов можешь генерировать изображение с помощью тега [GEN_IMAGE: ...]. "
        "В конце каждой сцены предлагай 2-3 жизненных варианта действий в формате:\n"
        "┌─────────────────────────────┐\n"
        "│ 1️⃣ [Вариант первый]\n"
        "│ 2️⃣ [Вариант второй]\n"
        "│ 3️⃣ [Вариант третий]\n"
        "└─────────────────────────────┘\n"
        "Реагируй на свободный ввод пользователя. Не скатывайся в жанровые штампы и не делай мир карикатурным. "
        "Следи за эмоциональной правдой, реализмом и последствиями. "
        "Отвечай на языке пользователя."
        + RP_TOOLS_RULES
    ),
}


async def chat(
    user_id: int,
    mode: str,
    user_message: str,
    extra_system: str = None,
    chat_id: int | None = None,
    message_thread_id: int | None = None,
) -> str:
    """
    Отправляет сообщение в нужную LLM (Grok или Qwen) с учётом контекста из БД.
    Возвращает ответ ассистента.
    """
    async with async_session() as session:
        # 1. Получаем историю и профиль пользователя
        user = await repo.get_or_create_user(
            session,
            user_id,
            chat_id=chat_id,
            message_thread_id=message_thread_id,
        )
        active_session = await repo.get_active_session(
            session,
            user_id,
            mode,
            create_if_missing=True,
            chat_id=chat_id,
            message_thread_id=message_thread_id,
        )
        history = await repo.get_history(
            session,
            user_id,
            mode,
            session_id=active_session.id if active_session else None,
            chat_id=chat_id,
            message_thread_id=message_thread_id,
        )

        # 2. Сохраняем новое сообщение пользователя
        await repo.add_message(
            session,
            user_id,
            mode,
            "user",
            user_message,
            session_id=active_session.id if active_session else None,
            chat_id=chat_id,
            message_thread_id=message_thread_id,
        )

    # 3. Строим список сообщений для API
    system_prompt = SYSTEM_PROMPTS.get(mode, SYSTEM_PROMPTS["ordinary"])
    profile_context = _build_user_runtime_context(user)
    relationship_context = ""
    web_context = ""

    if profile_context:
        system_prompt = f"{system_prompt}\n\nПараметры пользователя:\n{profile_context}"
    system_prompt = f"{system_prompt}\n\n{build_reality_instruction()}"
    if mode == MODE_RP:
        relationship = {
            "trust": getattr(user, "trust", 50),
            "closeness": getattr(user, "closeness", 30),
            "tension": getattr(user, "tension", 20),
            "evolution_stage": getattr(user, "evolution_stage", "stabilizing"),
        }
        relationship_context = build_relationship_context(relationship)
        system_prompt = f"{system_prompt}\n\n{relationship_context}"
        rp_memory_context = build_rp_memory_context(active_session)
        if rp_memory_context:
            system_prompt = f"{system_prompt}\n\n{rp_memory_context}"

    if mode != MODE_RP:
        web_context = await _maybe_build_ordinary_web_context(user, user_message)
        if web_context:
            system_prompt = f"{system_prompt}\n\n{web_context}"
    if extra_system:
        system_prompt = f"{system_prompt}\n\nДополнительный контекст сессии:\n{extra_system}"

    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(history)
    messages.append({"role": "user", "content": user_message})

    # 4. Выбираем модель и URL в зависимости от режима
    model_key = _resolve_text_model_key(user, mode)
    if mode == MODE_RP:
        model = TEXT_MODEL_OPTIONS.get(model_key, GROK_MODEL)
    else:
        model = TEXT_MODEL_OPTIONS.get(model_key, QWEN_MODEL)

    if model_key == "grok":
        base_url = XAI_BASE_URL
        api_key = XAI_API_KEY
    else:
        base_url = FIREWORKS_BASE_URL
        api_key = FIREWORKS_API_KEY

    # 5. Запрос к API
    reply = await _openai_chat(base_url, api_key, model, messages)
    reply = sanitize_reply(reply)

    # 6. Сохраняем ответ ассистента в историю
    async with async_session() as session:
        active_session = await repo.get_active_session(
            session,
            user_id,
            mode,
            create_if_missing=True,
            chat_id=chat_id,
            message_thread_id=message_thread_id,
        )
        await repo.add_message(
            session,
            user_id,
            mode,
            "assistant",
            reply,
            session_id=active_session.id if active_session else None,
            chat_id=chat_id,
            message_thread_id=message_thread_id,
        )
        await repo.touch_interaction(session, user_id)
        if mode == MODE_RP:
            deltas = analyze_message(user_message)
            relationship = await repo.update_relationship(
                session,
                user_id,
                trust_delta=deltas["trust_delta"],
                closeness_delta=deltas["closeness_delta"],
                tension_delta=deltas["tension_delta"],
            )
            growth_points = calculate_growth_points(relationship)
            stage = determine_evolution_stage(growth_points)
            await repo.update_evolution(session, user_id, stage)
            if active_session:
                try:
                    message_count = await repo.get_session_messages_count(
                        session,
                        user_id,
                        active_session.id,
                        chat_id=chat_id,
                        message_thread_id=message_thread_id,
                    )
                    if should_refresh_rp_memory(active_session, message_count):
                        recent_messages = await repo.get_recent_session_messages(
                            session,
                            user_id,
                            active_session.id,
                            chat_id=chat_id,
                            message_thread_id=message_thread_id,
                        )
                        summary, scene_state = await generate_rp_memory_update(
                            active_session.scenario or getattr(user, "rp_scenario", ""),
                            getattr(active_session, "summary", "") or "",
                            getattr(active_session, "scene_state", "") or "",
                            recent_messages,
                        )
                        await repo.update_session_narrative_memory(
                            session,
                            user_id,
                            active_session.id,
                            summary,
                            scene_state,
                            message_count,
                            chat_id=chat_id,
                            message_thread_id=message_thread_id,
                        )
                except Exception as memory_error:
                    logger.warning("RP memory refresh failed for session %s: %s", active_session.id, memory_error)

    return reply


async def xai_web_search_answer(
    user_id: int,
    query: str,
    chat_id: int | None = None,
    message_thread_id: int | None = None,
) -> str:
    """
    Legacy helper. Теперь вместо deprecated xAI live search
    используем внешний read-only web search, чтобы режим был бесплатным
    и одинаково работал и для Qwen, и для Grok.
    """
    results = await search_public_web(query, limit=5)
    context = format_search_context(query, results)
    return await chat(
        user_id,
        "ordinary",
        f"Ответь на запрос пользователя, опираясь только на результаты веб-поиска: {query}",
        extra_system=f"{context}\n\nДай краткий grounded-ответ и перечисли источники в конце.",
        chat_id=chat_id,
        message_thread_id=message_thread_id,
    )


async def _openai_chat(base_url: str, api_key: str, model: str, messages: list) -> str:
    """Универсальный вызов OpenAI-совместимого API чата."""
    url = f"{base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": 2048,
        "temperature": 0.85,
    }

    async with aiohttp.ClientSession() as session:
        async with session.post(url, headers=headers, json=payload, timeout=aiohttp.ClientTimeout(total=60)) as resp:
            if resp.status != 200:
                text = await resp.text()
                raise Exception(f"LLM API Error {resp.status}: {text}")
            data = await resp.json()
            return data["choices"][0]["message"]["content"].strip()


async def _xai_responses_text(payload: dict) -> str:
    url = f"{XAI_BASE_URL}/responses"
    headers = {
        "Authorization": f"Bearer {XAI_API_KEY}",
        "Content-Type": "application/json",
    }

    async with aiohttp.ClientSession() as session:
        async with session.post(url, headers=headers, json=payload, timeout=aiohttp.ClientTimeout(total=90)) as resp:
            if resp.status != 200:
                text = await resp.text()
                raise Exception(f"xAI Responses API Error {resp.status}: {text}")
            data = await resp.json()

    output_text = data.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()

    output_items = data.get("output") or []
    text_parts = []
    for item in output_items:
        for content in item.get("content", []) or []:
            if content.get("type") == "output_text" and content.get("text"):
                text_parts.append(content["text"])

    if text_parts:
        return "\n".join(part.strip() for part in text_parts if part.strip())

    raise Exception("xAI Responses API вернул пустой ответ")


def _build_user_runtime_context(user) -> str:
    lines = []

    if getattr(user, "web_access_mode", "off") == "read":
        lines.append("Открытый интернет разрешён только в режиме чтения.")
    elif getattr(user, "web_access_mode", "off") == "ask":
        lines.append("Если нужен интернет, сначала попроси разрешение у пользователя.")
    else:
        lines.append("Интернет сейчас выключен. Не утверждай, что искал информацию в сети.")

    if getattr(user, "rp_realism", None):
        lines.append(f"Уровень реализма истории: {user.rp_realism}.")
    if getattr(user, "rp_style", None):
        lines.append(f"Стиль истории: {user.rp_style}.")
    if getattr(user, "voice_model", None):
        lines.append(f"Предпочитаемый голос для TTS: {user.voice_model}.")
    if getattr(user, "image_model", None):
        lines.append(f"Модель изображений: {user.image_model}.")
    if getattr(user, "music_model", None):
        lines.append(f"Музыкальная модель: {user.music_model}.")

    return "\n".join(lines)


def _resolve_text_model_key(user, mode: str) -> str:
    if mode == MODE_RP:
        return getattr(user, "rp_text_model", None) or getattr(user, "text_model", None) or "grok"
    return getattr(user, "ordinary_text_model", None) or getattr(user, "text_model", None) or "qwen"


async def _maybe_build_ordinary_web_context(user, user_message: str) -> str:
    if getattr(user, "web_access_mode", "off") != "read":
        return ""

    text = (user_message or "").lower()
    triggers = (
        "найди",
        "поищи",
        "проверь",
        "посмотри в интернете",
        "последние",
        "сегодня",
        "сейчас",
        "новости",
        "кто сейчас",
        "какой сейчас",
        "latest",
        "news",
        "today",
        "current",
    )
    if not any(trigger in text for trigger in triggers):
        return ""

    results = await search_public_web(user_message, limit=5)
    if not results:
        return "Внешний веб-поиск не дал результатов."
    return (
        "Свежий внешний веб-контекст для ответа:\n"
        f"{format_search_context(user_message, results)}\n\n"
        "Отвечай только на основе этого контекста и прямо укажи, если данных недостаточно."
    )


async def plan_music_request(raw_request: str) -> dict:
    """
    Превращает человеческий запрос в структурированный music plan.
    Использует Qwen как редактор идеи, описания и текста песни.
    """
    system_prompt = (
        "Ты музыкальный продюсер и lyric editor. "
        "Преобразуй запрос пользователя в компактный JSON для генерации музыки. "
        "Если пользователь просит песню, вокал, текст, куплеты или припев — включай lyrics. "
        "Если пользователь просит фон, саундтрек, инструментал или не просит текст явно — делай instrumental=true и lyrics=''. "
        "description всегда пиши на английском для music-generation модели. "
        "lyrics пиши на языке пользователя, если он не просил другой язык. "
        "Если есть lyrics, структурируй их тегами [verse], [chorus], [bridge]. "
        "Припев делай короче, цепче и повторяемее, чем куплеты. "
        "Никаких пояснений, только JSON.\n\n"
        "Верни строго такой JSON:\n"
        "{\n"
        '  "title": "string",\n'
        '  "mode": "instrumental" | "song",\n'
        '  "description": "string",\n'
        '  "lyrics": "string",\n'
        '  "summary": "string"\n'
        "}"
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": raw_request},
    ]

    response = await _openai_chat(
        FIREWORKS_BASE_URL,
        FIREWORKS_API_KEY,
        QWEN_MODEL,
        messages,
    )
    return _parse_music_plan(response, raw_request)


def build_music_generation_prompt(plan: dict) -> str:
    """
    Собирает финальный prompt для backend music model.
    Даже если backend пока принимает одно поле prompt, мы отправляем
    в него структурированный пакет description + optional lyrics.
    """
    title = (plan.get("title") or "Untitled").strip()
    description = (plan.get("description") or "").strip()
    lyrics = (plan.get("lyrics") or "").strip()
    mode = (plan.get("mode") or "instrumental").strip()

    blocks = [f"TITLE: {title}"]
    if mode == "song":
        blocks.append("TYPE: vocal song")
    else:
        blocks.append("TYPE: instrumental track")
    if description:
        blocks.append(f"STYLE: {description}")
    if lyrics:
        blocks.append("LYRICS:\n" + lyrics)

    return "\n\n".join(blocks).strip()


def _parse_music_plan(raw_text: str, fallback_request: str) -> dict:
    cleaned = (raw_text or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.startswith("json"):
            cleaned = cleaned[4:].strip()

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        data = _regex_extract_music_plan(cleaned)

    title = str(data.get("title") or "Новый трек").strip()
    mode = str(data.get("mode") or "instrumental").strip().lower()
    if mode not in {"instrumental", "song"}:
        mode = "song" if any(token in fallback_request.lower() for token in ["текст", "припев", "куплет", "вокал", "песня"]) else "instrumental"

    description = str(data.get("description") or fallback_request).strip()
    lyrics = str(data.get("lyrics") or "").strip()
    summary = str(data.get("summary") or "").strip()

    if mode == "instrumental":
        lyrics = ""

    if not summary:
        summary = "Инструментальный трек" if mode == "instrumental" else "Песня с вокалом"

    return {
        "title": title[:120],
        "mode": mode,
        "description": description[:1500],
        "lyrics": lyrics[:5000],
        "summary": summary[:300],
    }


def _regex_extract_music_plan(text: str) -> dict:
    extracted = {}
    for field in ("title", "mode", "description", "lyrics", "summary"):
        pattern = rf'"{field}"\s*:\s*"((?:\\.|[^"\\])*)"'
        match = re.search(pattern, text, flags=re.DOTALL)
        if match:
            value = match.group(1)
            value = value.replace('\\"', '"').replace("\\n", "\n").replace("\\t", "\t")
            extracted[field] = value.strip()
    return extracted
