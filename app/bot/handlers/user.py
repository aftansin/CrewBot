"""Пользовательские хендлеры."""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.aeroflot_portal.client import PortalAuthError, PortalClient, PortalError
from app.bot import calendar_view as cv
from app.bot import keyboards as kb
from app.config import Settings
from app.db import repo
from app.db.models import Pilot, SyncStatus
from app.icalendar_feed.parse import month_bounds
from app.scheduler import PollManager
from app.security.crypto import Crypto
from app.sync.render import (
    KIND_ICON,
    KIND_LABEL,
    esc,
    event_card,
    fmt_minutes,
    render_diff,
)
from app.sync.service import SyncService

logger = logging.getLogger(__name__)
router = Router(name="user")


class PortalAuthStates(StatesGroup):
    waiting_for_login = State()
    waiting_for_password = State()


# --------------------------------------------------------------------------
# Вспомогательное
# --------------------------------------------------------------------------


def pilot_tz(pilot: Pilot, settings: Settings) -> ZoneInfo:
    try:
        return ZoneInfo(pilot.timezone)
    except Exception:  # noqa: BLE001
        return settings.default_tz


async def show_menu(target: Message | CallbackQuery, pilot: Pilot, is_admin: bool) -> None:
    greeting = pilot.display_name
    if pilot.portal_linked:
        text = (
            f"\U0001f6eb <b>CrewBot</b>\n\n"
            f"{esc(greeting)}\n"
            f"\u2705 Личный кабинет подключён ({esc(pilot.portal_login or '')})\n"
            f"{_sync_status_line(pilot)}"
        )
    else:
        text = (
            "\U0001f6eb <b>CrewBot</b>\n\n"
            "\u274c Личный кабинет не подключён\n\n"
            "Нажмите «Войти в личный кабинет» и укажите логин и пароль "
            "от crew-pers-area.aeroflot.ru."
        )
    markup = kb.main_menu(has_link=pilot.portal_linked, is_admin=is_admin)
    await _render(target, text, markup)


def _sync_status_line(pilot: Pilot) -> str:
    if pilot.last_sync_at is None:
        return "Последняя проверка: ещё не было."
    stamp = pilot.last_sync_at.astimezone(ZoneInfo(pilot.timezone)).strftime("%d.%m %H:%M")
    if pilot.last_sync_status is SyncStatus.OK:
        return f"Последняя проверка: {stamp}"
    return f"Последняя проверка: {stamp} \u26a0\ufe0f {esc(pilot.last_sync_error or '')}"


async def _render(target: Message | CallbackQuery, text: str, markup=None) -> None:
    """Редактирует сообщение для callback и отправляет новое для команды."""
    if isinstance(target, CallbackQuery):
        if target.message is None:
            return
        try:
            await target.message.edit_text(text, reply_markup=markup)
        except TelegramBadRequest as exc:
            # "message is not modified" — нормальная ситуация при повторном нажатии.
            if "message is not modified" not in str(exc):
                await target.message.answer(text, reply_markup=markup)
    else:
        await target.answer(text, reply_markup=markup)


# --------------------------------------------------------------------------
# Команды
# --------------------------------------------------------------------------


@router.message(CommandStart())
async def cmd_start(
    message: Message, pilot: Pilot, is_admin: bool, is_new_pilot: bool, state: FSMContext
) -> None:
    await state.clear()
    if is_new_pilot:
        await message.answer(
            "\U0001f44b Привет! Я слежу за вашим рабочим планом.\n\n"
            "Нажмите «Войти в личный кабинет» и пришлите логин и пароль "
            "от crew-pers-area.aeroflot.ru — дальше я буду сам проверять "
            "план и сообщать об изменениях."
        )
    await show_menu(message, pilot, is_admin)


@router.message(Command("help"))
async def cmd_help(message: Message, settings: Settings) -> None:
    await message.answer(
        "<b>Что умеет бот</b>\n\n"
        "\u2022 Следит за планом в личном кабинете и присылает новые события, "
        "изменения времени и отмены.\n"
        "\u2022 Считает налёт за месяц.\n"
        "\u2022 Показывает план на ближайшее время.\n\n"
        "<b>Команды</b>\n"
        "/start — меню\n"
        "/plan — календарь\n"
        "/stats — налёт\n"
        "/settings — интервал проверки и уведомления\n"
        "/delete — удалить все свои данные\n\n"
        "Логин и пароль — те же, что для входа на "
        f"<code>{esc(settings.portal_base_url)}</code>. Пароль хранится "
        "в зашифрованном виде и нужен только для автоматического входа.",
        reply_markup=kb.back_to_menu(),
    )


@router.message(Command("menu"))
async def cmd_menu(message: Message, pilot: Pilot, is_admin: bool) -> None:
    await show_menu(message, pilot, is_admin)


# --------------------------------------------------------------------------
# Вход в личный кабинет
# --------------------------------------------------------------------------


@router.callback_query(kb.MenuCB.filter(F.action == "link"))
async def ask_for_login(call: CallbackQuery, state: FSMContext, settings: Settings) -> None:
    await state.set_state(PortalAuthStates.waiting_for_login)
    await _render(
        call,
        "Пришлите логин личного кабинета "
        f"(тот же, что для входа на <code>{esc(settings.portal_base_url)}</code>).\n\n"
        "Отменить — /menu",
        kb.back_to_menu("\u274c Отмена"),
    )
    await call.answer()


@router.message(StateFilter(PortalAuthStates.waiting_for_login), F.text)
async def receive_login(message: Message, state: FSMContext) -> None:
    login = (message.text or "").strip()
    if not login or " " in login:
        await message.answer("\u274c Не похоже на логин. Пришлите ещё раз.")
        return

    await state.update_data(portal_login=login)
    await state.set_state(PortalAuthStates.waiting_for_password)
    await message.answer(
        "Теперь пришлите пароль.\n\n"
        "Сообщение с паролем я сразу удалю из чата — в истории он не "
        "останется. Храню я его в зашифрованном виде и использую только "
        "для автоматического входа в личный кабинет.\n\n"
        "Отменить — /menu",
        reply_markup=kb.back_to_menu("\u274c Отмена"),
    )


@router.message(StateFilter(PortalAuthStates.waiting_for_password), F.text)
async def receive_password(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    pilot: Pilot,
    is_admin: bool,
    portal_client: PortalClient,
    crypto: Crypto,
    sync_service: SyncService,
    poll_manager: PollManager,
) -> None:
    password = message.text or ""
    data = await state.get_data()
    login = data.get("portal_login")

    # Пароль не должен оставаться в истории чата ни секунды дольше
    # необходимого — удаляем, что бы ни случилось дальше.
    try:
        await message.delete()
    except TelegramBadRequest:
        logger.warning("Не удалось удалить сообщение с паролем пилота %s", pilot.id)

    if not login:
        await message.answer("\u274c Сессия входа истекла, начните заново: /menu")
        await state.clear()
        return

    status = await message.answer("\u23f3 Проверяю логин и пароль\u2026")

    try:
        result = await portal_client.login(login, password)
    except PortalAuthError:
        await status.edit_text(
            "\u274c Неверный логин или пароль. Пришлите пароль ещё раз, "
            "или /menu для отмены."
        )
        return
    except PortalError as exc:
        await status.edit_text(
            f"\u26a0\ufe0f Портал недоступен: <code>{esc(str(exc))}</code>\n"
            "Попробуйте ещё раз позже."
        )
        await state.clear()
        return

    await repo.set_portal_credentials(
        session,
        pilot,
        login=login,
        password_enc=crypto.encrypt(password),
        access_token_enc=crypto.encrypt(result.tokens.access_token),
        refresh_token_enc=crypto.encrypt(result.tokens.refresh_token),
        expires_at=result.tokens.expires_at,
    )
    await repo.update_full_name(
        session, pilot, result.identity.surname, result.identity.first_name,
        result.identity.patronymic,
    )
    await session.commit()
    await state.clear()

    await status.edit_text("\u2705 Вход выполнен. Загружаю план\u2026")
    sync_result = await sync_service.sync_pilot(pilot.id, notify=False)

    if not sync_result.ok:
        await status.edit_text(
            "\u26a0\ufe0f Вход выполнен, но план загрузить не удалось.\n"
            f"<code>{esc(sync_result.error or 'неизвестная ошибка')}</code>\n"
            "Попробуйте «Обновить» из меню.",
            reply_markup=kb.back_to_menu(),
        )
        await session.refresh(pilot)
        poll_manager.schedule(pilot.id, pilot.poll_interval_minutes)
        poll_manager.schedule_backup(pilot.id)
        return

    poll_manager.schedule(pilot.id, pilot.poll_interval_minutes)
    await session.refresh(pilot)
    loaded = await repo.count_events(session, pilot.id)
    await status.edit_text(
        f"\u2705 Личный кабинет подключён. Загружено событий: <b>{loaded}</b>.\n"
        f"Буду проверять план каждые {pilot.poll_interval_minutes} мин "
        "и присылать изменения."
    )
    await show_menu(message, pilot, is_admin)


# --------------------------------------------------------------------------
# Меню и обновление
# --------------------------------------------------------------------------


@router.callback_query(kb.MenuCB.filter(F.action == "main"))
async def back_to_main(call: CallbackQuery, pilot: Pilot, is_admin: bool, state: FSMContext) -> None:
    await state.clear()
    await show_menu(call, pilot, is_admin)
    await call.answer()


@router.callback_query(kb.MenuCB.filter(F.action == "noop"))
async def noop(call: CallbackQuery) -> None:
    await call.answer()


@router.callback_query(kb.MenuCB.filter(F.action == "help"))
async def menu_help(call: CallbackQuery, settings: Settings) -> None:
    await _render(
        call,
        "Логин и пароль — те же, что для входа в личный кабинет экипажа "
        f"на <code>{esc(settings.portal_base_url)}</code>.\n\n"
        "Пароль хранится в зашифрованном виде и используется только для "
        "автоматического обновления плана.",
        kb.back_to_menu(),
    )
    await call.answer()


@router.callback_query(kb.MenuCB.filter(F.action == "refresh"))
async def refresh(
    call: CallbackQuery,
    pilot: Pilot,
    is_admin: bool,
    settings: Settings,
    sync_service: SyncService,
) -> None:
    if not pilot.portal_linked:
        await call.answer("Личный кабинет не подключён", show_alert=True)
        return

    if sync_service.is_running(pilot.id):
        await call.answer("Проверка уже идёт, подождите", show_alert=True)
        return

    await call.answer("Проверяю\u2026")
    result = await sync_service.sync_pilot(pilot.id, notify=False)
    tz = pilot_tz(pilot, settings)

    if not result.ok:
        await _render(
            call,
            f"\u26a0\ufe0f Не удалось обновить план.\n<code>{esc(result.error or '')}</code>",
            kb.back_to_menu(),
        )
        return

    diff = result.diff
    if diff is None or not diff.has_changes:
        # Старый бот в этом случае молчал, и было непонятно, сработало ли.
        await _render(
            call,
            "\u2705 План проверен. Изменений нет.",
            kb.main_menu(has_link=True, is_admin=is_admin),
        )
        return

    messages = render_diff(diff, tz)
    header = f"\u2705 Найдено изменений: <b>{diff.total_changes}</b>"
    await _render(call, header, None)
    for text in messages:
        await call.message.answer(text, disable_web_page_preview=True)
    await call.message.answer(
        "Что дальше?", reply_markup=kb.main_menu(has_link=True, is_admin=is_admin)
    )


# --------------------------------------------------------------------------
# План
# --------------------------------------------------------------------------


@router.message(Command("plan"))
async def cmd_plan(
    message: Message, session: AsyncSession, pilot: Pilot, settings: Settings
) -> None:
    text, markup = await _build_calendar(session, pilot, settings, 0, 0, 0)
    await message.answer(text, reply_markup=markup)


async def _build_calendar(
    session: AsyncSession, pilot: Pilot, settings: Settings, year: int, month: int, day: int
):
    tz = pilot_tz(pilot, settings)
    today = datetime.now(tz=tz).date()
    if not year:
        year, month = today.year, today.month
    start, end = cv.month_range(year, month, tz)
    events = list(await repo.get_events_in_range(session, pilot.id, start, end))
    days = cv.group_by_day(events, tz)
    if day:
        from datetime import date as _date

        selected = _date(year, month, day)
        return (
            cv.day_text(selected, days.get(selected, []), tz),
            cv.day_keyboard(year, month, day),
        )
    return cv.month_text(year, month, days, today), cv.month_keyboard(year, month, days, today)


@router.callback_query(kb.CalCB.filter())
async def show_calendar(
    call: CallbackQuery,
    callback_data: kb.CalCB,
    session: AsyncSession,
    pilot: Pilot,
    settings: Settings,
) -> None:
    text, markup = await _build_calendar(
        session, pilot, settings, callback_data.year, callback_data.month, callback_data.day
    )
    await _render(call, text, markup)
    await call.answer()


@router.callback_query(kb.PlanCB.filter())
async def show_plan(
    call: CallbackQuery,
    callback_data: kb.PlanCB,
    session: AsyncSession,
    pilot: Pilot,
    settings: Settings,
) -> None:
    text, markup = await _build_plan(
        session, pilot, settings, page=callback_data.page, scope=callback_data.scope
    )
    await _render(call, text, markup)
    await call.answer()


async def _build_plan(
    session: AsyncSession, pilot: Pilot, settings: Settings, page: int, scope: str
):
    tz = pilot_tz(pilot, settings)
    now = datetime.now(tz=tz)

    if scope == "month":
        start, end = month_bounds(now, tz)
        events = list(await repo.get_events_in_range(session, pilot.id, start, end))
        title = f"\U0001f5d3 <b>План на {now:%m.%Y}</b>"
    else:
        events = list(
            await repo.get_upcoming_events(session, pilot.id, now - timedelta(hours=3))
        )
        title = "\u23ed <b>Предстоящие события</b>"

    if not events:
        return (
            f"{title}\n\nПусто. Попробуйте обновить план.",
            kb.back_to_menu(),
        )

    total_pages = max(1, math.ceil(len(events) / kb.PAGE_SIZE))
    page = max(0, min(page, total_pages - 1))
    chunk = events[page * kb.PAGE_SIZE : (page + 1) * kb.PAGE_SIZE]

    text = f"{title}\n\nВсего событий: {len(events)}\nВыберите событие для подробностей."
    return text, kb.plan_keyboard(chunk, page, total_pages, scope, tz)


@router.callback_query(kb.EventCB.filter())
async def show_event(
    call: CallbackQuery,
    callback_data: kb.EventCB,
    session: AsyncSession,
    pilot: Pilot,
    settings: Settings,
) -> None:
    event = await repo.get_event(session, pilot.id, callback_data.event_id)
    if event is None:
        await call.answer("Событие не найдено", show_alert=True)
        return
    tz = pilot_tz(pilot, settings)
    await _render(
        call,
        event_card(event, tz),
        kb.event_keyboard(callback_data.page, callback_data.scope),
    )
    await call.answer()


# --------------------------------------------------------------------------
# Налёт
# --------------------------------------------------------------------------


@router.message(Command("stats"))
async def cmd_stats(
    message: Message, session: AsyncSession, pilot: Pilot, settings: Settings
) -> None:
    await message.answer(
        await build_stats_text(session, pilot, settings), reply_markup=kb.back_to_menu()
    )


@router.callback_query(kb.MenuCB.filter(F.action == "stats"))
async def show_stats(
    call: CallbackQuery, session: AsyncSession, pilot: Pilot, settings: Settings
) -> None:
    await _render(call, await build_stats_text(session, pilot, settings), kb.back_to_menu())
    await call.answer()


async def build_stats_text(session: AsyncSession, pilot: Pilot, settings: Settings) -> str:
    tz = pilot_tz(pilot, settings)
    now = datetime.now(tz=tz)

    lines = ["\U0001f4ca <b>Налёт</b>", ""]
    lines.append("<b>По расписанию</b> <i>(из календаря)</i>")
    for offset, label in ((-1, "Прошлый"), (0, "Текущий"), (1, "Следующий")):
        start, end = month_bounds(now, tz, offset)
        minutes = await repo.get_flight_minutes(session, pilot.id, start, end)
        value = fmt_minutes(minutes)
        row = f"{label} ({start:%m.%Y}): "
        row += f"<b>{value}</b>" if offset == 0 else value
        lines.append(row)

    start, end = month_bounds(now, tz)
    events = await repo.get_events_in_range(session, pilot.id, start, end)
    by_kind: dict = {}
    for event in events:
        by_kind[event.kind] = by_kind.get(event.kind, 0) + 1

    if by_kind:
        lines.append("")
        lines.append(f"<b>Состав месяца {start:%m.%Y}</b> <i>(по расписанию)</i>")
        for kind, count in sorted(by_kind.items(), key=lambda kv: -kv[1]):
            icon = KIND_ICON.get(kind, "")
            lines.append(f"{icon} {KIND_LABEL.get(kind, kind.value)}: {count}")

    lines.append("")
    lines.append(
        "<i>Расписание показывает текущий и следующий месяц, "
        "прошлый из ленты уже пропал.</i>"
    )
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Настройки
# --------------------------------------------------------------------------


@router.message(Command("settings"))
async def cmd_settings(message: Message, pilot: Pilot) -> None:
    await message.answer(_settings_text(pilot), reply_markup=_settings_markup(pilot))


@router.callback_query(kb.MenuCB.filter(F.action == "settings"))
async def show_settings(call: CallbackQuery, pilot: Pilot) -> None:
    await _render(call, _settings_text(pilot), _settings_markup(pilot))
    await call.answer()


def _settings_text(pilot: Pilot) -> str:
    return (
        "\u2699\ufe0f <b>Настройки</b>\n\n"
        f"Интервал проверки: <b>{pilot.poll_interval_minutes} мин</b>\n"
        f"Таймзона: <b>{esc(pilot.timezone)}</b>\n\n"
        "Выберите, как часто проверять календарь."
    )


def _settings_markup(pilot: Pilot):
    return kb.settings_keyboard(pilot.poll_interval_minutes, pilot.notifications_enabled)


@router.callback_query(kb.IntervalCB.filter())
async def set_interval(
    call: CallbackQuery,
    callback_data: kb.IntervalCB,
    session: AsyncSession,
    pilot: Pilot,
    poll_manager: PollManager,
) -> None:
    await repo.set_poll_interval(session, pilot, callback_data.minutes)
    await session.commit()
    if pilot.portal_linked:
        poll_manager.schedule(pilot.id, pilot.poll_interval_minutes)
    await _render(call, _settings_text(pilot), _settings_markup(pilot))
    await call.answer(f"Интервал: {callback_data.minutes} мин")


@router.callback_query(kb.MenuCB.filter(F.action == "toggle_notify"))
async def toggle_notify(call: CallbackQuery, session: AsyncSession, pilot: Pilot) -> None:
    pilot.notifications_enabled = not pilot.notifications_enabled
    await session.commit()
    await _render(call, _settings_text(pilot), _settings_markup(pilot))
    await call.answer("Уведомления включены" if pilot.notifications_enabled else "Уведомления выключены")


@router.callback_query(kb.MenuCB.filter(F.action == "unlink"))
async def ask_unlink(call: CallbackQuery) -> None:
    await _render(
        call,
        "Отключить личный кабинет?\n\n"
        "Логин, пароль и токены будут удалены, проверки остановятся. "
        "История событий сохранится.",
        kb.confirm_keyboard("unlink"),
    )
    await call.answer()


@router.callback_query(kb.ConfirmCB.filter(F.action == "unlink"))
async def do_unlink(
    call: CallbackQuery,
    callback_data: kb.ConfirmCB,
    session: AsyncSession,
    pilot: Pilot,
    is_admin: bool,
    poll_manager: PollManager,
) -> None:
    if callback_data.yes:
        await repo.clear_portal_credentials(session, pilot)
        await session.commit()
        poll_manager.unschedule(pilot.id)
        await call.answer("Личный кабинет отключён")
    else:
        await call.answer("Отменено")
    await show_menu(call, pilot, is_admin)


# --------------------------------------------------------------------------
# Удаление данных
# --------------------------------------------------------------------------


@router.message(Command("delete"))
async def cmd_delete(message: Message) -> None:
    await message.answer(
        "\u26a0\ufe0f Удалить все ваши данные?\n\n"
        "Будут стёрты ссылка, весь сохранённый план и история налёта. "
        "Отменить это будет нельзя.",
        reply_markup=kb.confirm_keyboard("delete"),
    )


@router.callback_query(kb.ConfirmCB.filter(F.action == "delete"))
async def do_delete(
    call: CallbackQuery,
    callback_data: kb.ConfirmCB,
    session: AsyncSession,
    pilot: Pilot,
    is_admin: bool,
    poll_manager: PollManager,
) -> None:
    if not callback_data.yes:
        await call.answer("Отменено")
        await show_menu(call, pilot, is_admin)
        return

    poll_manager.unschedule(pilot.id)
    await repo.delete_pilot(session, pilot)
    await session.commit()
    await _render(call, "Данные удалены. Отправьте /start, чтобы начать заново.", None)
    await call.answer()
