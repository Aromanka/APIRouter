import hashlib
import os
import secrets
from pathlib import Path

from cryptography.fernet import Fernet


def digest(value: str):
    return hashlib.sha256(value.encode()).hexdigest()


def new_token():
    return "rt-" + secrets.token_urlsafe(36)


class Vault:
    @staticmethod
    def generate(path: Path):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as f:
            f.write(Fernet.generate_key())

    def __init__(self, path: Path):
        self.path = path
        self._key = path.read_bytes().strip()
        self._fernet = Fernet(self._key)

    def check(self):
        if not secrets.compare_digest(self.path.read_bytes().strip(), self._key):
            raise ValueError("Master key changed")

    def seal(self, value):
        return self._fernet.encrypt(value.encode())

    def open(self, value):
        return self._fernet.decrypt(value).decode()
