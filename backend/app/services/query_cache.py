"""Thread-safe bounded LRU TTL cache strictly partitioned by user_id."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Any
from uuid import UUID

DEFAULT_MAX_SIZE = 256
DEFAULT_TTL_SECONDS = 300


def _normalize_query(query: str) -> str:
    return " ".join((query or "").casefold().split())


class UserScopedLRUCache:
    def __init__(
        self,
        max_size: int = DEFAULT_MAX_SIZE,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
    ) -> None:
        self.max_size = max_size
        self.ttl_seconds = ttl_seconds
        self._lock = threading.RLock()
        self._entries: OrderedDict[tuple[str, str, str, str], tuple[float, Any]] = (
            OrderedDict()
        )
        self._hits = 0
        self._misses = 0

    def _make_key(
        self, user_id: str | UUID, scope: str, query: str, version_token: str = ""
    ) -> tuple[str, str, str, str]:
        return (str(user_id), scope.strip(), _normalize_query(query), str(version_token))

    def _purge_expired(self, now: float) -> None:
        expired = [k for k, (exp, _) in self._entries.items() if exp <= now]
        for k in expired:
            self._entries.pop(k, None)

    def get(
        self,
        user_id: str | UUID,
        scope: str,
        query: str,
        version_token: str = "",
    ) -> Any | None:
        key = self._make_key(user_id, scope, query, version_token)
        now = time.monotonic()
        with self._lock:
            self._purge_expired(now)
            item = self._entries.get(key)
            if item is None:
                self._misses += 1
                return None
            expires_at, value = item
            if expires_at <= now:
                self._entries.pop(key, None)
                self._misses += 1
                return None
            self._entries.move_to_end(key)
            self._hits += 1
            return value

    def set(
        self,
        user_id: str | UUID,
        scope: str,
        query: str,
        value: Any,
        version_token: str = "",
    ) -> None:
        key = self._make_key(user_id, scope, query, version_token)
        now = time.monotonic()
        expires_at = now + self.ttl_seconds
        with self._lock:
            self._purge_expired(now)
            self._entries[key] = (expires_at, value)
            self._entries.move_to_end(key)
            while len(self._entries) > self.max_size:
                self._entries.popitem(last=False)

    def invalidate_user(self, user_id: str | UUID) -> int:
        uid = str(user_id)
        with self._lock:
            to_remove = [k for k in self._entries if k[0] == uid]
            for k in to_remove:
                self._entries.pop(k, None)
            return len(to_remove)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._hits = 0
            self._misses = 0

    def stats(self) -> dict:
        now = time.monotonic()
        with self._lock:
            self._purge_expired(now)
            total = self._hits + self._misses
            return {
                "size": len(self._entries),
                "max_size": self.max_size,
                "ttl_seconds": self.ttl_seconds,
                "hits": self._hits,
                "misses": self._misses,
                "hit_rate": round(self._hits / total, 4) if total else 0.0,
            }


_default_cache = UserScopedLRUCache()


def get(
    user_id: str | UUID, scope: str, query: str, version_token: str = ""
) -> Any | None:
    return _default_cache.get(user_id, scope, query, version_token)


def set(
    user_id: str | UUID, scope: str, query: str, value: Any, version_token: str = ""
) -> None:
    _default_cache.set(user_id, scope, query, value, version_token)


def invalidate_user(user_id: str | UUID) -> int:
    return _default_cache.invalidate_user(user_id)


def cache_stats() -> dict:
    return _default_cache.stats()


def clear_cache() -> None:
    _default_cache.clear()
