"""Storage keys are server-generated UUIDs."""

from pathlib import Path
from typing import Protocol
from uuid import UUID

from ..core.config import settings


class Storage(Protocol):
    def put(self, key: UUID, data: bytes) -> None: ...
    def read(self, key: UUID) -> bytes: ...
    def delete(self, key: UUID) -> None: ...


class Disk:
    def path(self, key: UUID) -> Path:
        return settings.storage / f"{key}.pdf"

    def put(self, key: UUID, data: bytes) -> None:
        settings.storage.mkdir(parents=True, exist_ok=True)
        self.path(key).write_bytes(data)

    def read(self, key: UUID) -> bytes:
        return self.path(key).read_bytes()

    def delete(self, key: UUID) -> None:
        self.path(key).unlink(missing_ok=True)


storage: Storage = Disk()
