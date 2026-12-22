"""Legacy files use server-generated UUIDs. New uploads go into document_blobs."""

from pathlib import Path
from typing import Protocol
from uuid import UUID

from ..core.config import settings


class Storage(Protocol):
    def read(self, key: UUID) -> bytes: ...
    def delete(self, key: UUID) -> None: ...


class Disk:
    def path(self, key: UUID) -> Path:
        return settings.storage / f"{key}.pdf"

    def read(self, key: UUID) -> bytes:
        return self.path(key).read_bytes()

    def delete(self, key: UUID) -> None:
        self.path(key).unlink(missing_ok=True)


storage: Storage = Disk()
