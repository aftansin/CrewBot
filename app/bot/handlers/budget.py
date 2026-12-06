"""Кнопки под напоминаниями о платежах. Только для админов."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, TelegramObject
from sqlalchemy.ext.asyncio import AsyncSession

from app.budget.service import handle_mark
from app.config import Settings

router = Router(name="budget")


class IsAdmin(BaseFilter):
    async def __call__(self, event: TelegramObject, is_admin: bool = False) -> bool:
        return is_admin


router.callback_query.filter(IsAdmin())


@router.callback_query(F.data.startswith("bm:"))
async def budget_mark(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    _, action, rid = (callback.data or "").split(":")
    text = await handle_mark(session, settings, int(rid), action)
    await callback.answer(text)
    if action != "later" and callback.message is not None:
        await callback.message.edit_reply_markup(reply_markup=None)
        await callback.message.reply(text)
