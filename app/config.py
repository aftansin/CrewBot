"""Конфигурация приложения. Единственное место, где читается окружение."""

from __future__ import annotations

import re
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Telegram ---
    bot_token: str
    # Читается строкой, а не list[int]: для составных типов pydantic-settings
    # сначала пробует разобрать значение как JSON, и "123,456" на этом падает.
    admin_ids_raw: str = Field(default="", validation_alias="ADMIN_IDS")

    # --- База данных ---
    database_url: str = "postgresql+asyncpg://crewbot:crewbot@db:5432/crewbot"

    # --- Календарь (старое, отключено провайдером, оставлено для истории) ---
    ics_url_prefix: str = "https://crew.aeroflot.ru/api/calendar/ics/"

    # --- Личный кабинет (новый источник плана) ---
    portal_base_url: str = "https://crew-pers-area.aeroflot.ru"
    portal_login_path: str = "/gate/api/v2/login"
    portal_refresh_path: str = "/gate/api/v2/refresh_token"
    portal_calendar_path: str = "/gate/pers_area/api/v3/calendar/pilots"
    # Сколько дней вперёд и назад тянуть план за один опрос.
    portal_window_back_days: int = 14
    portal_window_forward_days: int = 60
    # Обновлять access-токен заранее, не дожидаясь самого истечения.
    portal_token_refresh_margin_minutes: int = 15
    # Ключ шифрования логина/пароля/токенов в базе (Fernet, urlsafe base64,
    # 32 байта). Сгенерировать: python -c "from cryptography.fernet import
    # Fernet; print(Fernet.generate_key().decode())". Без него приложение
    # не стартует — хранить секреты открытым текстом нельзя даже временно.
    credential_enc_key: str

    http_timeout_seconds: int = 30
    http_retries: int = 3
    # Прокси для запросов к календарю, через запятую. Пусто — напрямую.
    # Формат: socks5://host:port или http://host:port (с логином:
    # socks5://user:pass@host:port). Выбирается случайно на каждый запрос.
    calendar_proxies_raw: str = Field(default="", validation_alias="CALENDAR_PROXIES")
    # Как бот представляется провайдеру. Честное самоназвание, не маскировка.
    calendar_user_agent: str = "CrewApp/2.0 (+calendar subscription client)"
    # Условные запросы: спрашивать провайдера, изменилась ли лента.
    conditional_requests: bool = True

    # --- Опрос ---
    # Интервал по умолчанию для новых пилотов, в минутах.
    poll_interval_minutes: int = 180
    poll_interval_min_minutes: int = 15
    poll_interval_max_minutes: int = 1440
    # Случайный разброс старта задач, чтобы все пилоты не ломились
    # к провайдеру в одну и ту же секунду.
    poll_jitter_seconds: int = 300

    # --- Предохранитель ---
    # Если из ленты за один проход пропала доля будущих событий больше этой,
    # синхронизация отменяется целиком и админу уходит предупреждение.
    # Защита от неполного/битого ответа провайдера.
    cancel_guard_ratio: float = 0.5
    cancel_guard_min_events: int = 4

    # --- Погода перед вылетом ---
    weather_enabled: bool = True

    # --- Платежи (лента бюджета) ---
    budget_ics_url: str = ""
    budget_marks_url: str = ""
    budget_marks_token: str = ""
    # Чат для напоминаний. Пусто — первый из ADMIN_IDS.
    budget_chat_id: int | None = None

    # --- Прочее ---
    default_timezone: str = "Europe/Moscow"
    log_level: str = "INFO"

    @field_validator("default_timezone")
    @classmethod
    def _check_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:  # pragma: no cover - конфиг-ошибка
            raise ValueError(f"Неизвестная таймзона: {value}") from exc
        return value

    @property
    def default_tz(self) -> ZoneInfo:
        return ZoneInfo(self.default_timezone)

    @property
    def calendar_proxies(self) -> list[int]:
        return [p.strip() for p in re.split(r"[,\s]+", self.calendar_proxies_raw) if p.strip()]

    @property
    def admin_ids(self) -> list[int]:
        """Разбирает "123, 456" в список id. Мусор молча отбрасывается."""
        result: list[int] = []
        for part in re.split(r"[,;\s]+", self.admin_ids_raw):
            part = part.strip()
            if not part:
                continue
            try:
                result.append(int(part))
            except ValueError:
                continue
        return result

    @property
    def budget_chat(self) -> int | None:
        if self.budget_chat_id:
            return self.budget_chat_id
        return self.admin_ids[0] if self.admin_ids else None

    def is_admin(self, user_id: int) -> bool:
        return user_id in self.admin_ids


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
