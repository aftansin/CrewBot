"""Точка входа."""

from __future__ import annotations

import asyncio
import logging
import sys
from datetime import datetime, timedelta

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.aeroflot_portal.client import PortalClient
from app.bot.handlers import admin as admin_handlers
from app.bot.handlers import budget as budget_handlers
from app.bot.handlers import user as user_handlers
from app.bot.middlewares import DatabaseMiddleware, PilotMiddleware
from app.budget.service import budget_tick
from app.config import get_settings
from app.db.base import create_engine, create_session_factory
from app.scheduler import PollManager
from app.security.crypto import get_crypto
from app.sync.service import SyncService
from app.weather.service import weather_tick

logger = logging.getLogger(__name__)

BOT_COMMANDS = [
    BotCommand(command="start", description="Меню"),
    BotCommand(command="plan", description="Календарь"),
    BotCommand(command="stats", description="Налёт за месяц"),
    BotCommand(command="settings", description="Настройки"),
    BotCommand(command="help", description="Справка"),
    BotCommand(command="delete", description="Удалить мои данные"),
]


def setup_logging(level: str) -> None:
    """Логи идут в stdout — их забирает docker logs.

    Старая версия слала каждый INFO админу в Telegram синхронным HTTP
    из-под асинхронного цикла. Это блокировало loop и заваливало чат.
    """
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
        stream=sys.stdout,
    )
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)
    logging.getLogger("apscheduler.executors.default").setLevel(logging.WARNING)


async def run() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)

    if not settings.admin_ids:
        logger.warning("ADMIN_IDS пуст — админские функции будут недоступны")

    engine = create_engine(settings.database_url)
    session_factory = create_session_factory(engine)

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    crypto = get_crypto(settings.credential_enc_key)
    portal_client = PortalClient(
        base_url=settings.portal_base_url,
        login_path=settings.portal_login_path,
        refresh_path=settings.portal_refresh_path,
        calendar_path=settings.portal_calendar_path,
        timeout_seconds=settings.http_timeout_seconds,
        retries=settings.http_retries,
        proxies=settings.calendar_proxies,
        user_agent=settings.calendar_user_agent,
    )
    if settings.calendar_proxies:
        logger.info("Запросы к личному кабинету через прокси: %s узла(ов)",
                    len(settings.calendar_proxies))
    await portal_client.start()

    sync_service = SyncService(bot, session_factory, portal_client, crypto, settings)
    scheduler = AsyncIOScheduler(timezone=settings.default_timezone)
    poll_manager = PollManager(scheduler, sync_service, session_factory, settings)

    dp = Dispatcher(
        storage=MemoryStorage(),
        settings=settings,
        sync_service=sync_service,
        poll_manager=poll_manager,
        portal_client=portal_client,
        crypto=crypto,
    )

    # Порядок важен: сессия -> пилот. PilotMiddleware читает data["session"].
    dp.update.outer_middleware(DatabaseMiddleware(session_factory))
    dp.update.outer_middleware(PilotMiddleware(settings))

    dp.include_router(admin_handlers.router)
    dp.include_router(budget_handlers.router)
    dp.include_router(user_handlers.router)

    await bot.set_my_commands(BOT_COMMANDS)

    scheduler.start()
    await poll_manager.restore_all()
    if settings.weather_enabled:
        scheduler.add_job(
            weather_tick,
            IntervalTrigger(minutes=5),
            kwargs={"bot": bot, "session_factory": session_factory, "settings": settings},
            id="weather_tick",
            replace_existing=True,
            coalesce=True,
            max_instances=1,
        )
        logger.info("Погода перед вылетом включена")
    if settings.budget_ics_url and settings.budget_chat:
        # Раз в 55-70 минут; сразу после 10:00 по Москве уходят новые напоминания.
        scheduler.add_job(
            budget_tick,
            IntervalTrigger(minutes=55, jitter=15 * 60),
            kwargs={"bot": bot, "sessionmaker": session_factory, "settings": settings},
            id="budget_tick",
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            next_run_time=datetime.now(settings.default_tz) + timedelta(seconds=30),
        )
        logger.info("Напоминания о платежах включены")
    logger.info("CrewBot запущен")

    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        logger.info("Останавливаюсь\u2026")
        scheduler.shutdown(wait=False)
        await portal_client.close()
        await bot.session.close()
        await engine.dispose()


def main() -> None:
    try:
        asyncio.run(run())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Остановлено")


if __name__ == "__main__":
    main()
