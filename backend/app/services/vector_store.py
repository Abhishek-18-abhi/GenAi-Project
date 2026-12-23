"""User-scoped pgvector reads and transactional batch writes."""

from uuid import UUID

from sqlalchemy import text

from ..core.database import Repository, db


async def save(
    s: Repository,
    uid: UUID,
    did: UUID,
    pages: list[str],
    parts: list,
    vectors: list,
    start: int = 1,
    position: int = 0,
) -> None:
    await s.execute(
        text("""INSERT INTO document_pages(user_id,document_id,page_number,content)
            VALUES(:uid,:did,:num,:value)"""),
        [
            {"uid": uid, "did": did, "num": n, "value": v}
            for n, v in enumerate(pages, start)
        ],
    )
    if not parts:
        return
    await s.execute(
        text("""INSERT INTO chunks(user_id,document_id,page_start,page_end,position,content,embedding)
        VALUES(:uid,:did,:page,:page,:pos,:value,CAST(:vec AS vector))"""),
        [
            {"uid": uid, "did": did, "page": n, "pos": i, "value": v, "vec": str(vec)}
            for i, ((n, v), vec) in enumerate(
                zip(parts, vectors, strict=True), position
            )
        ],
    )


async def search(
    uid: UUID, did: UUID | None, vector: list, query: str = "", k: int = 24
) -> tuple[list[dict], list[dict]]:
    """Return two independent lists. Every candidate is scoped before the top-k limit."""
    params = {"uid": uid, "did": did, "v": str(vector), "k": k}
    base = """SELECT c.id,c.document_id,d.filename,c.page_start AS page,c.content,
            1-(c.embedding <=> CAST(:v AS vector)) AS score FROM chunks c
            JOIN documents d ON d.id=c.document_id AND d.user_id=c.user_id
            WHERE c.user_id=:uid AND d.status='ready' AND (CAST(:did AS uuid) IS NULL OR c.document_id=:did)"""
    async with db(uid) as s:
        dense = await s.rows(
            base
            + " AND c.embedding IS NOT NULL ORDER BY c.embedding <=> CAST(:v AS vector) LIMIT :k",
            **params,
        )
        if len(dense) < k:
            # HNSW can starve tenants after filtering. Force an exact owner-local scan.
            dense = await s.rows(
                base
                + " AND c.embedding IS NOT NULL ORDER BY (c.embedding <=> CAST(:v AS vector))+0,c.id LIMIT :k",
                **params,
            )
        sparse = []
        if query:
            sparse = await s.rows(
                """WITH terms AS (SELECT websearch_to_tsquery('english',:q) AS value) """
                + base
                + """ AND to_tsvector('english',c.content) @@ (SELECT value FROM terms)
                ORDER BY ts_rank_cd(to_tsvector('english',c.content),(SELECT value FROM terms),32) DESC,c.id LIMIT :k""",
                **params,
                q=query,
            )
        return dense, sparse


async def overview(uid: UUID, did: UUID) -> list[dict]:
    """Sample the selected document in reading order without a similarity cutoff."""
    async with db(uid) as s:
        return await s.rows(
            """WITH samples AS (
                SELECT c.id,c.position,ntile(5) OVER (ORDER BY c.position) AS section
                FROM chunks c JOIN documents d ON d.id=c.document_id AND d.user_id=c.user_id
                WHERE c.user_id=:uid AND c.document_id=:did AND d.status='ready'
            ), chosen AS (
                SELECT DISTINCT ON (section) id FROM samples ORDER BY section,position
            )
            SELECT c.id,c.document_id,d.filename,c.page_start AS page,c.content
            FROM chosen JOIN chunks c ON c.id=chosen.id
            JOIN documents d ON d.id=c.document_id AND d.user_id=c.user_id
            WHERE c.user_id=:uid AND c.document_id=:did ORDER BY c.position""",
            uid=uid,
            did=did,
        )
