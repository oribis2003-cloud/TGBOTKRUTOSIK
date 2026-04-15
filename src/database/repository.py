from datetime import datetime, timezone

from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import AsyncSession
from src.database.models import User, MessageHistory, ChatSession
from src.config import MODE_ORDINARY, MODE_RP


async def get_or_create_user(session: AsyncSession, user_id: int, username: str = None) -> User:
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        user = User(id=user_id, username=username, mode=MODE_ORDINARY, tts_enabled=False)
        session.add(user)
        await session.commit()
        await session.refresh(user)
    elif username and not user.username:
        user.username = username
        await session.commit()
        await session.refresh(user)

    # Нормализуем только пустые старые профили, не переписывая валидный выбор пользователя.
    if getattr(user, "image_model", None) in {None, ""}:
        user.image_model = "grok-imagine"
        await session.commit()
        await session.refresh(user)

    if not user.active_session_id:
        active = await get_active_session(session, user_id, user.mode, create_if_missing=True)
        if active:
            user.active_session_id = active.id
            await session.commit()
            await session.refresh(user)
    return user


async def update_user_mode(session: AsyncSession, user_id: int, mode: str) -> None:
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user:
        user.mode = mode
        active = await get_active_session(session, user_id, mode, create_if_missing=True)
        if active:
            user.active_session_id = active.id
        await session.commit()


async def update_user_text_model(session: AsyncSession, user_id: int, model: str) -> None:
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user:
        user.text_model = model
        user.ordinary_text_model = model
        await session.commit()


async def update_user_settings(session: AsyncSession, user_id: int, **fields) -> User | None:
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        return None

    for key, value in fields.items():
        if hasattr(user, key):
            setattr(user, key, value)

    if "ordinary_text_model" in fields and hasattr(user, "text_model"):
        user.text_model = fields["ordinary_text_model"]

    await session.commit()
    await session.refresh(user)
    return user


async def update_user_image_model(session: AsyncSession, user_id: int, model: str) -> None:
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user:
        user.image_model = model
        await session.commit()


async def toggle_tts(session: AsyncSession, user_id: int) -> bool:
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user:
        user.tts_enabled = not user.tts_enabled
        await session.commit()
        return user.tts_enabled
    return False


async def set_rp_scenario(session: AsyncSession, user_id: int, scenario: str) -> None:
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user:
        user.rp_scenario = scenario
        await session.commit()


async def add_message(session: AsyncSession, user_id: int, mode: str, role: str, content: str, session_id: int | None = None) -> None:
    if session_id is None:
        active = await get_active_session(session, user_id, mode, create_if_missing=True)
        session_id = active.id if active else None

    msg = MessageHistory(user_id=user_id, session_id=session_id, mode=mode, role=role, content=content)
    session.add(msg)
    if session_id:
        current_session = await get_session_by_id(session, user_id, session_id)
        if current_session:
            current_session.updated_at = _now_iso()
    await session.commit()


async def get_history(session: AsyncSession, user_id: int, mode: str, limit: int = 40, session_id: int | None = None) -> list[dict]:
    """Получить последние N сообщений истории для конкретного режима."""
    if session_id is None:
        active = await get_active_session(session, user_id, mode, create_if_missing=True)
        session_id = active.id if active else None

    query = select(MessageHistory).where(MessageHistory.user_id == user_id)
    if session_id is not None:
        query = query.where(MessageHistory.session_id == session_id)
    else:
        query = query.where(MessageHistory.mode == mode)

    result = await session.execute(query.order_by(MessageHistory.id.desc()).limit(limit))
    rows = result.scalars().all()
    return [{"role": r.role, "content": r.content} for r in reversed(rows)]


async def clear_history(session: AsyncSession, user_id: int, mode: str = None, session_id: int | None = None) -> None:
    """Очистить историю. Если mode=None — очищает всю историю."""
    query = delete(MessageHistory).where(MessageHistory.user_id == user_id)
    if session_id is not None:
        query = query.where(MessageHistory.session_id == session_id)
    elif mode:
        query = query.where(MessageHistory.mode == mode)
    await session.execute(query)
    await session.commit()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _build_default_session_title(session: AsyncSession, user_id: int, mode: str) -> str:
    result = await session.execute(
        select(ChatSession).where(ChatSession.user_id == user_id, ChatSession.mode == mode)
    )
    count = len(result.scalars().all()) + 1
    prefix = "Обычный чат" if mode == MODE_ORDINARY else "Жизнь"
    return f"{prefix} #{count}"


async def create_session(
    session: AsyncSession,
    user_id: int,
    mode: str,
    title: str | None = None,
    scenario: str | None = None,
    activate: bool = True,
) -> ChatSession:
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        user = User(id=user_id, mode=MODE_ORDINARY, tts_enabled=False)
        session.add(user)
        await session.commit()
        await session.refresh(user)
    title = (title or await _build_default_session_title(session, user_id, mode)).strip()[:120]
    now = _now_iso()
    chat_session = ChatSession(
        user_id=user_id,
        mode=mode,
        title=title,
        scenario=scenario,
        created_at=now,
        updated_at=now,
        is_archived=False,
    )
    session.add(chat_session)
    await session.commit()
    await session.refresh(chat_session)

    if activate:
        user.mode = mode
        user.active_session_id = chat_session.id
        if mode == MODE_RP and scenario is not None:
            user.rp_scenario = scenario
        await session.commit()
        await session.refresh(user)

    return chat_session


async def get_session_by_id(session: AsyncSession, user_id: int, session_id: int) -> ChatSession | None:
    result = await session.execute(
        select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == user_id)
    )
    return result.scalar_one_or_none()


async def list_sessions(session: AsyncSession, user_id: int, include_archived: bool = False) -> list[ChatSession]:
    query = select(ChatSession).where(ChatSession.user_id == user_id)
    if not include_archived:
        query = query.where(ChatSession.is_archived == False)  # noqa: E712
    result = await session.execute(query.order_by(ChatSession.updated_at.desc(), ChatSession.id.desc()))
    return list(result.scalars().all())


async def get_active_session(
    session: AsyncSession,
    user_id: int,
    mode: str | None = None,
    create_if_missing: bool = True,
) -> ChatSession | None:
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        user = User(id=user_id, mode=MODE_ORDINARY, tts_enabled=False)
        session.add(user)
        await session.commit()
        await session.refresh(user)

    if user.active_session_id:
        active = await get_session_by_id(session, user_id, user.active_session_id)
        if active and not active.is_archived and (mode is None or active.mode == mode):
            if mode == MODE_RP and active.scenario and user.rp_scenario != active.scenario:
                user.rp_scenario = active.scenario
                await session.commit()
            return active

    if mode is None:
        mode = user.mode

    result = await session.execute(
        select(ChatSession).where(
            ChatSession.user_id == user_id,
            ChatSession.mode == mode,
            ChatSession.is_archived == False,  # noqa: E712
        ).order_by(ChatSession.updated_at.desc(), ChatSession.id.desc())
    )
    existing = result.scalars().first()
    if existing:
        user.active_session_id = existing.id
        user.mode = existing.mode
        if existing.mode == MODE_RP and existing.scenario:
            user.rp_scenario = existing.scenario
        await session.commit()
        return existing

    if not create_if_missing:
        return None

    return await create_session(session, user_id, mode, activate=True)


async def switch_active_session(session: AsyncSession, user_id: int, session_id: int) -> ChatSession | None:
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        return None
    chat_session = await get_session_by_id(session, user_id, session_id)
    if not chat_session or chat_session.is_archived:
        return None
    user.active_session_id = chat_session.id
    user.mode = chat_session.mode
    if chat_session.mode == MODE_RP:
        user.rp_scenario = chat_session.scenario
    await session.commit()
    await session.refresh(user)
    return chat_session


async def archive_session(session: AsyncSession, user_id: int, session_id: int) -> ChatSession | None:
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        return None
    chat_session = await get_session_by_id(session, user_id, session_id)
    if not chat_session:
        return None

    chat_session.is_archived = True
    chat_session.updated_at = _now_iso()
    await session.commit()

    if user.active_session_id == session_id:
        replacement = await get_active_session(session, user_id, user.mode, create_if_missing=True)
        user.active_session_id = replacement.id if replacement else None
        await session.commit()

    return chat_session


# ────────────────────── RP ЛИЧНОСТЬ ────────────────────── #

async def update_relationship(session: AsyncSession, user_id: int, trust_delta: int = 0, closeness_delta: int = 0, tension_delta: int = 0) -> dict:
    """Обновить метрики отношений. Значения 0-100."""
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        return {}

    user.trust = max(0, min(100, user.trust + trust_delta))
    user.closeness = max(0, min(100, user.closeness + closeness_delta))
    user.tension = max(0, min(100, user.tension + tension_delta))
    await session.commit()
    return {"trust": user.trust, "closeness": user.closeness, "tension": user.tension}


async def update_evolution(session: AsyncSession, user_id: int, stage: str) -> None:
    """Обновить стадию эволюции NPC."""
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user:
        user.evolution_stage = stage
        await session.commit()


async def touch_interaction(session: AsyncSession, user_id: int) -> None:
    """Зафиксировать время последнего взаимодействия."""
    from datetime import datetime, timezone
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user:
        user.last_interaction = datetime.now(timezone.utc).isoformat()
        await session.commit()


async def get_relationship_state(session: AsyncSession, user_id: int) -> dict | None:
    """Получить текущее состояние отношений NPC."""
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        return None
    return {
        "trust": user.trust,
        "closeness": user.closeness,
        "tension": user.tension,
        "evolution_stage": user.evolution_stage,
        "last_interaction": user.last_interaction,
    }
