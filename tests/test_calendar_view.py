from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.bot import calendar_view as cv
from app.db.models import Event, EventKind

TZ = ZoneInfo("Europe/Moscow")


def _dt(d, h):
    return datetime(2026, 12, d, h, tzinfo=TZ)


def _event(id_, kind, start, end):
    return Event(id=id_, pilot_id=1, uid=str(id_), kind=kind, summary="SU 1 SVO → LED",
                 description="", dtstart=start, dtend=end)


def test_month_grid_marks_days_and_fits_callback_limit():
    flight = _event(1, EventKind.FLIGHT, _dt(9, 6), _dt(9, 9))
    rest = _event(2, EventKind.REST, _dt(9, 0), _dt(10, 0))
    days = cv.group_by_day([flight, rest], TZ)
    assert days[date(2026, 12, 9)] == [flight, rest]
    assert date(2026, 12, 10) not in days  # конец ровно в полночь не заходит в следующий день
    markup = cv.month_keyboard(2026, 12, days, date(2026, 12, 7))
    labels = [b.text for row in markup.inline_keyboard for b in row]
    assert "9✈️" in labels and "[7]" in labels
    for row in markup.inline_keyboard:
        for b in row:
            assert len(b.callback_data.encode()) <= 64


def test_shift_month_wraps_year():
    assert cv.shift_month(2026, 12, 1) == (2027, 1)
    assert cv.shift_month(2026, 1, -1) == (2025, 12)


def test_overnight_event_covers_both_days():
    night = _event(3, EventKind.FLIGHT, _dt(9, 22), _dt(10, 3))
    days = cv.group_by_day([night], TZ)
    assert date(2026, 12, 9) in days and date(2026, 12, 10) in days
    text = cv.day_text(date(2026, 12, 9), days[date(2026, 12, 9)], TZ)
    assert "09.12.2026" in text
