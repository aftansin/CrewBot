"""Клиент личного кабинета crew-pers-area.aeroflot.ru.

Старая публичная ICS-лента отключена провайдером. Вместо неё — обычный
логин/пароль и пара JWT (access + refresh), как в любом современном SPA:

* ``POST /gate/api/v2/login``        {"login": ..., "password": ...}
* ``POST /gate/api/v2/refresh_token`` {"refreshToken": ...}, заголовок
  ``Authorization: Bearer <ещё живой access-токен>``
* ``GET  /gate/pers_area/api/v3/calendar/pilots?startDate=...&endDate=...``
  заголовок ``Authorization: Bearer <access-токен>``

Формат подтверждён разбором самого фронтенда портала (webpack-бандл),
а не документацией — публичного описания API нет. ``login``/``refresh_token``
проверены по исходнику, ``calendar/pilots`` — по живому ответу. Если
провайдер когда-нибудь поменяет контракт, здесь единственное место, где
это нужно будет поправить — остальной бот знает только ``ParsedEvent``.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import aiohttp

from app.http.proxy import mask_proxy, proxy_order, socks_connector

logger = logging.getLogger(__name__)


class PortalError(Exception):
    """Портал недоступен или ответил не тем, что ожидалось."""


class PortalAuthError(PortalError):
    """Логин/пароль неверны, либо refresh-токен уже не принимается.

    Отдельный класс — чтобы вызывающий код мог отличить "попробуй позже"
    от "спроси у пилота пароль заново", а не гадать по тексту сообщения.
    """


@dataclass(slots=True)
class TokenSet:
    access_token: str
    refresh_token: str
    expires_at: datetime  # всегда UTC, aware


@dataclass(slots=True)
class PortalIdentity:
    login: str
    surname: str
    first_name: str
    patronymic: str | None
    personnel_number: str | None


@dataclass(slots=True)
class LoginResult:
    tokens: TokenSet
    identity: PortalIdentity


class PortalClient:
    def __init__(
        self,
        base_url: str,
        login_path: str,
        refresh_path: str,
        calendar_path: str,
        timeout_seconds: int = 30,
        retries: int = 3,
        proxies: list[str] | None = None,
        user_agent: str = "CrewApp/2.0 (+personal area client)",
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._login_path = login_path
        self._refresh_path = refresh_path
        self._calendar_path = calendar_path
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._retries = max(1, retries)
        self._proxies = [p.strip() for p in (proxies or []) if p.strip()]
        self._user_agent = user_agent
        self._session: aiohttp.ClientSession | None = None
        self._warned_socks = False

    @property
    def _base_headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "Accept-Language": "ru-RU",
            "Content-Type": "application/json",
            "User-Agent": self._user_agent,
        }

    async def start(self) -> None:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=self._timeout, headers=self._base_headers
            )

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    # ------------------------------------------------------------------
    # Публичное API
    # ------------------------------------------------------------------

    async def login(self, login: str, password: str) -> LoginResult:
        payload = await self._request(
            "POST", self._login_path, json={"login": login, "password": password}
        )
        return _parse_login_payload(payload)

    async def refresh(self, access_token: str, refresh_token: str) -> TokenSet:
        """Обновляет пару токенов. Старый access передаётся в заголовке —

        так делает сам фронтенд портала, и без него сервер отвечает 401
        даже с валидным refresh-токеном.
        """
        payload = await self._request(
            "POST",
            self._refresh_path,
            json={"refreshToken": refresh_token},
            extra_headers={"Authorization": f"Bearer {access_token}"},
        )
        return _parse_token_payload(payload)

    async def fetch_calendar(
        self, access_token: str, start: date, end: date, tz_offset: str = "+03:00"
    ) -> dict:
        """Возвращает сырой payload: {"activities": [...], ...}.

        Разбор в ``ParsedEvent`` — отдельным модулем (``parse.py``), чтобы
        протокольный код и разбор данных не перемешивались, как раньше
        с iCalendar.
        """
        params = {
            "startDate": start.isoformat(),
            "endDate": end.isoformat(),
            "viewTimeZone": tz_offset,
        }
        return await self._request(
            "GET",
            self._calendar_path,
            params=params,
            extra_headers={"Authorization": f"Bearer {access_token}"},
        )

    # ------------------------------------------------------------------
    # Транспорт
    # ------------------------------------------------------------------

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict | None = None,
        params: dict | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> dict:
        if self._session is None or self._session.closed:
            await self.start()

        url = f"{self._base_url}{path}"
        last_error: Exception | None = None

        for attempt in range(1, self._retries + 1):
            for proxy in proxy_order(self._proxies):
                try:
                    return await self._attempt(
                        method, url, proxy, json, params, extra_headers
                    )
                except PortalAuthError:
                    raise  # неверный пароль/токен — повторять бессмысленно
                except PortalError as exc:
                    last_error = exc
                    logger.warning("Узел %s: %s", mask_proxy(proxy), exc)
                except (TimeoutError, aiohttp.ClientError) as exc:
                    last_error = exc
                    logger.warning("Узел %s недоступен: %s", mask_proxy(proxy), exc)

            if attempt < self._retries:
                await asyncio.sleep(2**attempt)

        raise PortalError(f"Портал недоступен после {self._retries} попыток: {last_error}")

    async def _attempt(
        self,
        method: str,
        url: str,
        proxy: str | None,
        json: dict | None,
        params: dict | None,
        extra_headers: dict[str, str] | None,
    ) -> dict:
        assert self._session is not None

        socks = None
        proxy_arg: str | None = None
        if proxy:
            if proxy.startswith("socks"):
                try:
                    socks = socks_connector(proxy)
                except ImportError as exc:
                    if not self._warned_socks:
                        logger.error(
                            "Для SOCKS-прокси нужен пакет aiohttp-socks. "
                            "Запрос пойдёт напрямую."
                        )
                        self._warned_socks = True
                    raise PortalError("aiohttp-socks не установлен") from exc
            else:
                proxy_arg = proxy

        kwargs: dict = {}
        if json is not None:
            kwargs["json"] = json
        if params is not None:
            kwargs["params"] = params
        if extra_headers:
            kwargs["headers"] = extra_headers
        if proxy_arg:
            kwargs["proxy"] = proxy_arg

        session = self._session
        temp_session: aiohttp.ClientSession | None = None
        if socks is not None:
            temp_session = aiohttp.ClientSession(
                timeout=self._timeout, headers=self._base_headers, connector=socks
            )
            session = temp_session

        try:
            async with session.request(method, url, **kwargs) as response:
                if response.status in (401, 403):
                    raise PortalAuthError(f"HTTP {response.status}")
                if response.status >= 500:
                    raise PortalError(f"HTTP {response.status}")
                try:
                    body = await response.json(content_type=None)
                except Exception as exc:  # noqa: BLE001
                    raise PortalError(f"Ответ не является JSON: {exc}") from exc
                if response.status != 200:
                    raise PortalError(f"HTTP {response.status}: {body}")
        finally:
            if temp_session is not None:
                await temp_session.close()

        res_code = body.get("resCode")
        if res_code not in (0, None):
            message = body.get("userMessage") or body.get("techMessage") or body
            # Неверный логин/пароль портал тоже иногда отдаёт как 200
            # с ненулевым resCode, а не как HTTP 401 — оба случая считаем
            # ошибкой авторизации для единообразия вызывающего кода.
            raise PortalAuthError(f"resCode={res_code}: {message}")
        return body


def _parse_token_payload(body: dict) -> TokenSet:
    payload = body.get("payload") or {}
    access = payload.get("accessToken")
    refresh = payload.get("refreshToken")
    expires = payload.get("accessTokenExpires")
    if not access or not refresh or expires is None:
        raise PortalError(f"В ответе портала нет токенов: {body}")
    return TokenSet(
        access_token=access,
        refresh_token=refresh,
        expires_at=datetime.fromtimestamp(int(expires), tz=UTC),
    )


def _parse_login_payload(body: dict) -> LoginResult:
    tokens = _parse_token_payload(body)
    user = (body.get("payload") or {}).get("userData") or {}
    identity = PortalIdentity(
        login=user.get("login", ""),
        surname=user.get("surname", ""),
        first_name=user.get("firstName", ""),
        patronymic=user.get("patronymic") or None,
        personnel_number=user.get("personnelNumber") or None,
    )
    return LoginResult(tokens=tokens, identity=identity)


def needs_refresh(expires_at: datetime, margin: timedelta) -> bool:
    return datetime.now(tz=UTC) + margin >= expires_at


__all__ = [
    "LoginResult",
    "PortalAuthError",
    "PortalClient",
    "PortalError",
    "PortalIdentity",
    "TokenSet",
    "needs_refresh",
]
