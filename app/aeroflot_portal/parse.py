"""Разбор ответа ``calendar/pilots`` в те же ``ParsedEvent``, что раньше

давал ``icalendar_feed.parse``. Разница ровно в одном: там тип события
приходилось угадывать по эмодзи и ключевым словам в тексте, здесь API
отдаёт его явным полем. Эмодзи-эвристика и список исключений (тренажёр
под значком явки и т.п.) здесь не нужны вовсе.

Сырой payload, который сюда приходит — результат
``PortalClient.fetch_calendar()``:

    {"activities": [
        {"type": "PAIRING", "flights": [
            {"id": 123, "name": "Рейс 1562", "startDateTime": "...Z",
             "endDateTime": "...Z", "departureAirport": "SVO",
             "arrivalAirport": "IKT", "flightNum": "1562", "carrier": "SU",
             "deadhead": false, "status": "Scheduled", "isRejected": false,
             "location": "SVO"},
            ...
        ]},
        {"type": "GROUND", "id": 456, "name": "Ежегодный основной...",
         "subType": "VACATION", "startDateTime": "...Z", "endDateTime": "...Z",
         "isRejected": false},
    ]}

ВАЖНОЕ ОГРАНИЧЕНИЕ, в отличие от старой ленты: этот эндпоинт не отдаёт
состав экипажа и тип/борт воздушного судна. ``crew`` и ``aircraft`` у
разобранных рейсов всегда пустые — это не баг разбора, а то, чего нет
в ответе портала. Если позже найдётся эндпоинт с составом экипажа —
доращивать нужно здесь, остальной бот про источник данных не знает.

Список GROUND-``subType`` составлен по одному выгруженному месяцу
(нашлась только VACATION) — остальные подтипы (резерв, медкомиссия,
учёба и т.п.) неизбежно всплывут на реальных данных и тогда добавятся
в ``GROUND_SUBTYPE_KIND``. До этого момента незнакомый subType уходит
в ``EventKind.OTHER`` с предупреждением в лог, а не теряется молча.
"""

from __future__ import annotations

import logging
from datetime import datetime

from app.db.models import EventKind
from app.icalendar_feed.types import ParsedEvent

logger = logging.getLogger(__name__)


class PortalParseError(Exception):
    pass


GROUND_SUBTYPE_KIND: dict[str, EventKind] = {
    "VACATION": EventKind.REST,
    "DAY_OFF": EventKind.REST,
    "SICK_LEAVE": EventKind.REST,
    "STANDBY": EventKind.STANDBY,
    "RESERVE": EventKind.STANDBY,
    "MEDICAL": EventKind.MEDICAL,
    "TRAINING": EventKind.TRAINING,
    "SIMULATOR": EventKind.SIMULATOR,
}


def parse_calendar(payload: dict) -> list[ParsedEvent]:
    """Разбирает один ответ ``calendar/pilots``.

    Отклонённые/отменённые элементы (``isRejected: true``) в список не
    попадают вовсе — это сознательно: старый diff (``app.sync.differ``)
    считает событие отменённым, когда оно пропало из новой выгрузки, и
    эта логика переиспользуется как есть, без отдельного поля "статус"
    у ``ParsedEvent``.
    """
    activities = (payload or {}).get("activities") or []
    events: list[ParsedEvent] = []

    for activity in activities:
        kind = activity.get("type")
        if kind == "PAIRING":
            for flight in activity.get("flights") or []:
                parsed = _parse_flight(flight)
                if parsed is not None:
                    events.append(parsed)
        elif kind == "GROUND":
            parsed = _parse_ground(activity)
            if parsed is not None:
                events.append(parsed)
        else:
            logger.warning(
                "Неизвестный тип элемента плана в ответе портала: %r (id=%s)",
                kind, activity.get("id"),
            )

    return events


def _parse_flight(flight: dict) -> ParsedEvent | None:
    if flight.get("isRejected"):
        return None

    dtstart = _parse_dt(flight.get("startDateTime"))
    dtend = _parse_dt(flight.get("endDateTime"))
    if dtstart is None or dtend is None:
        logger.warning("Рейс без корректных дат пропущен: id=%s", flight.get("id"))
        return None
    if dtend < dtstart:
        dtend = dtstart

    carrier = flight.get("carrier") or ""
    number = flight.get("flightNum") or ""
    flight_no = f"{carrier}{number}" if (carrier or number) else None

    kind = EventKind.DEADHEAD if flight.get("deadhead") else EventKind.FLIGHT

    return ParsedEvent(
        uid=f"portal-flight-{flight['id']}",
        kind=kind,
        summary=str(flight.get("name") or flight_no or "Рейс"),
        description="",  # состав экипажа портал не отдаёт, см. докстринг модуля
        dtstart=dtstart,
        dtend=dtend,
        location=flight.get("location") or flight.get("departureAirport"),
        flight_no=flight_no,
        dep_code=flight.get("departureAirport"),
        dep_city=None,
        arr_code=flight.get("arrivalAirport"),
        arr_city=None,
        aircraft=None,  # портал не отдаёт тип/борт ВС на этом эндпоинте
        crew=[],
    )


def _parse_ground(activity: dict) -> ParsedEvent | None:
    if activity.get("isRejected"):
        return None

    dtstart = _parse_dt(activity.get("startDateTime"))
    dtend = _parse_dt(activity.get("endDateTime"))
    if dtstart is None or dtend is None:
        logger.warning("Наземное событие без корректных дат пропущено: id=%s", activity.get("id"))
        return None
    if dtend < dtstart:
        dtend = dtstart

    sub_type = activity.get("subType") or ""
    kind = GROUND_SUBTYPE_KIND.get(sub_type)
    if kind is None:
        logger.warning(
            "Незнакомый subType наземного события: %r (id=%s) — записано как OTHER",
            sub_type, activity.get("id"),
        )
        kind = EventKind.OTHER

    return ParsedEvent(
        uid=f"portal-ground-{activity['id']}",
        kind=kind,
        summary=str(activity.get("name") or sub_type or "Событие"),
        description="",
        dtstart=dtstart,
        dtend=dtend,
        location=None,
        crew=[],
    )


def _parse_dt(value: object) -> datetime | None:
    if not value:
        return None
    text = str(value)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        logger.warning("Не удалось разобрать дату портала: %r", value)
        return None


__all__ = ["GROUND_SUBTYPE_KIND", "PortalParseError", "parse_calendar"]
