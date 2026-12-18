"""Document metadata, PDF file binary persistence, and summary cache repositories."""

import json
import logging
from pathlib import Path
from typing import Any
import uuid

from app.models import DocumentInfo, TextChunk
from app.services.repositories.base import _DialectMixin, _utc_now_iso

logger = logging.getLogger(__name__)


class _SharedDocumentsReadMixin(_DialectMixin):
    """Shared document queries across SQLite and Postgres."""

    _summaries_col: str = "summaries_json"

    @staticmethod
    def _row_to_document(row: Any) -> DocumentInfo:
        row_dict = dict(row) if not isinstance(row, dict) else row
        created = row_dict.get("created_at")
        if created is not None and hasattr(created, "isoformat"):
            created_iso = str(created.isoformat())
        else:
            created_iso = str(created or _utc_now_iso())
        raw_summaries = (
            row_dict.get("summaries")
            if "summaries" in row_dict
            else row_dict.get("summaries_json")
        ) or {}
        if isinstance(raw_summaries, str):
            raw_summaries = json.loads(raw_summaries)
        return DocumentInfo(
            id=str(row_dict["id"]),
            user_id=str(row_dict["user_id"]),
            filename=str(row_dict["filename"]),
            file_size_bytes=int(row_dict.get("file_size_bytes", 0)),
            page_count=int(row_dict.get("page_count", 0)),
            chunk_count=int(row_dict.get("chunk_count", 0)),
            file_hash=str(row_dict.get("file_hash", "")),
            summaries=raw_summaries,
            created_at=created_iso,
        )

    async def list_documents(self, user_id: str) -> list[DocumentInfo]:
        ph = self._ph
        docs_tbl = self._t("documents")
        sum_col = self._summaries_col

        def _query() -> list[dict]:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect() as conn:  # type: ignore[attr-defined]
                return list(
                    conn.execute(
                        f"""
                        SELECT id, user_id, filename, file_size_bytes, page_count,
                               chunk_count, file_hash, {sum_col}, created_at
                        FROM {docs_tbl}
                        WHERE user_id = {ph}
                        ORDER BY created_at DESC
                        """,
                        (user_id,),
                    ).fetchall()
                )

        rows = await self._run_db(_query)
        return [self._row_to_document(r) for r in rows]

    async def get_document(self, user_id: str, document_id: str) -> DocumentInfo | None:
        ph = self._ph
        docs_tbl = self._t("documents")
        sum_col = self._summaries_col

        def _query() -> Any:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect() as conn:  # type: ignore[attr-defined]
                return conn.execute(
                    f"""
                    SELECT id, user_id, filename, file_size_bytes, page_count,
                           chunk_count, file_hash, {sum_col}, created_at
                    FROM {docs_tbl}
                    WHERE id = {ph} AND user_id = {ph}
                    """,
                    (document_id, user_id),
                ).fetchone()

        row = await self._run_db(_query)
        return self._row_to_document(row) if row else None

    async def save_summary(
        self, user_id: str, document_id: str, mode: str, content: str
    ) -> None:
        ph = self._ph
        docs_tbl = self._t("documents")
        sum_col = self._summaries_col
        json_cast = "::jsonb" if self._tbl_prefix else ""

        def _update() -> None:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect_rw() as conn:
                row = conn.execute(
                    f"SELECT {sum_col} FROM {docs_tbl} WHERE id = {ph} AND user_id = {ph}",
                    (document_id, user_id),
                ).fetchone()
                if not row:
                    return
                raw = row[sum_col] or {}
                summaries = json.loads(raw) if isinstance(raw, str) else dict(raw)
                summaries[mode] = content
                conn.execute(
                    f"UPDATE {docs_tbl} SET {sum_col} = {ph}{json_cast} WHERE id = {ph} AND user_id = {ph}",
                    (json.dumps(summaries), document_id, user_id),
                )

        await self._run_db(_update)


class SQLiteDocumentsRepoMixin(_SharedDocumentsReadMixin):
    """Filesystem + SQLite document persistence (executed asynchronously off event loop)."""

    uploads_dir: Path
    _summaries_col = "summaries_json"

    async def save_document(
        self,
        user_id: str,
        filename: str,
        file_bytes: bytes,
        file_hash: str,
        page_count: int,
        chunks: list[TextChunk],
        document_id: str | None = None,
    ) -> DocumentInfo:
        doc_id = document_id or str(uuid.uuid4())
        created_at = _utc_now_iso()

        def _persist() -> Any:
            user_dir = self.uploads_dir / user_id
            user_dir.mkdir(parents=True, exist_ok=True)
            pdf_path = user_dir / f"{doc_id}.pdf"
            pdf_path.write_bytes(file_bytes)

            with self._connect() as conn:  # type: ignore[attr-defined]
                conn.execute(
                    """
                    INSERT INTO documents (
                        id, user_id, filename, file_size_bytes, page_count,
                        chunk_count, file_hash, storage_path, summaries_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}', ?)
                    """,
                    (
                        doc_id,
                        user_id,
                        filename,
                        len(file_bytes),
                        page_count,
                        len(chunks),
                        file_hash,
                        str(pdf_path),
                        created_at,
                    ),
                )
                conn.executemany(
                    """
                    INSERT INTO document_chunks (
                        id, document_id, user_id, page_number, chunk_index,
                        content, embedding_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            str(uuid.uuid4()),
                            doc_id,
                            user_id,
                            chunk.page_number,
                            chunk.chunk_index,
                            chunk.content,
                            json.dumps(chunk.embedding),
                            created_at,
                        )
                        for chunk in chunks
                    ],
                )
                row = conn.execute(
                    "SELECT * FROM documents WHERE id = ? AND user_id = ?",
                    (doc_id, user_id),
                ).fetchone()
            assert row is not None
            return row

        row = await self._run_db(_persist)
        return self._row_to_document(row)

    async def get_document_file(self, user_id: str, document_id: str) -> tuple[str, bytes] | None:
        def _fetch() -> tuple[str, bytes] | None:
            with self._connect() as conn:  # type: ignore[attr-defined]
                row = conn.execute(
                    "SELECT filename, storage_path FROM documents WHERE id = ? AND user_id = ?",
                    (document_id, user_id),
                ).fetchone()
            if not row:
                return None
            path = Path(row["storage_path"])
            if not path.exists():
                return None
            return str(row["filename"]), path.read_bytes()

        return await self._run_db(_fetch)

    async def delete_document(self, user_id: str, document_id: str) -> bool:
        def _delete() -> bool:
            with self._connect() as conn:  # type: ignore[attr-defined]
                row = conn.execute(
                    "SELECT storage_path FROM documents WHERE id = ? AND user_id = ?",
                    (document_id, user_id),
                ).fetchone()
                if not row:
                    return False
                storage_path = Path(row["storage_path"])
                conn.execute(
                    "DELETE FROM document_collections WHERE document_id = ? AND user_id = ?",
                    (document_id, user_id),
                )
                conn.execute(
                    "DELETE FROM answer_feedback WHERE document_id = ? AND user_id = ?",
                    (document_id, user_id),
                )
                conn.execute(
                    "DELETE FROM share_links WHERE document_id = ? AND user_id = ?",
                    (document_id, user_id),
                )
                conn.execute(
                    "DELETE FROM documents WHERE id = ? AND user_id = ?",
                    (document_id, user_id),
                )
            if storage_path.exists():
                storage_path.unlink(missing_ok=True)
            return True

        return await self._run_db(_delete)


class PgDocumentsRepoMixin(_SharedDocumentsReadMixin):
    """Neon Lakebase Postgres + optional S3 Object Storage document persistence."""

    _s3_client: Any
    _summaries_col = "summaries"

    @staticmethod
    def _vector_literal(values: list[float]) -> str:
        return "[" + ",".join(f"{v:.8f}" for v in values) + "]"

    async def save_document(
        self,
        user_id: str,
        filename: str,
        file_bytes: bytes,
        file_hash: str,
        page_count: int,
        chunks: list[TextChunk],
        document_id: str | None = None,
    ) -> DocumentInfo:
        doc_id = document_id or str(uuid.uuid4())
        storage_key = f"{user_id}/{doc_id}.pdf"

        def _persist() -> dict:
            self.ensure_schema()  # type: ignore[attr-defined]
            stored_pdf_bytes: bytes | None = file_bytes
            if self._s3_client is not None:
                try:
                    self._s3_client.put_object(
                        Bucket=self.settings.neon_storage_bucket,
                        Key=storage_key,
                        Body=file_bytes,
                        ContentType="application/pdf",
                    )
                    stored_pdf_bytes = None
                except Exception as exc:
                    logger.warning("Neon Object Storage upload failed, falling back to Postgres: %s", exc)
                    stored_pdf_bytes = file_bytes

            with self._connect(tx=True) as conn:  # type: ignore[attr-defined]
                row = conn.execute(
                    """
                    INSERT INTO public.documents (
                        id, user_id, filename, file_size_bytes, page_count,
                        chunk_count, file_hash, storage_key, pdf_data, summaries
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, '{}'::jsonb)
                    RETURNING id, user_id, filename, file_size_bytes, page_count,
                              chunk_count, file_hash, summaries, created_at
                    """,
                    (
                        doc_id,
                        user_id,
                        filename,
                        len(file_bytes),
                        page_count,
                        len(chunks),
                        file_hash,
                        storage_key,
                        stored_pdf_bytes,
                    ),
                ).fetchone()

                batch_size = 40
                for start in range(0, len(chunks), batch_size):
                    batch = chunks[start : start + batch_size]
                    placeholders = ", ".join("(%s, %s, %s, %s, %s, %s::vector(768))" for _ in batch)
                    params: list[Any] = []
                    for ch in batch:
                        params.extend(
                            [
                                doc_id,
                                user_id,
                                ch.page_number,
                                ch.chunk_index,
                                ch.content,
                                self._vector_literal(ch.embedding),
                            ]
                        )
                    conn.execute(
                        f"""
                        INSERT INTO public.document_chunks (
                            document_id, user_id, page_number, chunk_index, content, embedding
                        ) VALUES {placeholders}
                        """,
                        tuple(params),
                    )
            assert row is not None
            return row

        row = await self._run_db(_persist)
        return self._row_to_document(row)

    async def get_document_file(self, user_id: str, document_id: str) -> tuple[str, bytes] | None:
        def _fetch() -> tuple[str, bytes] | None:
            self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect() as conn:  # type: ignore[attr-defined]
                row = conn.execute(
                    "SELECT filename, storage_key, pdf_data FROM public.documents WHERE id = %s AND user_id = %s",
                    (document_id, user_id),
                ).fetchone()
            if not row:
                return None
            if row["pdf_data"] is not None:
                return str(row["filename"]), bytes(row["pdf_data"])
            if self._s3_client is not None and row["storage_key"]:
                obj = self._s3_client.get_object(
                    Bucket=self.settings.neon_storage_bucket,
                    Key=row["storage_key"],
                )
                return str(row["filename"]), obj["Body"].read()
            return None

        return await self._run_db(_fetch)

    async def delete_document(self, user_id: str, document_id: str) -> bool:
        def _delete() -> bool:
            self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect() as conn:  # type: ignore[attr-defined]
                row = conn.execute(
                    "DELETE FROM public.documents WHERE id = %s AND user_id = %s RETURNING storage_key",
                    (document_id, user_id),
                ).fetchone()
            if not row:
                return False
            if self._s3_client is not None and row.get("storage_key"):
                try:
                    self._s3_client.delete_object(
                        Bucket=self.settings.neon_storage_bucket,
                        Key=row["storage_key"],
                    )
                except Exception as exc:
                    logger.warning("Failed deleting S3 object %s: %s", row["storage_key"], exc)
            return True

        return await self._run_db(_delete)
