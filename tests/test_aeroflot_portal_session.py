"""Три уровня получения валидного access-токена: кэш / refresh / логин."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.aeroflot_portal.client import LoginResult, PortalAuthError, PortalIdentity, TokenSet
from app.aeroflot_portal.session import PortalNotConfigured, ensure_access_token
from app.db.models import Pilot, PortalAuthStatus
from app.security.crypto import Crypto, generate_key

MARGIN = timedelta(minutes=15)


class _FakeSession:
    async def flush(self) -> None:
        pass


class _FakeClient:
    def __init__(self, *, refresh_result=None, refresh_error=None,
                 login_result=None, login_error=None) -> None:
        self.refresh_result = refresh_result
        self.refresh_error = refresh_error
        self.login_result = login_result
        self.login_error = login_error
        self.refresh_calls: list[tuple[str, str]] = []
        self.login_calls: list[tuple[str, str]] = []

    async def refresh(self, access_token: str, refresh_token: str) -> TokenSet:
        self.refresh_calls.append((access_token, refresh_token))
        if self.refresh_error:
            raise self.refresh_error
        return self.refresh_result

    async def login(self, login: str, password: str) -> LoginResult:
        self.login_calls.append((login, password))
        if self.login_error:
            raise self.login_error
        return self.login_result


def make_pilot(**kw) -> Pilot:
    pilot = Pilot(id=1)
    for key, value in kw.items():
        setattr(pilot, key, value)
    return pilot


def fresh_tokens(minutes_ahead: int) -> TokenSet:
    return TokenSet(
        access_token="new-access", refresh_token="new-refresh",
        expires_at=datetime.now(tz=UTC) + timedelta(minutes=minutes_ahead),
    )


@pytest.fixture
def crypto() -> Crypto:
    return Crypto(generate_key())


async def test_not_configured_raises_without_any_call(crypto):
    pilot = make_pilot(portal_auth_status=PortalAuthStatus.NOT_CONFIGURED)
    client = _FakeClient()
    with pytest.raises(PortalNotConfigured):
        await ensure_access_token(_FakeSession(), pilot, client, crypto, MARGIN)
    assert client.refresh_calls == []
    assert client.login_calls == []


async def test_fresh_token_is_reused_without_network(crypto):
    pilot = make_pilot(
        portal_login="aevstifeev",
        portal_auth_status=PortalAuthStatus.OK,
        portal_access_token_enc=crypto.encrypt("still-good"),
        portal_refresh_token_enc=crypto.encrypt("r"),
        portal_token_expires_at=datetime.now(tz=UTC) + timedelta(hours=12),
    )
    client = _FakeClient()
    token = await ensure_access_token(_FakeSession(), pilot, client, crypto, MARGIN)
    assert token == "still-good"
    assert client.refresh_calls == []
    assert client.login_calls == []


async def test_near_expiry_triggers_refresh_not_login(crypto):
    pilot = make_pilot(
        portal_login="aevstifeev",
        portal_auth_status=PortalAuthStatus.OK,
        portal_access_token_enc=crypto.encrypt("old-access"),
        portal_refresh_token_enc=crypto.encrypt("old-refresh"),
        portal_token_expires_at=datetime.now(tz=UTC) + timedelta(minutes=1),
        portal_password_enc=crypto.encrypt("irrelevant"),
    )
    client = _FakeClient(refresh_result=fresh_tokens(60 * 24))
    token = await ensure_access_token(_FakeSession(), pilot, client, crypto, MARGIN)
    assert token == "new-access"
    assert client.refresh_calls == [("old-access", "old-refresh")]
    assert client.login_calls == []
    assert pilot.portal_auth_status is PortalAuthStatus.OK


async def test_failed_refresh_falls_back_to_login(crypto):
    pilot = make_pilot(
        portal_login="aevstifeev",
        portal_auth_status=PortalAuthStatus.OK,
        portal_access_token_enc=crypto.encrypt("old-access"),
        portal_refresh_token_enc=crypto.encrypt("old-refresh"),
        portal_token_expires_at=datetime.now(tz=UTC) - timedelta(minutes=1),
        portal_password_enc=crypto.encrypt("hunter2"),
    )
    client = _FakeClient(
        refresh_error=PortalAuthError("refresh revoked"),
        login_result=LoginResult(
            tokens=fresh_tokens(60 * 24),
            identity=PortalIdentity("aevstifeev", "Евстифеев", "Андрей", "Валерьевич", "98757"),
        ),
    )
    token = await ensure_access_token(_FakeSession(), pilot, client, crypto, MARGIN)
    assert token == "new-access"
    assert client.login_calls == [("aevstifeev", "hunter2")]
    assert pilot.portal_auth_status is PortalAuthStatus.OK


async def test_failed_login_marks_invalid_and_propagates(crypto):
    pilot = make_pilot(
        portal_login="aevstifeev",
        portal_auth_status=PortalAuthStatus.OK,
        portal_access_token_enc=crypto.encrypt("old-access"),
        portal_refresh_token_enc=crypto.encrypt("old-refresh"),
        portal_token_expires_at=datetime.now(tz=UTC) - timedelta(minutes=1),
        portal_password_enc=crypto.encrypt("wrong-now"),
    )
    client = _FakeClient(
        refresh_error=PortalAuthError("revoked"),
        login_error=PortalAuthError("bad password"),
    )
    with pytest.raises(PortalAuthError):
        await ensure_access_token(_FakeSession(), pilot, client, crypto, MARGIN)
    assert pilot.portal_auth_status is PortalAuthStatus.INVALID


async def test_no_stored_password_marks_invalid_without_calling_login(crypto):
    pilot = make_pilot(
        portal_login="aevstifeev",
        portal_auth_status=PortalAuthStatus.OK,
        portal_access_token_enc=None,
        portal_refresh_token_enc=None,
        portal_password_enc=None,
    )
    client = _FakeClient()
    with pytest.raises(PortalAuthError):
        await ensure_access_token(_FakeSession(), pilot, client, crypto, MARGIN)
    assert client.login_calls == []
    assert pilot.portal_auth_status is PortalAuthStatus.INVALID
