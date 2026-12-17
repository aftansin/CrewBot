"""Клиент личного кабинета: разбор токенов, честное самоназвание.

Сетевые вызовы (login/refresh/fetch_calendar через aiohttp) здесь не
гоняются — по тому же принципу, что и в test_fetch.py для старого
ICS-фетчера: протокольные детали проверены вручную против живого
портала, тестами покрыт чистый разбор ответа и классификация ошибок.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.aeroflot_portal.client import (
    PortalClient,
    PortalError,
    _parse_login_payload,
    _parse_token_payload,
    needs_refresh,
)

LOGIN_PAYLOAD = {
    "resCode": 0,
    "payload": {
        "accessToken": "a.b.c",
        "refreshToken": "r.e.f",
        "accessTokenExpires": 1797622639,
        "userData": {
            "login": "aevstifeev",
            "surname": "Евстифеев",
            "firstName": "Андрей",
            "patronymic": "Валерьевич",
            "personnelNumber": "98757",
        },
    },
}


def test_user_agent_is_named_not_disguised():
    client = PortalClient("https://x", "/login", "/refresh", "/calendar")
    assert "CrewApp" in client._user_agent
    assert "iPhone" not in client._user_agent
    assert "Mozilla" not in client._user_agent


def test_parse_token_payload_reads_expiry_as_utc():
    tokens = _parse_token_payload(LOGIN_PAYLOAD)
    assert tokens.access_token == "a.b.c"
    assert tokens.refresh_token == "r.e.f"
    assert tokens.expires_at.tzinfo is not None


def test_parse_token_payload_without_tokens_is_an_error():
    with pytest.raises(PortalError):
        _parse_token_payload({"resCode": 0, "payload": {}})


def test_parse_login_payload_reads_identity():
    result = _parse_login_payload(LOGIN_PAYLOAD)
    assert result.identity.login == "aevstifeev"
    assert result.identity.surname == "Евстифеев"
    assert result.identity.first_name == "Андрей"
    assert result.identity.patronymic == "Валерьевич"
    assert result.tokens.access_token == "a.b.c"


def test_needs_refresh_true_near_expiry():
    expires = datetime.now(tz=UTC) + timedelta(minutes=5)
    assert needs_refresh(expires, timedelta(minutes=15)) is True


def test_needs_refresh_false_far_from_expiry():
    expires = datetime.now(tz=UTC) + timedelta(hours=12)
    assert needs_refresh(expires, timedelta(minutes=15)) is False
