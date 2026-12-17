"""Разбор ответа calendar/pilots личного кабинета в ParsedEvent.

Структура payload взята с живого ответа портала (см. app/aeroflot_portal/
parse.py), значения здесь — синтетические.
"""
from __future__ import annotations

from app.aeroflot_portal.parse import parse_calendar
from app.db.models import EventKind

PAIRING = {
    "type": "PAIRING",
    "id": 1,
    "flights": [
        {
            "id": 100,
            "name": "Рейс 1562",
            "startDateTime": "2026-12-08T21:55:00Z",
            "endDateTime": "2026-12-09T03:45:00Z",
            "location": "SVO",
            "departureAirport": "SVO",
            "arrivalAirport": "IKT",
            "flightNum": "1562",
            "carrier": "SU",
            "status": "Scheduled",
            "deadhead": False,
            "isRejected": False,
        },
        {
            "id": 101,
            "name": "Рейс 7779 ПАСС",
            "startDateTime": "2026-12-13T17:05:00Z",
            "endDateTime": "2026-12-13T23:40:00Z",
            "location": "IKT",
            "departureAirport": "IKT",
            "arrivalAirport": "SVO",
            "flightNum": "7779",
            "carrier": "SU",
            "status": "Scheduled",
            "deadhead": True,
            "isRejected": False,
        },
        {
            "id": 102,
            "name": "Рейс 9999 (отменён)",
            "startDateTime": "2026-12-14T10:00:00Z",
            "endDateTime": "2026-12-14T12:00:00Z",
            "departureAirport": "SVO",
            "arrivalAirport": "LED",
            "flightNum": "9999",
            "carrier": "SU",
            "deadhead": False,
            "isRejected": True,
        },
    ],
}

GROUND_VACATION = {
    "type": "GROUND",
    "id": 200,
    "name": "Ежегодный основной оплачиваемый отпуск",
    "subType": "VACATION",
    "startDateTime": "2026-12-15T21:00:00Z",
    "endDateTime": "2026-12-29T20:59:59Z",
    "isRejected": False,
}


def test_pairing_flight_becomes_flight_event():
    events = parse_calendar({"activities": [PAIRING]})
    flight = next(e for e in events if e.uid == "portal-flight-100")
    assert flight.kind is EventKind.FLIGHT
    assert flight.flight_no == "SU1562"
    assert flight.dep_code == "SVO"
    assert flight.arr_code == "IKT"


def test_deadhead_flag_becomes_deadhead_kind_not_emoji_guessed():
    events = parse_calendar({"activities": [PAIRING]})
    leg = next(e for e in events if e.uid == "portal-flight-101")
    assert leg.kind is EventKind.DEADHEAD


def test_rejected_flight_is_dropped_so_diff_can_cancel_it():
    """Отменённое событие просто не попадает в выгрузку — как раньше с ICS,

    где пропажа из ленты и означала отмену. Отдельного поля "отменено"
    у ParsedEvent нет и не должно быть.
    """
    events = parse_calendar({"activities": [PAIRING]})
    assert not any(e.uid == "portal-flight-102" for e in events)


def test_ground_vacation_becomes_rest_event():
    events = parse_calendar({"activities": [GROUND_VACATION]})
    assert len(events) == 1
    assert events[0].kind is EventKind.REST
    assert events[0].uid == "portal-ground-200"


def test_unknown_ground_subtype_falls_back_to_other_not_lost():
    activity = dict(GROUND_VACATION, id=201, subType="SOME_NEW_THING")
    events = parse_calendar({"activities": [activity]})
    assert len(events) == 1
    assert events[0].kind is EventKind.OTHER


def test_unknown_top_level_type_is_skipped_not_crashed():
    events = parse_calendar({"activities": [{"type": "SOMETHING_FUTURE", "id": 9}]})
    assert events == []


def test_missing_dates_are_skipped_not_crashed():
    activity = {
        "type": "GROUND", "id": 300, "name": "x", "subType": "VACATION",
        "startDateTime": None, "endDateTime": None, "isRejected": False,
    }
    assert parse_calendar({"activities": [activity]}) == []


def test_empty_payload_returns_empty_list():
    assert parse_calendar({}) == []
    assert parse_calendar({"activities": []}) == []


def test_flights_and_ground_combine_in_one_pass():
    events = parse_calendar({"activities": [PAIRING, GROUND_VACATION]})
    kinds = {e.kind for e in events}
    assert EventKind.FLIGHT in kinds
    assert EventKind.DEADHEAD in kinds
    assert EventKind.REST in kinds
