"""Chunk retrieval, hybrid RRF search, and file-hash embedding cache repositories."""

import json

from app.models import SourceCitation
from app.services.repositories.base import _DialectMixin, _utc_now_iso
from app.services.retrieval import hybrid_rank_chunks


class _SharedChunksBaseMixin(_DialectMixin):
    """Shared document chunk retrieval and embedding-cache read/write logic."""

    async def get_document_chunks(self, user_id: str, document_id: str) -> list[dict]:
        ph = self._ph
        chunks_tbl = self._t("document_chunks")
        docs_tbl = self._t("documents")
        id_cast = "::text" if self._tbl_prefix else ""

        def _query() -> list[dict]:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect() as conn:  # type: ignore[attr-defined]
                rows = conn.execute(
                    f"""
                    SELECT c.id{id_cast} AS id, c.document_id{id_cast} AS document_id, d.filename,
                           c.page_number, c.chunk_index, c.content
                    FROM {chunks_tbl} c
                    JOIN {docs_tbl} d ON d.id = c.document_id
                    WHERE c.user_id = {ph} AND c.document_id = {ph}
                    ORDER BY c.chunk_index ASC
                    """,
                    (user_id, document_id),
                ).fetchall()
            return [dict(row) for row in rows]

        return await self._run_db(_query)

    async def get_neighbor_chunks(
        self,
        user_id: str,
        targets: list[tuple[str, int]],
        window: int = 1,
    ) -> dict[tuple[str, int], list[dict]]:
        if not targets or window <= 0:
            return {}
        ph = self._ph
        chunks_tbl = self._t("document_chunks")
        wanted_by_doc: dict[str, set[int]] = {}
        for doc_id, idx in targets:
            s = wanted_by_doc.setdefault(doc_id, set())
            for off in range(-window, window + 1):
                if idx + off >= 0:
                    s.add(idx + off)

        def _query() -> dict[tuple[str, int], list[dict]]:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            by_key: dict[tuple[str, int], dict] = {}
            with self._connect() as conn:  # type: ignore[attr-defined]
                for doc_id, indices in wanted_by_doc.items():
                    idx_list = sorted(indices)
                    if not idx_list:
                        continue
                    in_clause = ", ".join(ph for _ in idx_list)
                    rows = conn.execute(
                        f"""
                        SELECT chunk_index, page_number, content
                        FROM {chunks_tbl}
                        WHERE user_id = {ph} AND document_id = {ph}
                          AND chunk_index IN ({in_clause})
                        ORDER BY chunk_index ASC
                        """,
                        (user_id, doc_id, *idx_list),
                    ).fetchall()
                    for r in rows:
                        by_key[(doc_id, int(r["chunk_index"]))] = {
                            "chunk_index": int(r["chunk_index"]),
                            "page_number": int(r["page_number"]),
                            "content": str(r["content"]),
                        }

            result: dict[tuple[str, int], list[dict]] = {}
            for doc_id, idx in targets:
                bundle: list[dict] = []
                for off in range(-window, window + 1):
                    item = by_key.get((doc_id, idx + off))
                    if item is not None:
                        bundle.append(item)
                result[(doc_id, idx)] = bundle
            return result

        return await self._run_db(_query)

    async def get_cached_embeddings(
        self, file_hash: str, model_name: str, chunk_size: int, chunk_overlap: int
    ) -> list[dict] | None:
        ph = self._ph
        cache_tbl = self._t("embedding_cache")

        def _fetch() -> list[dict] | None:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect() as conn:  # type: ignore[attr-defined]
                row = conn.execute(
                    f"""
                    SELECT chunks_json FROM {cache_tbl}
                    WHERE file_hash = {ph} AND model_name = {ph}
                      AND chunk_size = {ph} AND chunk_overlap = {ph}
                    """,
                    (file_hash, model_name, chunk_size, chunk_overlap),
                ).fetchone()
            if not row:
                return None
            raw = row["chunks_json"]
            parsed = json.loads(raw) if isinstance(raw, str) else raw
            return parsed if isinstance(parsed, list) else None

        return await self._run_db(_fetch)

    async def save_cached_embeddings(
        self,
        file_hash: str,
        model_name: str,
        chunk_size: int,
        chunk_overlap: int,
        chunks_payload: list[dict],
    ) -> None:
        ph = self._ph
        cache_tbl = self._t("embedding_cache")
        json_cast = "::jsonb" if self._tbl_prefix else ""

        def _upsert() -> None:
            if hasattr(self, "ensure_schema"):
                self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect_rw() as conn:
                conn.execute(
                    f"""
                    INSERT INTO {cache_tbl} (
                        file_hash, model_name, chunk_size, chunk_overlap, chunks_json, created_at
                    ) VALUES ({ph}, {ph}, {ph}, {ph}, {ph}{json_cast}, {ph})
                    ON CONFLICT (file_hash, model_name, chunk_size, chunk_overlap) DO UPDATE SET
                        chunks_json = EXCLUDED.chunks_json,
                        created_at = EXCLUDED.created_at
                    """,
                    (
                        file_hash,
                        model_name,
                        chunk_size,
                        chunk_overlap,
                        json.dumps(chunks_payload),
                        _utc_now_iso(),
                    ),
                )

        await self._run_db(_upsert)


class SQLiteChunksRepoMixin(_SharedChunksBaseMixin):
    """SQLite hybrid vector + Okapi BM25 RRF search off the event loop."""

    async def search_chunks_hybrid(
        self,
        user_id: str,
        query: str,
        query_embedding: list[float],
        document_id: str | None = None,
        top_k: int = 5,
    ) -> list[SourceCitation]:
        def _search() -> list[SourceCitation]:
            sql = """
                SELECT c.id, c.document_id, d.filename, c.page_number,
                       c.chunk_index, c.content, c.embedding_json
                FROM document_chunks c
                JOIN documents d ON d.id = c.document_id
                WHERE c.user_id = ?
            """
            params: list[str] = [user_id]
            if document_id is not None:
                sql += " AND c.document_id = ?"
                params.append(document_id)

            with self._connect() as conn:  # type: ignore[attr-defined]
                rows = conn.execute(sql, params).fetchall()

            candidates = [
                {
                    "id": row["id"],
                    "document_id": row["document_id"],
                    "filename": row["filename"],
                    "page_number": row["page_number"],
                    "chunk_index": row["chunk_index"],
                    "content": row["content"],
                    "embedding": json.loads(row["embedding_json"] or "[]"),
                }
                for row in rows
            ]
            return hybrid_rank_chunks(query, query_embedding, candidates, top_k=top_k)

        return await self._run_db(_search)


class PgChunksRepoMixin(_SharedChunksBaseMixin):
    """Postgres pgvector + GIN tsvector RRF RPC search."""

    @staticmethod
    def _vector_literal(values: list[float]) -> str:
        return "[" + ",".join(f"{v:.8f}" for v in values) + "]"

    async def search_chunks_hybrid(
        self,
        user_id: str,
        query: str,
        query_embedding: list[float],
        document_id: str | None = None,
        top_k: int = 5,
    ) -> list[SourceCitation]:
        vec_lit = self._vector_literal(query_embedding)

        def _search() -> list[dict]:
            self.ensure_schema()  # type: ignore[attr-defined]
            with self._connect() as conn:  # type: ignore[attr-defined]
                return conn.execute(
                    """
                    SELECT m.id::text, m.document_id::text, d.filename,
                           m.page_number, m.chunk_index, m.content,
                           m.semantic_score, m.keyword_score, m.hybrid_score
                    FROM public.match_chunks_hybrid(%s, %s::vector(768), %s, %s, %s, 60) m
                    JOIN public.documents d ON d.id = m.document_id
                    ORDER BY m.hybrid_score DESC
                    """,
                    (query, vec_lit, user_id, document_id, top_k),
                ).fetchall()

        rows = await self._run_db(_search)
        results: list[SourceCitation] = []
        for row in rows:
            content = row["content"]
            snippet = content if len(content) <= 320 else f"{content[:317].rstrip()}..."
            results.append(
                SourceCitation(
                    chunk_id=str(row["id"]),
                    document_id=str(row["document_id"]),
                    filename=row["filename"],
                    page_number=int(row["page_number"]),
                    chunk_index=int(row["chunk_index"]),
                    snippet=snippet,
                    full_text=content,
                    semantic_score=round(float(row["semantic_score"]), 4),
                    keyword_score=round(float(row["keyword_score"]), 4),
                    hybrid_score=round(float(row["hybrid_score"]), 6),
                )
            )
        return results
