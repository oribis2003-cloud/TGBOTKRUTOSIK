import os

from sqlalchemy import Column, Integer, String, Boolean, Text, BigInteger, text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import DeclarativeBase, sessionmaker

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///bot_data.db")

engine = create_async_engine(DATABASE_URL, echo=False)
async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id = Column(BigInteger, primary_key=True)          # Telegram user ID
    username = Column(String(64), nullable=True)
    mode = Column(String(16), default="ordinary")      # "ordinary" | "rp"
    tts_enabled = Column(Boolean, default=False)       # Автоозвучка ответов
    rp_scenario = Column(Text, nullable=True)          # Текущий сеттинг RP-сессии
    text_model = Column(String(32), default="grok")    # legacy alias for old installs
    image_model = Column(String(32), default="grok-imagine")
    ordinary_text_model = Column(String(32), default="qwen")
    rp_text_model = Column(String(32), default="grok")
    voice_model = Column(String(32), default="rachel")
    music_model = Column(String(32), default="suno-5.5")
    web_access_mode = Column(String(16), default="off")
    rp_realism = Column(String(16), default="grounded")
    rp_style = Column(String(16), default="cinematic")
    # RP личность NPC
    trust = Column(Integer, default=50)          # 0-100: доверие NPC к пользователю
    closeness = Column(Integer, default=30)      # 0-100: близость отношений
    tension = Column(Integer, default=20)        # 0-100: напряжённость
    evolution_stage = Column(String(16), default="stabilizing")  # stabilizing/adapting/deepening/flourishing
    last_interaction = Column(Text, nullable=True)  # timestamp последнего взаимодействия
    active_session_id = Column(Integer, nullable=True)


class ChatSession(Base):
    __tablename__ = "chat_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, nullable=False)
    chat_id = Column(BigInteger, nullable=False, default=0)
    message_thread_id = Column(Integer, nullable=True)
    mode = Column(String(16), nullable=False)
    title = Column(String(120), nullable=False)
    scenario = Column(Text, nullable=True)
    summary = Column(Text, nullable=True)
    scene_state = Column(Text, nullable=True)
    summarized_message_count = Column(Integer, default=0)
    is_archived = Column(Boolean, default=False)
    created_at = Column(Text, nullable=False)
    updated_at = Column(Text, nullable=False)


class MessageHistory(Base):
    __tablename__ = "message_history"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, nullable=False)
    chat_id = Column(BigInteger, nullable=False, default=0)
    message_thread_id = Column(Integer, nullable=True)
    session_id = Column(Integer, nullable=True)
    mode = Column(String(16), nullable=False)           # В каком режиме было сообщение
    role = Column(String(16), nullable=False)           # "user" | "assistant" | "system"
    content = Column(Text, nullable=False)


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        result = await conn.execute(text("PRAGMA table_info(users)"))
        existing_columns = {row[1] for row in result.fetchall()}

        migrations = {
            "ordinary_text_model": "ALTER TABLE users ADD COLUMN ordinary_text_model VARCHAR(32) DEFAULT 'qwen'",
            "rp_text_model": "ALTER TABLE users ADD COLUMN rp_text_model VARCHAR(32) DEFAULT 'grok'",
            "voice_model": "ALTER TABLE users ADD COLUMN voice_model VARCHAR(32) DEFAULT 'rachel'",
            "music_model": "ALTER TABLE users ADD COLUMN music_model VARCHAR(32) DEFAULT 'suno-5.5'",
            "web_access_mode": "ALTER TABLE users ADD COLUMN web_access_mode VARCHAR(16) DEFAULT 'off'",
            "rp_realism": "ALTER TABLE users ADD COLUMN rp_realism VARCHAR(16) DEFAULT 'grounded'",
            "rp_style": "ALTER TABLE users ADD COLUMN rp_style VARCHAR(16) DEFAULT 'cinematic'",
            "trust": "ALTER TABLE users ADD COLUMN trust INTEGER DEFAULT 50",
            "closeness": "ALTER TABLE users ADD COLUMN closeness INTEGER DEFAULT 30",
            "tension": "ALTER TABLE users ADD COLUMN tension INTEGER DEFAULT 20",
            "evolution_stage": "ALTER TABLE users ADD COLUMN evolution_stage VARCHAR(16) DEFAULT 'stabilizing'",
            "last_interaction": "ALTER TABLE users ADD COLUMN last_interaction TEXT",
            "active_session_id": "ALTER TABLE users ADD COLUMN active_session_id INTEGER",
        }

        for column_name, sql in migrations.items():
            if column_name not in existing_columns:
                await conn.execute(text(sql))

        result = await conn.execute(text("PRAGMA table_info(chat_sessions)"))
        chat_session_columns = {row[1] for row in result.fetchall()}
        if "chat_id" not in chat_session_columns:
            await conn.execute(text("ALTER TABLE chat_sessions ADD COLUMN chat_id BIGINT DEFAULT 0"))
        if "message_thread_id" not in chat_session_columns:
            await conn.execute(text("ALTER TABLE chat_sessions ADD COLUMN message_thread_id INTEGER"))
        if "scene_state" not in chat_session_columns:
            await conn.execute(text("ALTER TABLE chat_sessions ADD COLUMN scene_state TEXT"))
        if "summarized_message_count" not in chat_session_columns:
            await conn.execute(text("ALTER TABLE chat_sessions ADD COLUMN summarized_message_count INTEGER DEFAULT 0"))
        await conn.execute(text("UPDATE chat_sessions SET chat_id = user_id WHERE chat_id IS NULL OR chat_id = 0"))

        result = await conn.execute(text("PRAGMA table_info(message_history)"))
        history_columns = {row[1] for row in result.fetchall()}
        if "session_id" not in history_columns:
            await conn.execute(text("ALTER TABLE message_history ADD COLUMN session_id INTEGER"))
        if "chat_id" not in history_columns:
            await conn.execute(text("ALTER TABLE message_history ADD COLUMN chat_id BIGINT DEFAULT 0"))
        if "message_thread_id" not in history_columns:
            await conn.execute(text("ALTER TABLE message_history ADD COLUMN message_thread_id INTEGER"))
        await conn.execute(text("UPDATE message_history SET chat_id = user_id WHERE chat_id IS NULL OR chat_id = 0"))


async def get_session() -> AsyncSession:
    async with async_session() as session:
        yield session
