"""Daily usage quotas, rate limits, login lockout, and background ingestion jobs."""

import json
import logging
from pathlib import Path
import time
from typing import Any, Literal

from app.models import DocumentInfo, IngestJobStatus, UsageStats
from app.services.repositories.base import _DialectMixin, _today_str, _utc_now_iso

logger = logging.getLogger(__name__)


class SharedUsageSecurityRepoMixin(_DialectMixin):
    """Shared usage metering, DB rate limits, login lockouts, and ingest job state."""

    async def get_usage(self, user_id: str) -> UsageStats:
        today = _today_str()
        ph = self._ph
        tbl = self._t("daily_usage")

        def _query() -> Any:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect() as conn:  # type: ignore[attr-defined]
                return conn.execute(
                    f"SELECT uploads_count, queries_count FROM {tbl} WHERE user_id = {ph} AND usage_date = {ph}",
                    (user_id, today),
                ).fetchone()

        row = await self._run_db(_query)
        return UsageStats(
            date=today,
            uploads_used=int(row["uploads_count"]) if row else 0,
            uploads_limit=self.settings.free_daily_upload_limit,
            queries_used=int(row["queries_count"]) if row else 0,
            queries_limit=self.settings.free_daily_query_limit,
        )

    async def increment_usage(
        self, user_id: str, kind: Literal["upload", "query"]
    ) -> UsageStats:
        today = _today_str()
        col = "uploads_count" if kind == "upload" else "queries_count"
        ph = self._ph
        tbl = self._t("daily_usage")

        def _upsert() -> None:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect_rw() as conn:
                conn.execute(
                    f"""
                    INSERT INTO {tbl} (user_id, usage_date, uploads_count, queries_count)
                    VALUES ({ph}, {ph}, 0, 0)
                    ON CONFLICT (user_id, usage_date) DO NOTHING
                    """,
                    (user_id, today),
                )
                conn.execute(
                    f"UPDATE {tbl} SET {col} = {col} + 1 WHERE user_id = {ph} AND usage_date = {ph}",
                    (user_id, today),
                )

        await self._run_db(_upsert)
        return await self.get_usage(user_id)

    async def check_rate_limit(
        self, bucket_key: str, limit: int, window_seconds: int
    ) -> tuple[bool, int]:
        ph = self._ph
        tbl = self._t("rate_limits")

        def _check() -> tuple[bool, int]:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            now = int(time.time())
            with self._connect_rw() as conn:
                if not self._tbl_prefix:
                    conn.execute("BEGIN IMMEDIATE")
                    row = conn.execute(
                        f"SELECT window_start, count FROM {tbl} WHERE bucket_key = {ph}",
                        (bucket_key,),
                    ).fetchone()
                    if not row or (now - int(row["window_start"])) >= window_seconds:
                        conn.execute(
                            f"""
                            INSERT INTO {tbl} (bucket_key, window_start, count)
                            VALUES ({ph}, {ph}, 1)
                            ON CONFLICT(bucket_key) DO UPDATE SET
                                window_start = excluded.window_start,
                                count = 1
                            """,
                            (bucket_key, now),
                        )
                        return True, 0
                    count = int(row["count"]) + 1
                    retry_after = max(1, window_seconds - (now - int(row["window_start"])))
                    if count > limit:
                        return False, retry_after
                    conn.execute(
                        f"UPDATE {tbl} SET count = {ph} WHERE bucket_key = {ph}",
                        (count, bucket_key),
                    )
                    return True, 0

                conn.execute(
                    f"""
                    INSERT INTO {tbl} (bucket_key, window_start, count)
                    VALUES ({ph}, {ph}, 1)
                    ON CONFLICT (bucket_key) DO UPDATE SET
                        window_start = CASE
                            WHEN ({ph} - {tbl}.window_start) >= {ph} THEN {ph}
                            ELSE {tbl}.window_start
                        END,
                        count = CASE
                            WHEN ({ph} - {tbl}.window_start) >= {ph} THEN 1
                            ELSE {tbl}.count + 1
                        END
                    """,
                    (bucket_key, now, now, window_seconds, now, now, window_seconds),
                )
                row = conn.execute(
                    f"SELECT window_start, count FROM {tbl} WHERE bucket_key = {ph}",
                    (bucket_key,),
                ).fetchone()
            if not row:
                return True, 0
            retry_after = max(1, window_seconds - (now - int(row["window_start"])))
            return int(row["count"]) <= limit, (0 if int(row["count"]) <= limit else retry_after)

        return await self._run_db(_check)

    async def check_login_lockout(self, email: str) -> int:
        ph = self._ph
        tbl = self._t("login_attempts")
        norm = email.strip().lower()

        def _check() -> int:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            now = int(time.time())
            with self._connect() as conn:  # type: ignore[attr-defined]
                row = conn.execute(
                    f"SELECT locked_until FROM {tbl} WHERE email_key = {ph}",
                    (norm,),
                ).fetchone()
            if row and int(row["locked_until"]) > now:
                return int(row["locked_until"]) - now
            return 0

        return await self._run_db(_check)

    async def record_login_failure(
        self, email: str, max_failures: int = 5, lockout_seconds: int = 900
    ) -> int:
        ph = self._ph
        tbl = self._t("login_attempts")
        norm = email.strip().lower()

        def _record() -> int:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            now = int(time.time())
            with self._connect_rw() as conn:
                row = conn.execute(
                    f"SELECT failed_count, updated_at FROM {tbl} WHERE email_key = {ph}",
                    (norm,),
                ).fetchone()
                fails = (
                    int(row["failed_count"])
                    if row and (now - int(row["updated_at"])) <= lockout_seconds
                    else 0
                )
                fails += 1
                locked_until = (now + lockout_seconds) if fails >= max_failures else 0
                conn.execute(
                    f"""
                    INSERT INTO {tbl} (email_key, failed_count, locked_until, updated_at)
                    VALUES ({ph}, {ph}, {ph}, {ph})
                    ON CONFLICT (email_key) DO UPDATE SET
                        failed_count = EXCLUDED.failed_count,
                        locked_until = EXCLUDED.locked_until,
                        updated_at = EXCLUDED.updated_at
                    """,
                    (norm, fails, locked_until, now),
                )
            return lockout_seconds if locked_until > now else 0

        return await self._run_db(_record)

    async def clear_login_failures(self, email: str) -> None:
        ph = self._ph
        tbl = self._t("login_attempts")
        norm = email.strip().lower()

        def _clear() -> None:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect_rw() as conn:
                conn.execute(f"DELETE FROM {tbl} WHERE email_key = {ph}", (norm,))

        await self._run_db(_clear)

    async def create_ingest_job(self, user_id: str, job_id: str, filename: str) -> IngestJobStatus:
        ph = self._ph
        tbl = self._t("ingest_jobs")
        now_iso = _utc_now_iso()
        cache_false: Any = False if self._tbl_prefix else 0

        def _insert() -> IngestJobStatus:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect_rw() as conn:
                conn.execute(
                    f"""
                    INSERT INTO {tbl} (
                        job_id, user_id, filename, status, progress_pct, message,
                        cache_hit, document_json, error, created_at, updated_at
                    ) VALUES ({ph}, {ph}, {ph}, 'queued', 5, 'Queued for processing...', {ph}, NULL, '', {ph}, {ph})
                    """,
                    (job_id, user_id, filename, cache_false, now_iso, now_iso),
                )
            return IngestJobStatus(
                job_id=job_id,
                status="queued",
                progress_pct=5,
                message="Queued for processing...",
                filename=filename,
                cache_hit=False,
                created_at=now_iso,
                updated_at=now_iso,
            )

        return await self._run_db(_insert)

    async def update_ingest_job(
        self,
        user_id: str,
        job_id: str,
        *,
        status: Literal[
            "queued", "extracting", "chunking", "embedding", "saving", "completed", "failed"
        ],
        progress_pct: int,
        message: str,
        cache_hit: bool = False,
        document: DocumentInfo | None = None,
        error: str = "",
    ) -> None:
        ph = self._ph
        tbl = self._t("ingest_jobs")
        json_cast = "::jsonb" if self._tbl_prefix else ""
        doc_payload = document.model_dump_json() if document is not None else None
        cache_val: Any = bool(cache_hit) if self._tbl_prefix else (1 if cache_hit else 0)
        now_iso = _utc_now_iso()

        def _update() -> None:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect_rw() as conn:
                conn.execute(
                    f"""
                    UPDATE {tbl}
                    SET status = {ph},
                        progress_pct = {ph},
                        message = {ph},
                        cache_hit = {ph},
                        document_json = {ph}{json_cast},
                        error = {ph},
                        updated_at = {ph}
                    WHERE job_id = {ph} AND user_id = {ph}
                    """,
                    (
                        status,
                        progress_pct,
                        message,
                        cache_val,
                        doc_payload,
                        error,
                        now_iso,
                        job_id,
                        user_id,
                    ),
                )

        await self._run_db(_update)

    async def get_ingest_job(self, user_id: str, job_id: str) -> IngestJobStatus | None:
        ph = self._ph
        tbl = self._t("ingest_jobs")

        def _query() -> IngestJobStatus | None:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect() as conn:  # type: ignore[attr-defined]
                row = conn.execute(
                    f"SELECT * FROM {tbl} WHERE job_id = {ph} AND user_id = {ph}",
                    (job_id, user_id),
                ).fetchone()
            if not row:
                return None
            raw_doc = row["document_json"]
            doc_obj: DocumentInfo | None = None
            if raw_doc:
                parsed = json.loads(raw_doc) if isinstance(raw_doc, str) else raw_doc
                if isinstance(parsed, dict):
                    doc_obj = DocumentInfo(**parsed)
            c_at = row["created_at"]
            u_at = row["updated_at"]
            return IngestJobStatus(
                job_id=str(row["job_id"]),
                status=row["status"],
                progress_pct=int(row["progress_pct"] or 0),
                message=str(row["message"] or ""),
                filename=str(row["filename"] or ""),
                cache_hit=bool(row["cache_hit"]),
                document=doc_obj,
                error=str(row["error"] or ""),
                created_at=c_at.isoformat() if hasattr(c_at, "isoformat") else str(c_at),
                updated_at=u_at.isoformat() if hasattr(u_at, "isoformat") else str(u_at),
            )

        return await self._run_db(_query)


class SQLiteAccountDeleteMixin(_DialectMixin):
    """Local SQLite account + PDF file removal."""

    async def delete_user_account(self, user_id: str) -> int:
        def _delete() -> int:
            with self._connect() as conn:  # type: ignore[attr-defined]
                docs = conn.execute(
                    "SELECT id, storage_path FROM documents WHERE user_id = ?",
                    (user_id,),
                ).fetchall()
                user_row = conn.execute(
                    "SELECT email FROM local_users WHERE id = ?",
                    (user_id,),
                ).fetchone()
                conn.execute("DELETE FROM documents WHERE user_id = ?", (user_id,))
                conn.execute("DELETE FROM daily_usage WHERE user_id = ?", (user_id,))
                conn.execute("DELETE FROM ingest_jobs WHERE user_id = ?", (user_id,))
                conn.execute("DELETE FROM local_users WHERE id = ?", (user_id,))
                if user_row and user_row["email"]:
                    conn.execute(
                        "DELETE FROM verification_challenges WHERE email = ?",
                        (user_row["email"],),
                    )
            for doc in docs:
                if doc["storage_path"]:
                    try:
                        Path(doc["storage_path"]).unlink(missing_ok=True)
                    except OSError:
                        pass
            return len(docs)

        return await self._run_db(_delete)


class PgAccountDeleteMixin(_DialectMixin):
    """Neon Postgres + S3 account deletion and fused snapshot query."""

    _s3_client: Any

    async def get_workspace_snapshot(self, user_id: str) -> tuple[UsageStats, list[DocumentInfo]]:
        today = _today_str()

        def _query() -> dict | None:
            self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect() as conn:  # type: ignore[attr-defined]
                return conn.execute(
                    """
                    SELECT
                        COALESCE(
                            (
                                SELECT json_build_object(
                                    'uploads_count', uploads_count,
                                    'queries_count', queries_count
                                )
                                FROM public.daily_usage
                                WHERE user_id = %s AND usage_date = %s
                            ),
                            '{"uploads_count": 0, "queries_count": 0}'::json
                        ) AS usage_json,
                        COALESCE(
                            (
                                SELECT json_agg(doc_row)
                                FROM (
                                    SELECT d.id::text AS id, d.user_id, d.filename, d.file_size_bytes, d.page_count,
                                           d.chunk_count, d.file_hash, d.summaries, d.created_at,
                                           dc.collection_id AS collection_id,
                                           COALESCE(c.name, '') AS collection_name
                                    FROM public.documents d
                                    LEFT JOIN public.document_collections dc ON dc.document_id = d.id AND dc.user_id = d.user_id
                                    LEFT JOIN public.collections c ON c.id = dc.collection_id AND c.user_id = d.user_id
                                    WHERE d.user_id = %s
                                    ORDER BY d.created_at DESC
                                ) doc_row
                            ),
                            '[]'::json
                        ) AS docs_json
                    """,
                    (user_id, today, user_id),
                ).fetchone()

        row = await self._run_db(_query)
        usage_raw = (row or {}).get("usage_json") or {}
        if isinstance(usage_raw, str):
            usage_raw = json.loads(usage_raw)
        docs_raw = (row or {}).get("docs_json") or []
        if isinstance(docs_raw, str):
            docs_raw = json.loads(docs_raw)
        usage = UsageStats(
            date=today,
            uploads_used=int(usage_raw.get("uploads_count", 0)),
            uploads_limit=self.settings.free_daily_upload_limit,
            queries_used=int(usage_raw.get("queries_count", 0)),
            queries_limit=self.settings.free_daily_query_limit,
        )
        docs = []
        for r in docs_raw:
            doc = self._row_to_document(r)  # type: ignore[attr-defined]
            doc.collection_id = r.get("collection_id")
            doc.collection_name = str(r.get("collection_name") or "")
            docs.append(doc)
        return usage, docs

    async def delete_user_account(self, user_id: str) -> int:
        def _delete() -> int:
            self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect(tx=True) as conn:  # type: ignore[attr-defined]
                docs = conn.execute(
                    "SELECT id, storage_key FROM public.documents WHERE user_id = %s",
                    (user_id,),
                ).fetchall()
                user_row = conn.execute(
                    "SELECT email FROM public.app_users WHERE id = %s",
                    (user_id,),
                ).fetchone()
                conn.execute("DELETE FROM public.documents WHERE user_id = %s", (user_id,))
                conn.execute("DELETE FROM public.daily_usage WHERE user_id = %s", (user_id,))
                conn.execute("DELETE FROM public.ingest_jobs WHERE user_id = %s", (user_id,))
                conn.execute("DELETE FROM public.app_users WHERE id = %s", (user_id,))
                if user_row and user_row.get("email"):
                    conn.execute(
                        "DELETE FROM public.verification_challenges WHERE email = %s",
                        (user_row["email"],),
                    )
            with self._connect() as auth_conn:  # type: ignore[attr-defined]
                for neon_auth_sql in (
                    'DELETE FROM neon_auth.session WHERE "userId" = %s',
                    'DELETE FROM neon_auth.account WHERE "userId" = %s',
                    'DELETE FROM neon_auth."user" WHERE id = %s',
                ):
                    try:
                        auth_conn.execute(neon_auth_sql, (user_id,))
                    except Exception as exc:
                        logger.debug("Neon Auth cleanup step skipped: %s", exc)

            if self._s3_client is not None:
                for doc in docs:
                    key = doc.get("storage_key")
                    if key:
                        try:
                            self._s3_client.delete_object(
                                Bucket=self.settings.neon_storage_bucket,
                                Key=key,
                            )
                        except Exception as exc:
                            logger.warning("Failed deleting S3 object %s during account cleanup: %s", key, exc)
            return len(docs)

        return await self._run_db(_delete)
