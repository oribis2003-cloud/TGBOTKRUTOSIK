from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import MODE_ORDINARY, MODE_RP
from src.database.models import ChatSession, MessageHistory, User


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_chat_id(user_id: int, chat_id: int | None) -> int:
    return chat_id if chat_id is not None else user_id


def _session_matches_context(chat_session: ChatSession, chat_id: int | None, message_thread_id: int | None) -> bool:
    if chat_id is None:
        return True
    if chat_session.chat_id != chat_id:
        return False
    return chat_session.message_thread_id == message_thread_id


def _apply_session_context_filter(query, user_id: int, chat_id: int | None, message_thread_id: int | None):
    query = query.where(ChatSession.user_id == user_id)
    if chat_id is None:
        return query
    query = query.where(ChatSession.chat_id == chat_id)
    if message_thread_id is None:
        return query.where(ChatSession.message_thread_id.is_(None))
    return query.where(ChatSession.message_thread_id == message_thread_id)


def _apply_history_context_filter(query, user_id: int, chat_id: int | None, message_thread_id: int | None):
    query = query.where(MessageHistory.user_id == user_id)
    if chat_id is None:
        return query
    query = query.where(MessageHistory.chat_id == chat_id)
    if message_thread_id is None:
        return query.where(MessageHistory.message_thread_id.is_(None))
    return query.where(MessageHistory.message_thread_id == message_thread_id)


async def get_or_create_user(
    session: AsyncSession,
    user_id: int,
    username: str = None,
    chat_id: int | None = None,
    message_thread_id: int | None = None,
) -> User:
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

    if getattr(user, "image_model", None) in {None, ""}:
        user.image_model = "grok-imagine"
        await session.commit()
        await session.refresh(user)

    scoped_chat_id = _normalize_chat_id(user_id, chat_id) if chat_id is not None else None
    active = await get_active_session(
        session,
        user_id,
        None,
        chat_id=scoped_chat_id,
        message_thread_id=message_thread_id,
        create_if_missing=True,
    )
    if active and user.active_session_id != active.id:
        user.active_session_id = active.id
        user.mode = active.mode
        if active.mode == MODE_RP and active.scenario:
            user.rp_scenario = active.scenario
        await session.commit()
        await session.refresh(user)
    return user


async def update_user_mode(
    session: AsyncSession,
    user_id: int,
    mode: str,
    chat_id: int | None = None,
    message_thread_id: int | None = None,
) -> None:
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        return

    scoped_chat_id = _normalize_chat_id(user_id, chat_id) if chat_id is not None else None
    user.mode = mode
    active = await get_active_session(
        session,
        user_id,
        mode,
        chat_id=scoped_chat_id,
        message_thread_id=message_thread_id,
        create_if_missing=True,
    )
    if active:
        user.active_session_id = active.id
        if active.mode == MODE_RP and active.scenario:
            user.rp_scenario = active.scenario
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


async def add_message(
    session: AsyncSession,
    user_id: int,
    mode: str,
    role: str,
    content: str,
    session_id: int | None = None,
    chat_id: int | None = None,
    message_thread_id: int | None = None,
) -> None:
    scoped_chat_id = _normalize_chat_id(user_id, chat_id)
    if session_id is None:
        active = await get_active_session(
            session,
            user_id,
            mode,
            chat_id=scoped_chat_id,
            message_thread_id=message_thread_id,
            create_if_missing=True,
        )
        session_id = active.id if active else None

    msg = MessageHistory(
        user_id=user_id,
        chat_id=scoped_chat_id,
        message_thread_id=message_thread_id,
        session_id=session_id,
        mode=mode,
        role=role,
        content=content,
    )
    session.add(msg)
    if session_id:
        current_session = await get_session_by_id(
            session,
            user_id,
            session_id,
            chat_id=scoped_chat_id,
            message_thread_id=message_thread_id,
        )
        if current_session:
            current_session.updated_at = _now_iso()
    await session.commit()


async def get_history(
    session: AsyncSession,
    user_id: int,
    mode: str,
    limit: int = 40,
    session_id: int | None = None,
    chat_id: int | None = None,
    message_thread_id: int | None = None,
) -> list[dict]:
    scoped_chat_id = _normalize_chat_id(user_id, chat_id)
    if session_id is None:
        active = await get_active_session(
            session,
            user_id,
            mode,
            chat_id=scoped_chat_id,
            message_thread_id=message_thread_id,
            create_if_missing=True,
        )
        session_id = active.id if active else None

    query = _apply_history_context_filter(select(MessageHistory), user_id, scoped_chat_id, message_thread_id)
    if session_id is not None:
        query = query.where(MessageHistory.session_id == session_id)
    else:
        query = query.where(MessageHistory.mode == mode)

    result = await session.execute(query.order_by(MessageHistory.id.desc()).limit(limit))
    rows = result.scalars().all()
    return [{"role": row.role, "content": row.content} for row in reversed(rows)]


async def get_session_messages_count(
    session: AsyncSession,
    user_id: int,
    session_id: int,
    chat_id: int | None = None,
    message_thread_id: int | None = None,
) -> int:
    scoped_chat_id = _normalize_chat_id(user_id, chat_id)
    query = _apply_history_context_filter(select(MessageHistory.id), user_id, scoped_chat_id, message_thread_id).where(
        MessageHistory.session_id == session_id
    )
    result = await session.execute(query)
    return len(result.fetchall())


async def get_recent_session_messages(
    session: AsyncSession,
    user_id: int,
    session_id: int,
    limit: int = 24,
    chat_id: int | None = None,
    message_thread_id: int | None = None,
) -> list[dict]:
    scoped_chat_id = _normalize_chat_id(user_id, chat_id)
    query = _apply_history_context_filter(select(MessageHistory), user_id, scoped_chat_id, message_thread_id).where(
        MessageHistory.session_id == session_id
    )
    result = await session.execute(query.order_by(MessageHistory.id.desc()).limit(limit))
    rows = result.scalars().all()
    return [{"role": row.role, "content": row.content} for row in reversed(rows)]


async def update_session_narrative_memory(
    session: AsyncSession,
    user_id: int,
    session_id: int,
    summary: str,
    scene_state: str,
    summarized_message_count: int,
    chat_id: int | None = None,
    message_thread_id: int | None = None,
) -> ChatSession | None:
    scoped_chat_id = _normalize_chat_id(user_id, chat_id)
    chat_session = await get_session_by_id(
        session,
        user_id,
        session_id,
        chat_id=scoped_chat_id,
        message_thread_id=message_thread_id,
    )
    if not chat_session:
        return None

    chat_session.summary = summary.strip() if summary else None
    chat_session.scene_state = scene_state.strip() if scene_state else None
    chat_session.summarized_message_count = summarized_message_count
    chat_session.updated_at = _now_iso()
    await session.commit()
    await session.refresh(chat_session)
    return chat_session


async def clear_history(
    session: AsyncSession,
    user_id: int,
    mode: str = None,
    session_id: int | None = None,
    chat_id: int | None = None,
    message_thread_id: int | None = None,
) -> None:
    scoped_chat_id = _normalize_chat_id(user_id, chat_id) if chat_id is not None else None
    query = _apply_history_context_filter(delete(MessageHistory), user_id, scoped_chat_id, message_thread_id)
    if session_id is not None:
        query = query.where(MessageHistory.session_id == session_id)
    elif mode:
        query = query.where(MessageHistory.mode == mode)
    await session.execute(query)
    if session_id is not None:
        target_session = await get_session_by_id(
            session,
            user_id,
            session_id,
            chat_id=scoped_chat_id,
            message_thread_id=message_thread_id,
        )
        if target_session:
            target_session.summary = None
            target_session.scene_state = None
            target_session.summarized_message_count = 0
            target_session.updated_at = _now_iso()
    await session.commit()


async def _build_default_session_title(
    session: AsyncSession,
    user_id: int,
    mode: str,
    chat_id: int,
    message_thread_id: int | None = None,
) -> str:
    result = await session.execute(
        _apply_session_context_filter(select(ChatSession), user_id, chat_id, message_thread_id).where(ChatSession.mode == mode)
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
    chat_id: int | None = None,
    message_thread_id: int | None = None,
) -> ChatSession:
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        user = User(id=user_id, mode=MODE_ORDINARY, tts_enabled=False)
        session.add(user)
        await session.commit()
        await session.refresh(user)

    scoped_chat_id = _normalize_chat_id(user_id, chat_id)
    title = (title or await _build_default_session_title(session, user_id, mode, scoped_chat_id, message_thread_id)).strip()[:120]
    now = _now_iso()
    chat_session = ChatSession(
        user_id=user_id,
        chat_id=scoped_chat_id,
        message_thread_id=message_thread_id,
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


async def get_session_by_id(
    session: AsyncSession,
    user_id: int,
    session_id: int,
    chat_id: int | None = None,
    message_thread_id: int | None = None,
) -> ChatSession | None:
    query = select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == user_id)
    if chat_id is not None:
        query = query.where(ChatSession.chat_id == chat_id)
        if message_thread_id is None:
            query = query.where(ChatSession.message_thread_id.is_(None))
        else:
            query = query.where(ChatSession.message_thread_id == message_thread_id)
    result = await session.execute(query)
    return result.scalar_one_or_none()


async def list_sessions(
    session: AsyncSession,
    user_id: int,
    include_archived: bool = False,
    chat_id: int | None = None,
    message_thread_id: int | None = None,
) -> list[ChatSession]:
    scoped_chat_id = _normalize_chat_id(user_id, chat_id) if chat_id is not None else None
    query = _apply_session_context_filter(select(ChatSession), user_id, scoped_chat_id, message_thread_id)
    if not include_archived:
        query = query.where(ChatSession.is_archived == False)  # noqa: E712
    result = await session.execute(query.order_by(ChatSession.updated_at.desc(), ChatSession.id.desc()))
    return list(result.scalars().all())


async def get_active_session(
    session: AsyncSession,
    user_id: int,
    mode: str | None = None,
    create_if_missing: bool = True,
    chat_id: int | None = None,
    message_thread_id: int | None = None,
) -> ChatSession | None:
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        user = User(id=user_id, mode=MODE_ORDINARY, tts_enabled=False)
        session.add(user)
        await session.commit()
        await session.refresh(user)

    scoped_chat_id = _normalize_chat_id(user_id, chat_id) if chat_id is not None else None

    if user.active_session_id:
        active = await get_session_by_id(session, user_id, user.active_session_id)
        if active and not active.is_archived and (mode is None or active.mode == mode) and _session_matches_context(active, scoped_chat_id, message_thread_id):
            if active.mode == MODE_RP and active.scenario and user.rp_scenario != active.scenario:
                user.rp_scenario = active.scenario
                await session.commit()
            user.mode = active.mode
            if user.active_session_id != active.id:
                user.active_session_id = active.id
                await session.commit()
            return active

    base_query = _apply_session_context_filter(select(ChatSession), user_id, scoped_chat_id, message_thread_id).where(
        ChatSession.is_archived == False,  # noqa: E712
    )

    if mode is None:
        result = await session.execute(base_query.order_by(ChatSession.updated_at.desc(), ChatSession.id.desc()))
        existing = result.scalars().first()
        if existing:
            user.active_session_id = existing.id
            user.mode = existing.mode
            if existing.mode == MODE_RP and existing.scenario:
                user.rp_scenario = existing.scenario
            await session.commit()
            return existing
        mode = user.mode

    query = base_query.where(ChatSession.mode == mode)
    result = await session.execute(query.order_by(ChatSession.updated_at.desc(), ChatSession.id.desc()))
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

    return await create_session(
        session,
        user_id,
        mode,
        activate=True,
        chat_id=scoped_chat_id,
        message_thread_id=message_thread_id,
    )


async def switch_active_session(
    session: AsyncSession,
    user_id: int,
    session_id: int,
    chat_id: int | None = None,
    message_thread_id: int | None = None,
) -> ChatSession | None:
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        return None

    scoped_chat_id = _normalize_chat_id(user_id, chat_id)
    chat_session = await get_session_by_id(
        session,
        user_id,
        session_id,
        chat_id=scoped_chat_id,
        message_thread_id=message_thread_id,
    )
    if not chat_session or chat_session.is_archived:
        return None

    user.active_session_id = chat_session.id
    user.mode = chat_session.mode
    if chat_session.mode == MODE_RP:
        user.rp_scenario = chat_session.scenario
    await session.commit()
    await session.refresh(user)
    return chat_session


async def archive_session(
    session: AsyncSession,
    user_id: int,
    session_id: int,
    chat_id: int | None = None,
    message_thread_id: int | None = None,
) -> ChatSession | None:
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        return None

    scoped_chat_id = _normalize_chat_id(user_id, chat_id)
    chat_session = await get_session_by_id(
        session,
        user_id,
        session_id,
        chat_id=scoped_chat_id,
        message_thread_id=message_thread_id,
    )
    if not chat_session:
        return None

    chat_session.is_archived = True
    chat_session.updated_at = _now_iso()
    await session.commit()

    if user.active_session_id == session_id:
        replacement = await get_active_session(
            session,
            user_id,
            user.mode,
            create_if_missing=True,
            chat_id=scoped_chat_id,
            message_thread_id=message_thread_id,
        )
        user.active_session_id = replacement.id if replacement else None
        await session.commit()

    return chat_session


async def update_relationship(
    session: AsyncSession,
    user_id: int,
    trust_delta: int = 0,
    closeness_delta: int = 0,
    tension_delta: int = 0,
) -> dict:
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
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user:
        user.evolution_stage = stage
        await session.commit()


async def touch_interaction(session: AsyncSession, user_id: int) -> None:
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user:
        user.last_interaction = datetime.now(timezone.utc).isoformat()
        await session.commit()


async def get_relationship_state(session: AsyncSession, user_id: int) -> dict | None:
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
