"""Master-key-file stand-in for the three KMS calls the credential store makes.

Saved Git tokens are sealed with a per-token data key (unchanged upstream
logic). On AWS, KMS wraps that data key. Here a 256-bit master key in a file
readable only by the current user wraps it, with the same encryption context
bound in as authenticated data.
"""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .errors import client_error


def _aad(context: dict | None) -> bytes:
    return json.dumps(context or {}, sort_keys=True, separators=(",", ":")).encode()


class LocalKMS:
    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.folder, 0o700)
        except OSError:
            pass
        self._key_path = self.folder / "master.key"

    def _master(self) -> bytes:
        if not self._key_path.exists():
            fd = os.open(self._key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(secrets.token_bytes(32))
        return self._key_path.read_bytes()

    def generate_data_key(self, KeyId: str, KeySpec: str = "AES_256", **kwargs: Any) -> dict:
        plaintext = secrets.token_bytes(32)
        nonce = secrets.token_bytes(12)
        wrapped = AESGCM(self._master()).encrypt(
            nonce, plaintext, _aad(kwargs.get("EncryptionContext"))
        )
        return {"Plaintext": plaintext, "CiphertextBlob": nonce + wrapped, "KeyId": KeyId}

    def decrypt(self, CiphertextBlob: bytes, **kwargs: Any) -> dict:
        nonce, wrapped = CiphertextBlob[:12], CiphertextBlob[12:]
        try:
            plaintext = AESGCM(self._master()).decrypt(
                nonce, wrapped, _aad(kwargs.get("EncryptionContext"))
            )
        except InvalidTag as e:
            raise client_error(
                "InvalidCiphertextException", "Could not decrypt the data key", "Decrypt"
            ) from e
        return {"Plaintext": plaintext, "KeyId": kwargs.get("KeyId", "local-master-key")}

    def describe_key(self, KeyId: str, **kwargs: Any) -> dict:
        self._master()
        return {"KeyMetadata": {"KeyId": KeyId, "Enabled": True, "KeyState": "Enabled"}}
