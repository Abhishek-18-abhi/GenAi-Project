"""Evaluate current or archived application code. No public tables are written."""

import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

from app.core.config import settings
from app.core.database import db, engine
from app.llm import local
from app.llm.base import Usage
from app.schemas.requests import Question
from app.services import rag_pipeline, vector_store
from app.services.chunker import chunks
from app.services.embeddings import embed
from app.services.pdf_parser import parse


async def candidates(root, questions):
    uid = UUID(int=1)
    docs = {}
    for i, file in enumerate(sorted(root.glob("*.pdf")), 1):
        pages = parse(file.read_bytes())
        docs[file.stem] = (UUID(int=100 + i), chunks(pages))
    # Build embeddings before opening any transaction.
    indices = [
        (did, name, page, text)
        for name, (did, parts) in docs.items()
        for page, text in parts
    ]
    vectors = embed([t for _, _, _, t in indices])
    found = []
    async with db() as session:
        await session.rows(
            """CREATE TEMP TABLE documents(id uuid PRIMARY KEY,user_id uuid,filename text,status text,
            deleted_at timestamptz,source_format text DEFAULT 'pdf') ON COMMIT DROP"""
        )
        await session.rows(
            "CREATE TEMP TABLE chunks(id uuid PRIMARY KEY,document_id uuid,user_id uuid,page_start int,content text,embedding vector(384)) ON COMMIT DROP"
        )
        for name, (did, _) in docs.items():
            await session.rows(
                "INSERT INTO pg_temp.documents VALUES(:did,:uid,:name,'ready')",
                did=did,
                uid=uid,
                name=name + ".pdf",
            )
        for n, ((did, _, page, text), vector) in enumerate(
            zip(indices, vectors, strict=True), 1
        ):
            await session.rows(
                "INSERT INTO pg_temp.chunks VALUES(:id,:did,:uid,:page,:text,CAST(:vector AS vector))",
                id=UUID(int=n),
                did=did,
                uid=uid,
                page=page,
                text=text,
                vector=str(vector),
            )

        @asynccontextmanager
        async def same_connection(*args):
            yield session

        # Only replace the connection factory. Query SQL, filters and both rankers run unchanged.
        with patch.object(vector_store, "db", same_connection):
            for i, case in enumerate(questions, 1):
                did = None if case["library"] else docs[case["document"]][0]
                question = Question(question=case["question"], document_id=did)
                rows = await rag_pipeline.retrieve(uid, question)
                found.append((case, question, rows))
                if i % 12 == 0:
                    print("Retrieved", i, flush=True)
    await engine.dispose()
    return found


async def main(root, output):
    assert os.getenv("VERCEL") and settings.embedding_backend == "onnx"
    assert (
        settings.min_similarity == 0.48
        and getattr(settings, "min_relevance", 0.53) == 0.53
    )
    questions = json.loads((root / "questions.json").read_text(encoding="utf8"))
    if hasattr(local, "CLOUD"):
        # Archived comparisons require their original decoder and must fail if absent.
        assert local.CLOUD
        local.load()
        model = local.Hosted("SmolLM2-360M-Instruct")
    else:
        # Exercise the current production fallback without reading gateway credentials.
        from app.llm.openai_provider import Gateway

        model = Gateway(Gateway.default_model, key="")
    results = await candidates(root, questions)
    with output.open("w", encoding="utf8") as out:
        for i, (case, question, rows) in enumerate(results, 1):
            usage = Usage()
            response = "".join(
                [x async for x in rag_pipeline.answer(model, question, rows, [], usage)]
            )
            if usage.extractive:
                # A deterministic quote must still be backed by the retrieved evidence.
                if not rag_pipeline.sources(rows, response):
                    raise RuntimeError("Uncited extract")
            elif rows and not usage.tokens:
                raise RuntimeError("Decoder did not run")
            refs = rag_pipeline.sources(rows, response)
            result = dict(
                id=case["id"],
                retrieved=[[r["filename"], r["page"]] for r in rows],
                answer=response,
                citations=refs,
                missing=response.strip() == rag_pipeline.MISSING,
            )
            out.write(json.dumps(result, ensure_ascii=False) + "\n")
            out.flush()
            if i % 8 == 0:
                print("Answered", i, flush=True)


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]), Path(sys.argv[2])))
