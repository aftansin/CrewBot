from aiogram import Router, F
from aiogram.types import CallbackQuery

from utils.budget import handle_mark

budget_router = Router()


@budget_router.callback_query(F.data.startswith("bm:"))
async def budget_mark(callback: CallbackQuery, session, is_admin: bool):
    if not is_admin:
        await callback.answer("Недоступно")
        return
    _, action, rid = callback.data.split(":")
    text = await handle_mark(session, int(rid), action)
    await callback.answer(text)
    if action != "later":
        await callback.message.edit_reply_markup(reply_markup=None)
        await callback.message.reply(text)
