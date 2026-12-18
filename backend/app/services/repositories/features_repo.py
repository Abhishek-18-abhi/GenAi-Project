"""Phase 4 repository mixin: answer feedback, document collections, and read-only share links."""

from __future__ import annotations

import json
import secrets
import time
from typing import Any
import uuid

from app.models import (
    ChatMessageOut,
    CollectionOut,
    EvalFeedbackReport,
    FeedbackItem,
    SharedDocumentView,
    ShareLinkOut,
    SourceCitation,
)
from app.services.repositories.base import _DialectMixin, _utc_now_iso


class FeaturesRepoMixin(_DialectMixin):
    """Shared SQLite + Neon Postgres persistence for feedback, collections, and share links."""

    async def save_answer_feedback(
        self,
        user_id: str,
        document_id: str,
        message_id: str,
        rating: str,
        comment: str = "",
    ) -> FeedbackItem:
        docs_tbl = self._t("documents")
        msgs_tbl = self._t("chat_messages")
        fb_tbl = self._t("answer_feedback")
        p = self._ph
        fid = str(uuid.uuid4())
        now_iso = _utc_now_iso()
        clean_rating = "up" if rating == "up" else "down"
        clean_comment = (comment or "").strip()[:1000]

        def _upsert() -> FeedbackItem:
            with self._connect_rw() as conn:
                doc_row = conn.execute(
                    f"SELECT filename FROM {docs_tbl} WHERE id = {p} AND user_id = {p}",
                    (document_id, user_id),
                ).fetchone()
                if not doc_row:
                    raise ValueError("Document not found.")
                filename = str(doc_row[0])

                msg_row = conn.execute(
                    f"SELECT role, content, created_at FROM {msgs_tbl} "
                    f"WHERE id = {p} AND document_id = {p} AND user_id = {p}",
                    (message_id, document_id, user_id),
                ).fetchone()
                if not msg_row:
                    raise ValueError("Message not found.")
                answer_excerpt = str(msg_row[1])[:360]

                prev_user = conn.execute(
                    f"SELECT content FROM {msgs_tbl} "
                    f"WHERE document_id = {p} AND user_id = {p} "
                    f"AND role = 'user' AND created_at <= {p} "
                    f"ORDER BY created_at DESC LIMIT 1",
                    (document_id, user_id, msg_row[2]),
                ).fetchone()
                question = str(prev_user[0])[:300] if prev_user else ""

                existing = conn.execute(
                    f"SELECT id FROM {fb_tbl} WHERE user_id = {p} AND message_id = {p}",
                    (user_id, message_id),
                ).fetchone()
                if existing:
                    row_id = str(existing[0])
                    conn.execute(
                        f"UPDATE {fb_tbl} SET rating = {p}, comment = {p}, "
                        f"question = {p}, answer_excerpt = {p} WHERE id = {p}",
                        (clean_rating, clean_comment, question, answer_excerpt, row_id),
                    )
                else:
                    row_id = fid
                    conn.execute(
                        f"INSERT INTO {fb_tbl} "
                        f"(id, user_id, document_id, message_id, rating, comment, question, answer_excerpt, created_at) "
                        f"VALUES ({p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p})",
                        (
                            row_id,
                            user_id,
                            document_id,
                            message_id,
                            clean_rating,
                            clean_comment,
                            question,
                            answer_excerpt,
                            now_iso,
                        ),
                    )
            return FeedbackItem(
                id=row_id,
                document_id=document_id,
                filename=filename,
                message_id=message_id,
                rating="up" if clean_rating == "up" else "down",
                comment=clean_comment,
                question=question,
                answer_excerpt=answer_excerpt,
                created_at=now_iso,
            )

        return await self._run_db(_upsert)

    async def list_eval_feedback(self, user_id: str, limit: int = 100) -> EvalFeedbackReport:
        fb_tbl = self._t("answer_feedback")
        docs_tbl = self._t("documents")
        p = self._ph

        def _query() -> EvalFeedbackReport:
            with self._connect_rw() as conn:
                rows = conn.execute(
                    f"SELECT f.id, f.document_id, COALESCE(d.filename, ''), f.message_id, "
                    f"f.rating, f.comment, f.question, f.answer_excerpt, f.created_at "
                    f"FROM {fb_tbl} f "
                    f"LEFT JOIN {docs_tbl} d ON d.id = f.document_id AND d.user_id = f.user_id "
                    f"WHERE f.user_id = {p} "
                    f"ORDER BY f.created_at DESC LIMIT {int(limit)}",
                    (user_id,),
                ).fetchall()
            items = [
                FeedbackItem(
                    id=str(r[0]),
                    document_id=str(r[1]),
                    filename=str(r[2] or ""),
                    message_id=str(r[3]),
                    rating="up" if str(r[4]) == "up" else "down",
                    comment=str(r[5] or ""),
                    question=str(r[6] or ""),
                    answer_excerpt=str(r[7] or ""),
                    created_at=str(r[8]),
                )
                for r in rows
            ]
            total = len(items)
            up = sum(1 for i in items if i.rating == "up")
            down = total - up
            rate = round(up / total, 4) if total else 0.0
            return EvalFeedbackReport(
                total=total,
                thumbs_up=up,
                thumbs_down=down,
                approval_rate=rate,
                items=items,
            )

        return await self._run_db(_query)

    async def list_collections(self, user_id: str) -> tuple[list[CollectionOut], dict[str, str]]:
        col_tbl = self._t("collections")
        map_tbl = self._t("document_collections")
        docs_tbl = self._t("documents")
        p = self._ph

        def _query() -> tuple[list[CollectionOut], dict[str, str]]:
            with self._connect_rw() as conn:
                cols = conn.execute(
                    f"SELECT id, name, color, created_at FROM {col_tbl} "
                    f"WHERE user_id = {p} ORDER BY name ASC",
                    (user_id,),
                ).fetchall()
                links = conn.execute(
                    f"SELECT dc.document_id, dc.collection_id FROM {map_tbl} dc "
                    f"INNER JOIN {docs_tbl} d ON d.id = dc.document_id AND d.user_id = dc.user_id "
                    f"WHERE dc.user_id = {p}",
                    (user_id,),
                ).fetchall()
            doc_map = {str(r[0]): str(r[1]) for r in links}
            counts: dict[str, int] = {}
            for cid in doc_map.values():
                counts[cid] = counts.get(cid, 0) + 1
            out = [
                CollectionOut(
                    id=str(r[0]),
                    name=str(r[1]),
                    color=str(r[2] or "#6366f1"),
                    document_count=counts.get(str(r[0]), 0),
                    created_at=str(r[3]),
                )
                for r in cols
            ]
            return out, doc_map

        return await self._run_db(_query)

    async def create_collection(self, user_id: str, name: str, color: str = "#6366f1") -> CollectionOut:
        col_tbl = self._t("collections")
        p = self._ph
        cid = str(uuid.uuid4())
        now_iso = _utc_now_iso()
        clean_name = name.strip()[:80]
        clean_color = (color or "#6366f1").strip()[:24]

        def _insert() -> CollectionOut:
            with self._connect_rw() as conn:
                conn.execute(
                    f"INSERT INTO {col_tbl} (id, user_id, name, color, created_at) "
                    f"VALUES ({p}, {p}, {p}, {p}, {p})",
                    (cid, user_id, clean_name, clean_color, now_iso),
                )
            return CollectionOut(id=cid, name=clean_name, color=clean_color, document_count=0, created_at=now_iso)

        return await self._run_db(_insert)

    async def delete_collection(self, user_id: str, collection_id: str) -> bool:
        col_tbl = self._t("collections")
        map_tbl = self._t("document_collections")
        p = self._ph

        def _del() -> bool:
            with self._connect_rw() as conn:
                conn.execute(
                    f"DELETE FROM {map_tbl} WHERE collection_id = {p} AND user_id = {p}",
                    (collection_id, user_id),
                )
                cur = conn.execute(
                    f"DELETE FROM {col_tbl} WHERE id = {p} AND user_id = {p}",
                    (collection_id, user_id),
                )
                return bool(getattr(cur, "rowcount", 0) > 0)

        return await self._run_db(_del)

    async def set_document_collection(
        self,
        user_id: str,
        document_id: str,
        collection_id: str | None,
    ) -> dict[str, str | None]:
        docs_tbl = self._t("documents")
        col_tbl = self._t("collections")
        map_tbl = self._t("document_collections")
        p = self._ph

        def _set() -> dict[str, str | None]:
            with self._connect_rw() as conn:
                doc_row = conn.execute(
                    f"SELECT id FROM {docs_tbl} WHERE id = {p} AND user_id = {p}",
                    (document_id, user_id),
                ).fetchone()
                if not doc_row:
                    raise ValueError("Document not found.")
                col_name = ""
                if collection_id:
                    col_row = conn.execute(
                        f"SELECT name FROM {col_tbl} WHERE id = {p} AND user_id = {p}",
                        (collection_id, user_id),
                    ).fetchone()
                    if not col_row:
                        raise ValueError("Collection not found.")
                    col_name = str(col_row[0])
                conn.execute(
                    f"DELETE FROM {map_tbl} WHERE document_id = {p} AND user_id = {p}",
                    (document_id, user_id),
                )
                if collection_id:
                    conn.execute(
                        f"INSERT INTO {map_tbl} (document_id, user_id, collection_id) "
                        f"VALUES ({p}, {p}, {p})",
                        (document_id, user_id, collection_id),
                    )
                return {
                    "document_id": document_id,
                    "collection_id": collection_id,
                    "collection_name": col_name or None,
                }

        return await self._run_db(_set)

    async def create_share_link(
        self,
        user_id: str,
        document_id: str,
        include_summary: bool = True,
        include_chat: bool = True,
        summary_mode: str = "executive",
        expires_hours: int = 168,
    ) -> ShareLinkOut:
        docs_tbl = self._t("documents")
        share_tbl = self._t("share_links")
        p = self._ph
        token = secrets.token_urlsafe(18)
        now_ts = int(time.time())
        expires_at = now_ts + int(expires_hours) * 3600
        now_iso = _utc_now_iso()

        def _insert() -> ShareLinkOut:
            with self._connect_rw() as conn:
                doc_row = conn.execute(
                    f"SELECT id FROM {docs_tbl} WHERE id = {p} AND user_id = {p}",
                    (document_id, user_id),
                ).fetchone()
                if not doc_row:
                    raise ValueError("Document not found.")
                conn.execute(
                    f"INSERT INTO {share_tbl} "
                    f"(token, user_id, document_id, include_summary, include_chat, summary_mode, expires_at, revoked, created_at) "
                    f"VALUES ({p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p})",
                    (
                        token,
                        user_id,
                        document_id,
                        self._bool_val(include_summary),
                        self._bool_val(include_chat),
                        summary_mode,
                        expires_at,
                        self._bool_val(False),
                        now_iso,
                    ),
                )
            return ShareLinkOut(
                token=token,
                document_id=document_id,
                share_url=f"/share/{token}",
                api_url=f"/api/share/{token}",
                include_summary=include_summary,
                include_chat=include_chat,
                summary_mode=summary_mode,
                expires_at=expires_at,
                created_at=now_iso,
            )

        return await self._run_db(_insert)

    async def revoke_share_link(self, user_id: str, document_id: str, token: str) -> bool:
        share_tbl = self._t("share_links")
        p = self._ph

        def _revoke() -> bool:
            with self._connect_rw() as conn:
                cur = conn.execute(
                    f"UPDATE {share_tbl} SET revoked = {p} "
                    f"WHERE token = {p} AND document_id = {p} AND user_id = {p}",
                    (self._bool_val(True), token, document_id, user_id),
                )
                return bool(getattr(cur, "rowcount", 0) > 0)

        return await self._run_db(_revoke)

    async def get_shared_document(self, token: str) -> SharedDocumentView | None:
        share_tbl = self._t("share_links")
        docs_tbl = self._t("documents")
        msgs_tbl = self._t("chat_messages")
        p = self._ph

        def _fetch() -> SharedDocumentView | None:
            now_ts = int(time.time())
            with self._connect_rw() as conn:
                row = conn.execute(
                    f"SELECT user_id, document_id, include_summary, include_chat, summary_mode, expires_at, revoked, created_at "
                    f"FROM {share_tbl} WHERE token = {p}",
                    (token,),
                ).fetchone()
                if not row:
                    return None
                owner_id, doc_id, inc_sum, inc_chat, sum_mode, exp_at, revoked, created_at = row
                if bool(revoked) or int(exp_at or 0) < now_ts:
                    return None
                doc_row = conn.execute(
                    f"SELECT filename, page_count, {self._summaries_col} FROM {docs_tbl} "
                    f"WHERE id = {p} AND user_id = {p}",
                    (str(doc_id), str(owner_id)),
                ).fetchone()
                if not doc_row:
                    return None
                raw_summaries = doc_row[2]
                if isinstance(raw_summaries, str):
                    summaries: dict[str, Any] = json.loads(raw_summaries or "{}")
                else:
                    summaries = dict(raw_summaries or {})
                summary_text = ""
                if bool(inc_sum):
                    summary_text = str(summaries.get(str(sum_mode)) or next(iter(summaries.values()), ""))

                messages: list[ChatMessageOut] = []
                if bool(inc_chat):
                    msg_rows = conn.execute(
                        f"SELECT id, document_id, role, content, {self._chat_sources_col}, created_at "
                        f"FROM {msgs_tbl} WHERE document_id = {p} AND user_id = {p} "
                        f"ORDER BY created_at ASC LIMIT 80",
                        (str(doc_id), str(owner_id)),
                    ).fetchall()
                    for m in msg_rows:
                        raw_src = m[4]
                        src_list = json.loads(raw_src) if isinstance(raw_src, str) else list(raw_src or [])
                        messages.append(
                            ChatMessageOut(
                                id=str(m[0]),
                                document_id=str(m[1]),
                                role="assistant" if str(m[2]) == "assistant" else "user",
                                content=str(m[3]),
                                sources=[SourceCitation(**s) for s in src_list],
                                created_at=str(m[5]),
                            )
                        )
                return SharedDocumentView(
                    token=token,
                    filename=str(doc_row[0]),
                    page_count=int(doc_row[1] or 0),
                    summary_mode=str(sum_mode),
                    summary=summary_text,
                    messages=messages,
                    created_at=str(created_at),
                )

        return await self._run_db(_fetch)

    def _bool_val(self, flag: bool) -> Any:
        return bool(flag) if getattr(self, "_bool_true", "1") == "true" else (1 if flag else 0)
