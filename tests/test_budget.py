from datetime import date
from pathlib import Path

from app.budget.service import due_kind, is_unpaid, parse_feed

FEED = Path(__file__).parent / "fixtures" / "budget_feed_sample.ics"


def test_feed_parses_and_finds_due_payments():
    events = parse_feed(FEED.read_text(encoding="utf-8"))
    assert len(events) == 3
    due = [e for e in events if is_unpaid(e) and due_kind(e, date(2026, 12, 21))]
    assert any(e["uid"].startswith("mortgage-") for e in due)


def test_paid_and_income_events_are_not_reminded():
    day = date(2026, 12, 1)
    paid = {"uid": "x-20261201@budget", "date": day, "summary": "✅ Что-то · 100 ₽", "description": ""}
    income = {"uid": "grp-Доход-20261201@budget", "date": day, "summary": "💰 Доход: 1 ₽",
              "description": "⏳ x"}
    assert not is_unpaid(paid) and not is_unpaid(income)
