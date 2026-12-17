"""Шифрование чувствительных полей (логин/пароль/токены портала) в базе.

Ключ один на всё приложение, лежит в .env (``CREDENTIAL_ENC_KEY``), а не
в коде и не в репозитории. Это НЕ защита от получившего доступ к базе
и к .env одновременно — это защита от утечки одной только базы (бэкап,
дамп, чужие глаза на дашборде), и от того, что пароль пилота лежит в
таблице открытым текстом.

Если переменная не задана, при старте приложения всё падает явной
ошибкой — тихого отката на "хранить как есть" быть не должно.
"""

from __future__ import annotations

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken


class CryptoError(Exception):
    pass


class Crypto:
    def __init__(self, key: str) -> None:
        try:
            self._fernet = Fernet(key.encode("utf-8"))
        except Exception as exc:  # noqa: BLE001 — любая форма битого ключа
            raise CryptoError(
                "CREDENTIAL_ENC_KEY задан, но не является валидным ключом Fernet. "
                "Сгенерировать новый: python -c "
                "\"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
            ) from exc

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise CryptoError(
                "Не удалось расшифровать значение — ключ CREDENTIAL_ENC_KEY сменился "
                "или данные повреждены."
            ) from exc


@lru_cache
def get_crypto(key: str) -> Crypto:
    """Кэш по значению ключа: при тестах с разными ключами не путается."""
    return Crypto(key)


def generate_key() -> str:
    return Fernet.generate_key().decode("utf-8")


__all__ = ["Crypto", "CryptoError", "generate_key", "get_crypto"]
