import asyncio
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram.client.default import DefaultBotProperties
from aiogram.types import BotCommand
from aiogram_dialog import setup_dialogs
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher
from aiogram.enums import ParseMode
from loguru import logger
from notifiers.logging import NotificationHandler
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from db.models import Base
from dialogs.account import account_dialog
from dialogs.start import start_dialog
from handlers.budget import budget_router
from handlers.delete import delete_router
from handlers.help import help_router
from handlers.start import start_router
from middlewares.database import DatabaseMiddleware
from middlewares.is_admin import IsAdminMiddleware
from middlewares.scheduler import SchedulerMiddleware
from middlewares.track_all_users import TrackAllUsersMiddleware
from utils.budget import budget_tick
from utils.scheduler import start_all_calendar_polling

load_dotenv()

TOKEN = os.getenv("TELEGRAM_TOKEN")
ADMIN_ID = os.getenv("ADMIN_ID")
DB = os.getenv("DB_URL")


async def main() -> None:
    engine = create_async_engine(url=DB, echo=True)
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    # Создаем таблицы, только если они не существуют
    async with engine.begin() as conn:
        # await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all, checkfirst=True)

    dp = Dispatcher(
        db_engine=engine,
        admin_id=ADMIN_ID,
        sessionmaker=sessionmaker
    )
    dp.include_router(start_router)
    dp.include_router(start_dialog)
    dp.include_router(account_dialog)
    dp.include_router(help_router)
    dp.include_router(delete_router)
    dp.include_router(budget_router)
    setup_dialogs(dp)

    bot = Bot(token=TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    bot_commands = [
        BotCommand(command='start', description='Main menu'),
        BotCommand(command='help', description='Info'),
        BotCommand(command='delete', description='Delete account'),
    ]
    await bot.set_my_commands(commands=bot_commands)

    # Инициализация APScheduler
    scheduler = AsyncIOScheduler()
    # Активация пользовательских таймеров
    await start_all_calendar_polling(bot, sessionmaker, scheduler)
    # Напоминания о платежах: раз в 55-70 минут (и сразу после 10:00 по Москве уходят новые)
    scheduler.add_job(budget_tick, IntervalTrigger(minutes=55, jitter=15 * 60),
                      kwargs={'bot': bot, 'sessionmaker': sessionmaker}, id='budget_tick',
                      next_run_time=datetime.now(ZoneInfo('Europe/Moscow')) + timedelta(seconds=30))
    scheduler.start()

    dp.update.outer_middleware(IsAdminMiddleware())
    dp.update.outer_middleware(DatabaseMiddleware(sessionmaker))
    dp.update.outer_middleware(TrackAllUsersMiddleware())
    dp.update.middleware(SchedulerMiddleware(scheduler))

    await dp.start_polling(bot)


if __name__ == "__main__":
    # Конфигурируем логирование
    params = {'token': TOKEN, 'chat_id': ADMIN_ID}
    telegram_handler = NotificationHandler("telegram", defaults=params)
    logger.add(telegram_handler, level="INFO", format="{level} {message}")
    logger.add("debug.log", rotation="1 MB")
    logger.info("✅ CrewBot started.")
    asyncio.run(main())
