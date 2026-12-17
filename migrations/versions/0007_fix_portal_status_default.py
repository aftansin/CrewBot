"""Починка регистра значений portal_auth_status

0006 поставила server_default/значения в нижнем регистре ('not_configured'),
а модель (как и все остальные Enum-колонки в проекте — event_kind,
sync_status, function и т.д.) сопоставляет строку из БД с ИМЕНЕМ члена
Python-enum ('NOT_CONFIGURED'), не с его значением. ALTER TABLE ADD COLUMN
с нижним server_default успел проставить его во все существующие строки
pilot, из-за чего падает любое чтение пилота: LookupError
'not_configured' is not among the defined enum values.

Revision ID: 0007
Revises: 0006
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE pilot ALTER COLUMN portal_auth_status SET DEFAULT 'NOT_CONFIGURED'")
    op.execute(
        "UPDATE pilot SET portal_auth_status = 'NOT_CONFIGURED' "
        "WHERE portal_auth_status = 'not_configured'"
    )
    op.execute("UPDATE pilot SET portal_auth_status = 'OK' WHERE portal_auth_status = 'ok'")
    op.execute(
        "UPDATE pilot SET portal_auth_status = 'INVALID' WHERE portal_auth_status = 'invalid'"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE pilot ALTER COLUMN portal_auth_status SET DEFAULT 'not_configured'")
    op.execute(
        "UPDATE pilot SET portal_auth_status = 'not_configured' "
        "WHERE portal_auth_status = 'NOT_CONFIGURED'"
    )
    op.execute("UPDATE pilot SET portal_auth_status = 'ok' WHERE portal_auth_status = 'OK'")
    op.execute(
        "UPDATE pilot SET portal_auth_status = 'invalid' WHERE portal_auth_status = 'INVALID'"
    )
