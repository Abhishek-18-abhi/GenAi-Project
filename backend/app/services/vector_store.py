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


async def search(uid: UUID, did: UUID | None, vector: list, k: int = 5) -> list[dict]:
    """Exact fallback prevents filtered HNSW scans starving smaller tenants."""
    async with db() as s:
        sql = """SELECT d.filename,c.page_start AS page,c.content,
            1-(c.embedding <=> CAST(:v AS vector)) AS score FROM chunks c
            JOIN documents d ON d.id=c.document_id AND d.user_id=c.user_id
            WHERE c.user_id=:uid AND d.status='ready' AND (CAST(:did AS uuid) IS NULL OR c.document_id=:did)
            ORDER BY c.embedding <=> CAST(:v AS vector) LIMIT :k"""
        params = {"uid": uid, "did": did, "v": str(vector), "k": k}
        rows = await s.rows(sql, **params)
        if len(rows) < k:
            rows = await s.rows(
                sql.replace(
                    "ORDER BY c.embedding <=> CAST(:v AS vector)",
                    "ORDER BY (c.embedding <=> CAST(:v AS vector)) + 0",
                ),
                **params,
            )
        return rows
