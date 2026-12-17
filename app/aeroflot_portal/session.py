"""Поддержание валидного access-токена личного кабинета.

Три уровня, от дешёвого к дорогому:

1. Сохранённый access-токен ещё не близок к истечению — просто
   расшифровываем и отдаём, в сеть не ходим вовсе.
2. Токен скоро истечёт (или уже истёк) — обновляем по refresh-токену.
   Это не требует пароля и не трогает его.
3. Refresh-токен тоже не принят (сессия отозвана, пароль сменили
   на портале, давно не заходили) — последняя попытка: полный логин
   по сохранённому паролю. Если и это не проходит — статус INVALID,
   и дальше без нового пароля от пилота синхронизация не пойдёт:
   молча перезаписывать нечем, гадать нельзя.

Всё шифрование/расшифровка — здесь и только здесь; выше по стеку
(sync/service.py) токены не видны вовсе, только факт "есть доступ / нет".
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.aeroflot_portal.client import PortalAuthError, PortalClient, PortalError, needs_refresh
from app.db import repo
from app.db.models import Pilot, PortalAuthStatus
from app.security.crypto import Crypto

logger = logging.getLogger(__name__)


class PortalNotConfigured(PortalError):
    """У пилота вообще не задан логин — ещё не проходил привязку."""


async def ensure_access_token(
    session: AsyncSession,
    pilot: Pilot,
    client: PortalClient,
    crypto: Crypto,
    margin: timedelta,
) -> str:
    if pilot.portal_auth_status is PortalAuthStatus.NOT_CONFIGURED or not pilot.portal_login:
        raise PortalNotConfigured("Личный кабинет не привязан")

    if (
        pilot.portal_access_token_enc
        and pilot.portal_token_expires_at
        and not needs_refresh(_aware(pilot.portal_token_expires_at), margin)
    ):
        return crypto.decrypt(pilot.portal_access_token_enc)

    # Токен скоро истечёт или уже истёк — пробуем обновить без пароля.
    if pilot.portal_access_token_enc and pilot.portal_refresh_token_enc:
        try:
            old_access = crypto.decrypt(pilot.portal_access_token_enc)
            old_refresh = crypto.decrypt(pilot.portal_refresh_token_enc)
            tokens = await client.refresh(old_access, old_refresh)
        except PortalAuthError:
            logger.info(
                "Пилот %s: refresh-токен не принят, пробую полный вход", pilot.id
            )
        else:
            await repo.set_portal_tokens(
                session,
                pilot,
                access_token_enc=crypto.encrypt(tokens.access_token),
                refresh_token_enc=crypto.encrypt(tokens.refresh_token),
                expires_at=tokens.expires_at,
            )
            return tokens.access_token

    # Refresh не получился (или токенов ещё не было) — последний шанс:
    # полный вход по сохранённому паролю.
    if not pilot.portal_password_enc:
        await repo.set_portal_invalid(session, pilot)
        raise PortalAuthError("Пароль не сохранён, обновить токен нечем")

    password = crypto.decrypt(pilot.portal_password_enc)
    try:
        result = await client.login(pilot.portal_login, password)
    except PortalAuthError:
        await repo.set_portal_invalid(session, pilot)
        raise

    await repo.set_portal_credentials(
        session,
        pilot,
        login=pilot.portal_login,
        password_enc=pilot.portal_password_enc,
        access_token_enc=crypto.encrypt(result.tokens.access_token),
        refresh_token_enc=crypto.encrypt(result.tokens.refresh_token),
        expires_at=result.tokens.expires_at,
    )
    return result.tokens.access_token


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


__all__ = ["PortalNotConfigured", "ensure_access_token"]
