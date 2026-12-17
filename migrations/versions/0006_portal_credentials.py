"""Логин в личный кабинет вместо ссылки подписки

Старая публичная ICS-лента (crew.aeroflot.ru) отключена провайдером.
Вместо неё — логин/пароль в crew-pers-area.aeroflot.ru и JWT-токены,
которые бот обновляет сам в фоне.

Revision ID: 0006
Revises: 0005
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("pilot", sa.Column("portal_login", sa.String(length=64), nullable=True))
    op.add_column("pilot", sa.Column("portal_password_enc", sa.Text(), nullable=True))
    op.add_column("pilot", sa.Column("portal_access_token_enc", sa.Text(), nullable=True))
    op.add_column("pilot", sa.Column("portal_refresh_token_enc", sa.Text(), nullable=True))
    op.add_column(
        "pilot", sa.Column("portal_token_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "pilot",
        sa.Column(
            "portal_auth_status",
            sa.String(length=32),
            nullable=False,
            server_default="NOT_CONFIGURED",
        ),
    )
    op.add_column(
        "pilot",
        sa.Column(
            "portal_invalid_notified",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    op.drop_column("pilot", "portal_invalid_notified")
    op.drop_column("pilot", "portal_auth_status")
    op.drop_column("pilot", "portal_token_expires_at")
    op.drop_column("pilot", "portal_refresh_token_enc")
    op.drop_column("pilot", "portal_access_token_enc")
    op.drop_column("pilot", "portal_password_enc")
    op.drop_column("pilot", "portal_login")
