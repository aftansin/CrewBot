import re
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot

from db.models import Event


# Вспомогательные функции
def format_datetime(dt: datetime) -> str:
    """Форматирует datetime для сообщений"""
    return dt.astimezone(ZoneInfo('Europe/Moscow')).strftime("%d.%m.%Y  %H:%M (%Z)")


def strip_summary(summary: str) -> str:
    """Форматирует summary для сообщений, оставляя только номер рейса и города"""
    # Удаляем все содержимое в скобках (включая вложенные скобки)
    result = re.sub(r'\([^)]*\)', '', summary)
    # Удаляем эмодзи и другие специальные символы (кроме → и пробелов)
    result = re.sub(r'[^\w\s→-]', '', result)
    # Заменяем множественные пробелы на один
    result = re.sub(r'\s+', ' ', result).strip()
    # Удаляем возможные оставшиеся скобки
    result = result.replace(')', '').replace('(', '').strip()
    # Форматируем стрелку с пробелами вокруг
    result = re.sub(r'\s*→\s*', ' → ', result)
    return result


CREW_RE = re.compile(
    r"([А-ЯЁ][А-ЯЁа-яё-]+)\s+([А-ЯЁ][А-ЯЁа-яё-]+)(?:\s+([А-ЯЁ][А-ЯЁа-яё-]+))?\s*\(([^()]{1,30})\)"
)


def extract_crew(description: str) -> dict[str, str]:
    """Возвращает {ФИО: должность}. Должность — любой текст в скобках после ФИО
    (КВС, 2П, СБ, инструктор и т.д.), чтобы смена статуса не выглядела как исключение из экипажа."""
    crew = {}
    for last, first, mid, pos in CREW_RE.findall(description or ""):
        crew[f"{last} {first}{' ' + mid if mid else ''}"] = pos.strip()
    return crew


def diff_crew(old_desc: str, new_desc: str) -> tuple[list[str], list[str], list[tuple[str, str, str]]]:
    """Сравнивает экипаж по ФИО. Возвращает (убраны, добавлены, сменили должность)."""
    old, new = extract_crew(old_desc), extract_crew(new_desc)
    removed = [f"{n} ({old[n]})" for n in old.keys() - new.keys()]
    added = [f"{n} ({new[n]})" for n in new.keys() - old.keys()]
    changed = [(n, old[n], new[n]) for n in old.keys() & new.keys() if old[n] != new[n]]
    return sorted(removed), sorted(added), sorted(changed)


async def notify_new_event(bot: Bot, chat_id: int, event: Event):
    """Уведомление о новом событии"""
    message = (
        "<b>⚠️ New event:</b>\n"
        f"<pre>{event.summary}</pre>\n"
        f"• ↗️ {format_datetime(event.dtstart)}\n"
        f"• ↘️ {format_datetime(event.dtend)}\n\n"
        f"<pre>{event.description}</pre>"
    )
    await bot.send_message(chat_id, message, parse_mode="HTML")


async def notify_updated_event(bot: Bot, chat_id: int, old_values: dict, new_event: dict):
    """Уведомление об изменении события с детальным сравнением описания"""
    changes = []
    # Проверяем изменения для каждого поля
    for field in ['summary', 'description', 'dtstart', 'dtend']:
        old_val = old_values[field]
        new_val = new_event[field]

        if field == 'summary':
            if old_val.strip() != new_val.strip():
                changes.append(f"📝 <b><s>{strip_summary(old_val)}</s></b>\n"
                               f"  ↳ <b>{strip_summary(new_val)}</b>\n")
            else:
                changes.append(f"<b>{strip_summary(old_val)}</b>\n")

        elif field == 'dtstart':
            if old_val != new_val:
                changes.append(f"↗️  <s>{format_datetime(old_val)}</s>\n"
                               f"  ↳ {format_datetime(new_val)}")
        elif field == 'dtend':
            if old_val != new_val:
                changes.append(f"↘️  <s>{format_datetime(old_val)}</s>\n"
                               f"  ↳ {format_datetime(new_val)}")
        elif field == 'description':
            # Специальная обработка для description (сравнение экипажа)
            old_desc = old_values.get('description', '')
            new_desc = new_event.get('description', '')

            if old_desc != new_desc:
                removed, added, changed = diff_crew(old_desc, new_desc)
                parts = []
                parts += [f"• <s>{m}</s>" for m in removed]
                parts += [f"• {m}" for m in added]
                parts += [f"• {n}: <s>{o}</s> → {nw}" for n, o, nw in changed]
                if parts:
                    changes.append("👥 Crew change:\n" + "\n".join(parts))

    if changes:
        message = (
                "🔄 <b>Changes:</b>\n"
                + "\n".join(changes)
        )
        await bot.send_message(chat_id, message, parse_mode="HTML")


async def notify_deleted_event(bot: Bot, chat_id: int, event: Event):
    """Уведомление об удалении события"""
    message = (
        "❌ <b>Event deleted:</b>\n"
        f"<pre>{event.summary}</pre>\n"
        f"📅 {format_datetime(event.dtstart)}"
    )
    await bot.send_message(chat_id, message, parse_mode="HTML")
