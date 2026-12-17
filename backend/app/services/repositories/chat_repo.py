"""Chat conversation history persistence shared across SQLite and Postgres."""

import json
from typing import Literal
import uuid

from app.models import ChatMessageOut, SourceCitation
from app.services.repositories.base import _DialectMixin, _utc_now_iso


class SharedChatRepoMixin(_DialectMixin):
    """Shared async chat history operations for SQLite and Neon Postgres."""

    _chat_sources_col: str = "sources_json"

    async def add_chat_message(
        self,
        user_id: str,
        document_id: str,
        role: Literal["user", "assistant"],
        content: str,
        sources: list[SourceCitation] | None = None,
    ) -> ChatMessageOut:
        ph = self._ph
        tbl = self._t("chat_messages")
        src_col = self._chat_sources_col
        json_cast = "::jsonb" if self._tbl_prefix else ""
        serialized_sources = [src.model_dump() for src in (sources or [])]

        def _insert() -> ChatMessageOut:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            created_at = _utc_now_iso()
            with self._connect_rw() as conn:
                if self._tbl_prefix:
                    row = conn.execute(
                        f"""
                        INSERT INTO {tbl} (
                            document_id, user_id, role, content, {src_col}
                        ) VALUES ({ph}, {ph}, {ph}, {ph}, {ph}{json_cast})
                        RETURNING id::text, document_id::text, role, content, {src_col}, created_at
                        """,
                        (document_id, user_id, role, content, json.dumps(serialized_sources)),
                    ).fetchone()
                    assert row is not None
                    created = row["created_at"]
                    created_str = (
                        created.isoformat() if hasattr(created, "isoformat") else str(created)
                    )
                    return ChatMessageOut(
                        id=str(row["id"]),
                        document_id=str(row["document_id"]),
                        role=row["role"],
                        content=row["content"],
                        sources=sources or [],
                        created_at=created_str,
                    )
                msg_id = str(uuid.uuid4())
                conn.execute(
                    f"""
                    INSERT INTO {tbl} (
                        id, document_id, user_id, role, content, {src_col}, created_at
                    ) VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph})
                    """,
                    (
                        msg_id,
                        document_id,
                        user_id,
                        role,
                        content,
                        json.dumps(serialized_sources),
                        created_at,
                    ),
                )
                return ChatMessageOut(
                    id=msg_id,
                    document_id=document_id,
                    role=role,
                    content=content,
                    sources=sources or [],
                    created_at=created_at,
                )

        return await self._run_db(_insert)

    async def list_chat_messages(
        self, user_id: str, document_id: str, limit: int = 40
    ) -> list[ChatMessageOut]:
        ph = self._ph
        tbl = self._t("chat_messages")
        src_col = self._chat_sources_col
        id_cast = "::text" if self._tbl_prefix else ""

        def _query() -> list[ChatMessageOut]:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect() as conn:  # type: ignore[attr-defined]
                rows = conn.execute(
                    f"""
                    SELECT id{id_cast} AS id, document_id{id_cast} AS document_id,
                           role, content, {src_col}, created_at
                    FROM {tbl}
                    WHERE user_id = {ph} AND document_id = {ph}
                    ORDER BY created_at ASC
                    LIMIT {ph}
                    """,
                    (user_id, document_id, limit),
                ).fetchall()
            out: list[ChatMessageOut] = []
            for row in rows:
                raw_sources = row[src_col] or []
                if isinstance(raw_sources, str):
                    raw_sources = json.loads(raw_sources)
                created = row["created_at"]
                created_str = (
                    created.isoformat() if hasattr(created, "isoformat") else str(created)
                )
                out.append(
                    ChatMessageOut(
                        id=str(row["id"]),
                        document_id=str(row["document_id"]),
                        role=row["role"],
                        content=row["content"],
                        sources=[SourceCitation(**s) for s in raw_sources],
                        created_at=created_str,
                    )
                )
            return out

        return await self._run_db(_query)

    async def clear_chat_messages(self, user_id: str, document_id: str) -> int:
        ph = self._ph
        tbl = self._t("chat_messages")

        def _delete() -> int:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect_rw() as conn:
                cur = conn.execute(
                    f"DELETE FROM {tbl} WHERE user_id = {ph} AND document_id = {ph}",
                    (user_id, document_id),
                )
                return int(cur.rowcount or 0)

        return await self._run_db(_delete)
