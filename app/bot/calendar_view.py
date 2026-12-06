"""Календарь месяца в виде сетки кнопок.

Каждый день — кнопка с числом и значком главного события дня. Нажатие открывает
события дня. Листание по месяцам стрелками. Всё внутри одного сообщения.
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.bot.keyboards import CalCB, MenuCB, PlanCB
from app.db.models import Event, EventKind
from app.sync.render import KIND_ICON, KIND_LABEL, event_card, event_line

MONTHS = ("Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август",
          "Сентябрь", "Октябрь", "Ноябрь", "Декабрь")
WEEKDAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")

# Что показывать на кнопке дня, если событий несколько: чем раньше, тем важнее.
PRIORITY = (
    EventKind.FLIGHT, EventKind.DEADHEAD, EventKind.SIMULATOR, EventKind.TRAINING,
    EventKind.MEDICAL, EventKind.STANDBY, EventKind.REPORTING, EventKind.DUTY,
    EventKind.REST, EventKind.OTHER,
)
MAX_TEXT = 3800


def shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def group_by_day(events: list[Event], tz: ZoneInfo) -> dict[date, list[Event]]:
    days: dict[date, list[Event]] = defaultdict(list)
    for event in events:
        first = event.dtstart.astimezone(tz).date()
        last = max(first, (event.dtend.astimezone(tz) - timedelta(seconds=1)).date())
        day = first
        while day <= last:
            days[day].append(event)
            day += timedelta(days=1)
    return days


def day_icon(events: list[Event]) -> str:
    kinds = {e.kind for e in events}
    for kind in PRIORITY:
        if kind in kinds:
            return KIND_ICON.get(kind, "\U0001f4c5")
    return ""


def month_text(year: int, month: int, days: dict[date, list[Event]], today: date) -> str:
    in_month = {d: ev for d, ev in days.items() if d.year == year and d.month == month}
    flights = len({e.id for ev in in_month.values() for e in ev if e.kind is EventKind.FLIGHT})
    flight_days = sum(1 for ev in in_month.values() if any(e.kind is EventKind.FLIGHT for e in ev))
    lines = [f"\U0001f5d3 <b>{MONTHS[month - 1]} {year}</b>", ""]
    if in_month:
        lines.append(
            f"Дней с событиями: <b>{len(in_month)}</b>, из них лётных: <b>{flight_days}</b>"
        )
        lines.append(f"Рейсов: <b>{flights}</b>")
    else:
        lines.append("В этом месяце событий нет.")
    legend = [f"{KIND_ICON[k]} {KIND_LABEL.get(k, k.value)}" for k in PRIORITY[:6]
              if any(e.kind is k for ev in in_month.values() for e in ev)]
    if legend:
        lines += ["", " · ".join(legend)]
    lines += ["", "Нажмите на день, чтобы увидеть события."]
    return "\n".join(lines)


def month_keyboard(
    year: int, month: int, days: dict[date, list[Event]], today: date
) -> InlineKeyboardMarkup:
    prev_y, prev_m = shift_month(year, month, -1)
    next_y, next_m = shift_month(year, month, 1)
    rows: list[list[InlineKeyboardButton]] = [[
        InlineKeyboardButton(text="◀️", callback_data=CalCB(year=prev_y, month=prev_m).pack()),
        InlineKeyboardButton(text=f"{MONTHS[month - 1]} {year}", callback_data=CalCB(year=0, month=0).pack()),
        InlineKeyboardButton(text="▶️", callback_data=CalCB(year=next_y, month=next_m).pack()),
    ], [InlineKeyboardButton(text=w, callback_data=MenuCB(action="noop").pack()) for w in WEEKDAYS]]

    for week in calendar.Calendar(firstweekday=0).monthdayscalendar(year, month):
        row = []
        for number in week:
            if number == 0:
                row.append(InlineKeyboardButton(text=" ", callback_data=MenuCB(action="noop").pack()))
                continue
            day = date(year, month, number)
            icon = day_icon(days.get(day, []))
            label = f"{number}{icon}"
            if day == today:
                label = f"·{number}{icon}·" if icon else f"[{number}]"
            row.append(InlineKeyboardButton(
                text=label, callback_data=CalCB(year=year, month=month, day=number).pack()))
        rows.append(row)

    rows.append([
        InlineKeyboardButton(
            text="\U0001f4cb Списком", callback_data=PlanCB(page=0, scope="upcoming").pack()
        ),
        InlineKeyboardButton(text="\U0001f3e0 Меню", callback_data=MenuCB(action="main").pack()),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def day_text(day: date, events: list[Event], tz: ZoneInfo) -> str:
    title = f"\U0001f4c6 <b>{day:%d.%m.%Y}, {WEEKDAYS[day.weekday()]}</b>"
    if not events:
        return f"{title}\n\nСобытий нет."
    cards = [event_card(e, tz) for e in events]
    text = title + "\n\n" + "\n\n———\n\n".join(cards)
    if len(text) > MAX_TEXT:
        text = title + "\n\n" + "\n".join(event_line(e, tz) for e in events)
    return text[:MAX_TEXT]


def _btn(text: str, y: int, m: int, d: int = 0) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=CalCB(year=y, month=m, day=d).pack())


def day_keyboard(year: int, month: int, day: int) -> InlineKeyboardMarkup:
    d = date(year, month, day)
    prev_d, next_d = d - timedelta(days=1), d + timedelta(days=1)
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            _btn("\u25c0\ufe0f", prev_d.year, prev_d.month, prev_d.day),
            _btn("\U0001f5d3 Календарь", year, month),
            _btn("\u25b6\ufe0f", next_d.year, next_d.month, next_d.day),
        ],
        [InlineKeyboardButton(text="\U0001f3e0 Меню", callback_data=MenuCB(action="main").pack())],
    ])


def month_range(year: int, month: int, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """Границы месяца с запасом в сутки: события с ночным переходом попадают в оба дня."""
    start = datetime(year, month, 1, tzinfo=tz) - timedelta(days=1)
    ny, nm = shift_month(year, month, 1)
    return start, datetime(ny, nm, 1, tzinfo=tz) + timedelta(days=1)
