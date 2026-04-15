import asyncio
import logging
import os
from aiogram import Bot, Dispatcher
from aiohttp import web

from src.config import TG_BOT_TOKEN, validate_runtime_config
from src.database.models import init_db
from src.handlers import common, messages, media, rp
from src.webapp.server import create_web_app

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger(__name__)


async def main():
    validate_runtime_config()

    # 1. Инициализация БД
    await init_db()
    logger.info("Database initialized.")

    # 2. Создаём бота и диспетчер
    bot = Bot(token=TG_BOT_TOKEN)
    dp = Dispatcher()

    # 3. Подключаем все роутеры  (порядок важен!)
    dp.include_router(common.router)
    dp.include_router(rp.router)
    dp.include_router(media.router)
    dp.include_router(messages.router)  # текст и голос — последними

    logger.info("Bot is starting...")
    web_app = create_web_app()
    runner = web.AppRunner(web_app)
    await runner.setup()
    app_host = os.getenv("APP_HOST", "0.0.0.0")
    app_port = int(os.getenv("PORT", os.getenv("APP_PORT", "8081")))
    public_base_url = os.getenv("WEBAPP_BASE_URL", f"http://{app_host}:{app_port}")
    site = web.TCPSite(runner, app_host, app_port)
    await site.start()
    logger.info("Web App started on %s (bind %s:%s)", public_base_url, app_host, app_port)

    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
