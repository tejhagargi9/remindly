import pytest

from remindly_core.config import Settings
from remindly_core.crypto import TokenCipher, TokenCipherError, generate_key


def test_round_trip() -> None:
    cipher = TokenCipher(generate_key())
    token = "xoxb-123-abc"
    encrypted = cipher.encrypt(token)
    assert token.encode() not in encrypted
    assert cipher.decrypt(encrypted) == token


def test_wrong_key_fails() -> None:
    encrypted = TokenCipher(generate_key()).encrypt("secret")
    with pytest.raises(TokenCipherError, match="could not be decrypted"):
        TokenCipher(generate_key()).decrypt(encrypted)


def test_invalid_key_is_explained() -> None:
    with pytest.raises(TokenCipherError, match="not a valid Fernet key"):
        TokenCipher("not-a-key")


def test_missing_key_in_settings(settings: Settings) -> None:
    with pytest.raises(TokenCipherError, match="not set"):
        TokenCipher.from_settings(settings)
