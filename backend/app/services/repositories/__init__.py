"""Repository building blocks composed by backend.app.services.store."""

from app.services.repositories.base import (
    BaseStore,
    _AuthHelperMixin,
    _DialectMixin,
    _LEGACY_PBKDF2_ITERATIONS,
    _PBKDF2_ITERATIONS,
    _load_or_create_auth_secret,
    _today_str,
    _utc_now_iso,
)
from app.services.repositories.chat_repo import SharedChatRepoMixin
from app.services.repositories.chunks_repo import PgChunksRepoMixin, SQLiteChunksRepoMixin
from app.services.repositories.documents_repo import PgDocumentsRepoMixin, SQLiteDocumentsRepoMixin
from app.services.repositories.features_repo import FeaturesRepoMixin
from app.services.repositories.pg_conn import (
    _PgConnectionPool,
    _PgConnectionWrapper,
    _PgResultCursor,
    _open_raw_pg8000,
    _split_sql_statements,
    connect_pg8000,
    sanitize_sql_params,
    validate_sql_params,
)
from app.services.repositories.usage_repo import (
    PgAccountDeleteMixin,
    SharedUsageSecurityRepoMixin,
    SQLiteAccountDeleteMixin,
)
from app.services.repositories.users_repo import SharedUsersRepoMixin

__all__ = [
    "BaseStore",
    "_AuthHelperMixin",
    "_DialectMixin",
    "_LEGACY_PBKDF2_ITERATIONS",
    "_PBKDF2_ITERATIONS",
    "_load_or_create_auth_secret",
    "_today_str",
    "_utc_now_iso",
    "SharedChatRepoMixin",
    "PgChunksRepoMixin",
    "SQLiteChunksRepoMixin",
    "PgDocumentsRepoMixin",
    "SQLiteDocumentsRepoMixin",
    "FeaturesRepoMixin",
    "_PgConnectionPool",
    "_PgConnectionWrapper",
    "_PgResultCursor",
    "_open_raw_pg8000",
    "_split_sql_statements",
    "connect_pg8000",
    "sanitize_sql_params",
    "validate_sql_params",
    "PgAccountDeleteMixin",
    "SharedUsageSecurityRepoMixin",
    "SQLiteAccountDeleteMixin",
    "SharedUsersRepoMixin",
]
