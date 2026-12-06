"""Погода перед вылетом: METAR вылета и TAF прилёта за 90 и за 30 минут до рейса.

Источник — aviationweather.gov (бесплатно, без ключа). Раз в 5 минут смотрим ближайшие рейсы
всех пилотов; уже отправленные пары (событие, минут до вылета) хранятся в таблице weather_notice.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

import aiohttp
from aiogram import Bot
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models import Event, EventKind, EventStatus, Pilot, WeatherNotice
from app.weather.taf import Period, mark_active, parse_taf

logger = logging.getLogger(__name__)

API = "https://aviationweather.gov/api/data"
HEADERS = {"User-Agent": "CalendarSync/2.1", "Accept": "text/plain"}
# (за сколько минут до вылета, окно догоняющей отправки в минутах)
THRESHOLDS = ((90, 60), (30, 0))


@lru_cache
def _iata_to_icao() -> dict[str, str]:
    return json.loads((Path(__file__).with_name("iata_icao.json")).read_text(encoding="utf-8"))


def to_icao(code: str | None) -> str | None:
    if not code:
        return None
    code = code.strip().upper()
    if len(code) == 4:
        return code
    return _iata_to_icao().get(code)


async def _get(session: aiohttp.ClientSession, kind: str, icao: str) -> str | None:
    try:
        async with session.get(
            f"{API}/{kind}", params={"ids": icao, "format": "raw"}, headers=HEADERS,
            timeout=aiohttp.ClientTimeout(total=20),
        ) as r:
            if r.status != 200:
                logger.warning("%s %s: HTTP %s", kind, icao, r.status)
                return None
            text = (await r.text()).strip()
            return text or ""
    except (TimeoutError, aiohttp.ClientError) as exc:
        logger.warning("%s %s: %s", kind, icao, exc)
        return None


def render_taf(raw: str, arrival: datetime) -> str:
    """TAF по строке на период; действующие на момент прилёта выделены жирным и подчёркнуты."""
    periods: list[Period] | None = parse_taf(raw)
    arrival_utc = arrival.astimezone(UTC)
    if not periods:
        return escape(raw)
    covered = mark_active(periods, arrival_utc)
    lines = []
    for p in periods:
        text = escape(p.text)
        lines.append(f"<b><u>{text}</u></b> ◀" if p.active else text)
    if not covered:
        lines.append("\n<i>⚠️ Этот прогноз не покрывает время прилёта.</i>")
    return "\n".join(lines)


def build_message(event: Event, minutes: int, metar: str | None, taf: str | None,
                  tz: ZoneInfo) -> str:
    dep, arr = to_icao(event.dep_code), to_icao(event.arr_code)
    dep_local = event.dtstart.astimezone(tz)
    arr_utc = event.dtend.astimezone(UTC)
    route = f"{event.dep_code or '?'} → {event.arr_code or '?'}"
    head = (
        f"\U0001f324 <b>Погода перед вылетом</b> (через ~{minutes} мин)\n"
        f"✈️ {escape(event.flight_no or '')} {escape(route)}, "
        f"вылет {dep_local:%H:%M %d.%m}\n"
    )
    parts = [head]
    if dep:
        parts.append(f"<b>METAR {escape(event.dep_code or dep)} ({dep})</b>")
        parts.append(escape(metar) if metar else "нет свежей сводки или сервис недоступен")
    else:
        parts.append(f"METAR: не знаю код аэродрома вылета ({escape(event.dep_code or '?')})")
    parts.append("")
    if arr:
        parts.append(
            f"<b>TAF {escape(event.arr_code or arr)} ({arr})</b>, прилёт ~{arr_utc:%H:%M} UTC "
            f"({event.dtend.astimezone(tz):%H:%M} местн. пилота)"
        )
        parts.append(render_taf(taf, event.dtend) if taf else "нет прогноза или сервис недоступен")
        if taf:
            parts.append("\n<i>◀ — части прогноза, действующие ко времени прилёта.</i>")
    else:
        parts.append(f"TAF: не знаю код аэродрома прилёта ({escape(event.arr_code or '?')})")
    return "\n".join(parts)


async def weather_tick(
    bot: Bot, session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    if not settings.weather_enabled:
        return
    now = datetime.now(UTC)
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(Event, Pilot)
                .join(Pilot, Pilot.id == Event.pilot_id)
                .where(
                    Event.kind == EventKind.FLIGHT,
                    Event.status == EventStatus.SCHEDULED,
                    Event.dtstart > now,
                    Event.dtstart <= now + timedelta(minutes=95),
                    Pilot.notifications_enabled.is_(True),
                    Pilot.is_blocked.is_(False),
                )
            )
        ).all()
        if not rows:
            return
        async with aiohttp.ClientSession() as http:
            for event, pilot in rows:
                left = (event.dtstart - now).total_seconds() / 60
                for minutes, floor in THRESHOLDS:
                    # шлём, когда осталось не больше порога и ещё не меньше "нижнего" порога
                    if not (floor < left <= minutes):
                        continue
                    done = await session.execute(
                        select(WeatherNotice.id).where(
                            WeatherNotice.event_id == event.id, WeatherNotice.minutes == minutes
                        )
                    )
                    if done.first():
                        continue
                    dep, arr = to_icao(event.dep_code), to_icao(event.arr_code)
                    metar = await _get(http, "metar", dep) if dep else None
                    taf = await _get(http, "taf", arr) if arr else None
                    if (dep and metar is None) and (arr and taf is None):
                        continue  # сервис недоступен — попробуем на следующем проходе
                    tz = ZoneInfo(pilot.timezone or settings.default_timezone)
                    try:
                        session.add(WeatherNotice(event_id=event.id, minutes=minutes))
                        await session.flush()
                    except IntegrityError:
                        await session.rollback()
                        continue
                    try:
                        await bot.send_message(
                            pilot.id, build_message(event, minutes, metar, taf, tz)
                        )
                    except Exception:  # noqa: BLE001
                        logger.exception("Погода пилоту %s не отправлена", pilot.id)
                    await session.commit()
