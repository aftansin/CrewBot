"""Напоминания о платежах из ленты бюджета (подписной календарь) и отметки «оплачено/продлено».

Настройки BUDGET_* описаны в docs/budget.md и app/config.py."""
from __future__ import annotations

import csv
import io
import logging
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import aiohttp
from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import select

from app.db.models import BudgetMark, BudgetReminder

logger = logging.getLogger(__name__)
MSK = ZoneInfo('Europe/Moscow')
REMIND_HOUR = 10
UA = {"User-Agent": "CalendarSync/2.1", "Accept": "text/calendar, text/plain"}


async def fetch_feed_text(url: str) -> str | None:
    try:
        async with aiohttp.ClientSession() as s, s.get(
            url, headers=UA, timeout=aiohttp.ClientTimeout(total=30)
        ) as r:
            if r.status != 200:
                logger.error("Лента бюджета: HTTP %s", r.status)
                return None
            raw = await r.text()
    except Exception as e:
        logger.error("Лента бюджета недоступна: %s", e)
        return None
    # Лента лежит в колонке A таблицы: одна строка ICS = одна строка TSV
    rows = csv.reader(io.StringIO(raw), delimiter='\t')
    return "\r\n".join(r[0] for r in rows if r)


def _unesc(s: str) -> str:
    return re.sub(r"\\(.)", lambda m: "\n" if m.group(1) in "nN" else m.group(1), s)


def parse_feed(text: str) -> list[dict]:
    text = re.sub(r"\r?\n[ \t]", "", text)
    out = []
    for blk in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, re.S):
        f = {}
        for ln in blk.splitlines():
            if ln.startswith(("BEGIN:", "END:")):
                break  # дальше только VALARM
            k, _, v = ln.partition(":")
            f.setdefault(k.split(";")[0], v.strip())
        m = re.match(r"(\d{4})(\d{2})(\d{2})$", f.get("DTSTART", ""))
        if not m or "UID" not in f:
            continue
        out.append({"uid": f["UID"], "date": date(*map(int, m.groups())),
                    "summary": _unesc(f.get("SUMMARY", "")), "description": _unesc(f.get("DESCRIPTION", ""))})
    return out


def is_unpaid(ev: dict) -> bool:
    s = ev["summary"]
    if s.startswith(("✅", "💰", "📌")) or "Доход" in s:
        return False
    if ev["uid"].startswith("grp-") and "⏳" not in ev["description"]:
        return False  # только автосписания или всё оплачено
    return s.startswith(("❗", "💳", "🏠", "📱", "⚠️"))


def due_kind(ev: dict, today: date) -> str | None:
    d = ev["date"]
    if d == today + timedelta(days=1):
        return "завтра"
    if d == today:
        return "сегодня"
    if d < today and ev["summary"].startswith("⚠️"):
        return "просрочено"
    return None


def keyboard(reminder_id: int, ev: dict) -> InlineKeyboardMarkup:
    row = [InlineKeyboardButton(text="✅ Оплатил", callback_data=f"bm:paid:{reminder_id}")]
    if "Подписк" in ev["description"] or "продл" in ev["description"].lower():
        row.append(InlineKeyboardButton(text="🔄 Продлил", callback_data=f"bm:renewed:{reminder_id}"))
    row.append(InlineKeyboardButton(text="⏰ Позже", callback_data=f"bm:later:{reminder_id}"))
    return InlineKeyboardMarkup(inline_keyboard=[row])


async def budget_tick(bot: Bot, sessionmaker, settings):
    """Один проход: обновить ленту, разослать напоминания, передать отметки."""
    url, chat = settings.budget_ics_url, settings.budget_chat
    if not url or not chat:
        return
    now = datetime.now(MSK)
    async with sessionmaker() as session:
        await push_marks(session, settings)
        if now.hour >= REMIND_HOUR:
            text = await fetch_feed_text(url)
            if text:
                for ev in parse_feed(text):
                    if not is_unpaid(ev):
                        continue
                    kind = due_kind(ev, now.date())
                    if not kind:
                        continue
                    day = now.date().isoformat()
                    if (await session.execute(select(BudgetReminder).where(
                            BudgetReminder.uid == ev["uid"], BudgetReminder.sent_on == day))).first():
                        continue
                    # если уже отметили оплату в боте, лента ещё могла не обновиться
                    if (await session.execute(select(BudgetReminder).where(
                            BudgetReminder.uid == ev["uid"], BudgetReminder.done.is_(True)))).first():
                        continue
                    r = BudgetReminder(uid=ev["uid"], sent_on=day, chat_id=int(chat), summary=ev["summary"])
                    session.add(r)
                    await session.flush()
                    head = {"завтра": "⏰ Завтра платёж", "сегодня": "❗ Сегодня платёж",
                            "просрочено": "⚠️ Не оплачено"}[kind]
                    body = f"{head}\n<b>{ev['summary']}</b>\n{ev['date']:%d.%m.%Y}\n\n{ev['description']}"
                    await bot.send_message(int(chat), body, parse_mode="HTML",
                                           reply_markup=keyboard(r.id, ev))
        await session.commit()


async def handle_mark(session, settings, reminder_id: int, action: str) -> str:
    r = await session.get(BudgetReminder, reminder_id)
    if not r:
        return "Напоминание не найдено"
    if action == "later":
        return "Хорошо, напомню в следующий раз"
    r.done = True
    session.add(BudgetMark(uid=r.uid, action=action))
    await session.flush()
    await push_marks(session, settings)
    return "✅ Оплата отмечена" if action == "paid" else "🔄 Продление отмечено"


async def push_marks(session, settings):
    """Отправляет неотправленные отметки в таблицу (Apps Script). Без URL остаются в БД."""
    url = settings.budget_marks_url
    if not url:
        return
    marks = (await session.execute(select(BudgetMark).where(BudgetMark.synced.is_(False)))).scalars().all()
    for m in marks:
        payload = {
            "token": settings.budget_marks_token,
            "uid": m.uid,
            "action": m.action,
            "at": m.marked_at.astimezone(MSK).isoformat(),
        }
        try:
            async with aiohttp.ClientSession() as s, s.post(
                url, json=payload, timeout=aiohttp.ClientTimeout(total=30)
            ) as r:
                if r.status < 400:
                    m.synced = True
                else:
                    logger.error("Отметки: HTTP %s", r.status)
        except Exception as e:
            logger.error("Отметки не ушли: %s", e)
    await session.commit()
