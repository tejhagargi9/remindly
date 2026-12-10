"""Encryption for platform tokens (Discord/Slack OAuth tokens) stored in the database.

Uses Fernet (AES-128-CBC + HMAC-SHA256) with TOKEN_ENCRYPTION_KEY. Generate a
key with `python -m remindly_core.crypto`.
"""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from remindly_core.config import Settings


class TokenCipherError(Exception):
    """Raised when tokens can't be encrypted or decrypted."""


class TokenCipher:
    def __init__(self, key: str) -> None:
        try:
            self._fernet = Fernet(key.encode())
        except (ValueError, TypeError) as exc:
            raise TokenCipherError(
                "TOKEN_ENCRYPTION_KEY is not a valid Fernet key. "
                "Generate one with: python -m remindly_core.crypto"
            ) from exc

    @classmethod
    def from_settings(cls, settings: Settings) -> TokenCipher:
        if settings.token_encryption_key is None:
            raise TokenCipherError("TOKEN_ENCRYPTION_KEY is not set")
        return cls(settings.token_encryption_key.get_secret_value())

    def encrypt(self, plaintext: str) -> bytes:
        return self._fernet.encrypt(plaintext.encode())

    def decrypt(self, ciphertext: bytes) -> str:
        try:
            return self._fernet.decrypt(ciphertext).decode()
        except InvalidToken as exc:
            raise TokenCipherError("Token could not be decrypted (wrong key or tampered)") from exc


def generate_key() -> str:
    return Fernet.generate_key().decode()


if __name__ == "__main__":
    print(generate_key())
