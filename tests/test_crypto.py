"""Шифрование логина/пароля/токенов личного кабинета в базе."""
from __future__ import annotations

import pytest

from app.security.crypto import Crypto, CryptoError, generate_key


def test_round_trip():
    crypto = Crypto(generate_key())
    token = crypto.encrypt("hunter2")
    assert token != "hunter2"
    assert crypto.decrypt(token) == "hunter2"


def test_different_keys_cannot_decrypt_each_other():
    a = Crypto(generate_key())
    b = Crypto(generate_key())
    token = a.encrypt("secret")
    with pytest.raises(CryptoError):
        b.decrypt(token)


def test_bad_key_raises_crypto_error_not_generic():
    with pytest.raises(CryptoError):
        Crypto("not-a-valid-fernet-key")


def test_generated_key_is_usable():
    key = generate_key()
    crypto = Crypto(key)
    assert crypto.decrypt(crypto.encrypt("x")) == "x"
