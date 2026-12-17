-- PaperLens - Neon Lakebase Postgres + pgvector Schema
-- Apply via direct (unpooled) connection or automatic backend startup migration.

create extension if not exists vector;

-- 1. Uploaded PDF Documents
create table if not exists public.documents (
    id uuid primary key default gen_random_uuid(),
    user_id text not null,
    filename text not null,
    file_size_bytes bigint not null default 0,
    page_count integer not null default 0,
    chunk_count integer not null default 0,
    file_hash text not null,
    storage_key text,
    pdf_data bytea,
    summaries jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

create index if not exists idx_documents_user_created
    on public.documents (user_id, created_at desc);

-- 2. Chunked PDF Pages with 768-dim Embeddings + Full-Text Search Vector
create table if not exists public.document_chunks (
    id uuid primary key default gen_random_uuid(),
    document_id uuid not null references public.documents(id) on delete cascade,
    user_id text not null,
    page_number integer not null,
    chunk_index integer not null,
    content text not null,
    fts tsvector generated always as (to_tsvector('english', content)) stored,
    embedding vector(768) not null,
    created_at timestamptz not null default now()
);

create index if not exists idx_chunks_doc_user
    on public.document_chunks (user_id, document_id);

create index if not exists idx_chunks_fts
    on public.document_chunks using gin (fts);

create index if not exists idx_chunks_embedding_hnsw
    on public.document_chunks using hnsw (embedding vector_cosine_ops);

-- 3. Persistent Chat History
create table if not exists public.chat_messages (
    id uuid primary key default gen_random_uuid(),
    document_id uuid not null references public.documents(id) on delete cascade,
    user_id text not null,
    role text not null check (role in ('user', 'assistant')),
    content text not null,
    sources jsonb not null default '[]'::jsonb,
    created_at timestamptz not null default now()
);

create index if not exists idx_chat_doc_created
    on public.chat_messages (document_id, user_id, created_at asc);

-- 4. SaaS Daily Usage Metering
create table if not exists public.daily_usage (
    user_id text not null,
    usage_date date not null default current_date,
    uploads_count integer not null default 0,
    queries_count integer not null default 0,
    primary key (user_id, usage_date)
);

-- 5. Local / Fallback Verified Accounts & OTP Challenges (used when Managed Auth is not configured)
create table if not exists public.app_users (
    id text primary key,
    email text unique not null,
    phone text not null default '',
    password_hash text not null,
    email_verified boolean not null default true,
    phone_verified boolean not null default true,
    created_at timestamptz not null default now()
);

create table if not exists public.verification_challenges (
    id text primary key,
    purpose text not null,
    email text not null,
    phone text not null default '',
    email_code_hash text not null,
    phone_code_hash text not null default '',
    pending_password_hash text not null default '',
    expires_at bigint not null,
    attempts integer not null default 0,
    created_at timestamptz not null default now()
);

-- 5b. Distributed Rate Limiting & Login Lockout State (stateless serverless safe)
create table if not exists public.rate_limits (
    bucket_key text primary key,
    window_start bigint not null,
    count integer not null default 0
);

create table if not exists public.login_attempts (
    email_key text primary key,
    failed_count integer not null default 0,
    locked_until bigint not null default 0,
    updated_at bigint not null default 0
);

-- 5c. File-hash Embedding Cache & Background Ingestion Jobs
create table if not exists public.embedding_cache (
    file_hash text not null,
    model_name text not null,
    chunk_size integer not null,
    chunk_overlap integer not null,
    chunks_json jsonb not null,
    created_at timestamptz not null default now(),
    primary key (file_hash, model_name, chunk_size, chunk_overlap)
);

create table if not exists public.ingest_jobs (
    job_id text primary key,
    user_id text not null,
    filename text not null,
    status text not null,
    progress_pct integer not null default 0,
    message text not null default '',
    cache_hit boolean not null default false,
    document_json jsonb,
    error text not null default '',
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create index if not exists idx_ingest_jobs_user
    on public.ingest_jobs (user_id, created_at desc);

-- 5d. Phase 4: Answer Feedback, Document Collections & Read-Only Share Links
create table if not exists public.answer_feedback (
    id text primary key,
    user_id text not null,
    document_id uuid not null references public.documents(id) on delete cascade,
    message_id text not null,
    rating text not null,
    comment text not null default '',
    question text not null default '',
    answer_excerpt text not null default '',
    created_at timestamptz not null default now(),
    unique (user_id, message_id)
);

create table if not exists public.collections (
    id text primary key,
    user_id text not null,
    name text not null,
    color text not null default '#6366f1',
    created_at timestamptz not null default now()
);

create table if not exists public.document_collections (
    document_id uuid primary key references public.documents(id) on delete cascade,
    user_id text not null,
    collection_id text not null references public.collections(id) on delete cascade
);

create table if not exists public.share_links (
    token text primary key,
    user_id text not null,
    document_id uuid not null references public.documents(id) on delete cascade,
    include_summary boolean not null default true,
    include_chat boolean not null default true,
    summary_mode text not null default 'executive',
    expires_at bigint not null,
    revoked boolean not null default false,
    created_at timestamptz not null default now()
);

-- 6. Hybrid Search Function (Dense Cosine + Full-Text ts_rank via Reciprocal Rank Fusion)
create or replace function public.match_chunks_hybrid (
    query_text text,
    query_embedding vector(768),
    target_user_id text,
    target_document_id uuid default null,
    match_count integer default 5,
    rrf_k integer default 60
)
returns table (
    id uuid,
    document_id uuid,
    page_number integer,
    chunk_index integer,
    content text,
    semantic_score double precision,
    keyword_score double precision,
    hybrid_score double precision
)
language sql
stable
as $$
with semantic as (
    select
        c.id,
        c.document_id,
        c.page_number,
        c.chunk_index,
        c.content,
        (1 - (c.embedding <=> query_embedding))::double precision as semantic_score,
        row_number() over (order by c.embedding <=> query_embedding asc) as rank_ix
    from public.document_chunks c
    where c.user_id = target_user_id
      and (target_document_id is null or c.document_id = target_document_id)
    order by c.embedding <=> query_embedding asc
    limit greatest(match_count * 4, 20)
),
keyword as (
    select
        c.id,
        ts_rank_cd(c.fts, websearch_to_tsquery('english', query_text))::double precision as keyword_score,
        row_number() over (
            order by ts_rank_cd(c.fts, websearch_to_tsquery('english', query_text)) desc
        ) as rank_ix
    from public.document_chunks c
    where c.user_id = target_user_id
      and (target_document_id is null or c.document_id = target_document_id)
      and query_text <> ''
      and c.fts @@ websearch_to_tsquery('english', query_text)
    order by keyword_score desc
    limit greatest(match_count * 4, 20)
),
combined as (
    select
        coalesce(s.id, c.id) as id,
        coalesce(s.document_id, c.document_id) as document_id,
        coalesce(s.page_number, c.page_number) as page_number,
        coalesce(s.chunk_index, c.chunk_index) as chunk_index,
        coalesce(s.content, c.content) as content,
        coalesce(s.semantic_score, 0.0) as semantic_score,
        coalesce(k.keyword_score, 0.0) as keyword_score,
        (
            coalesce(1.0 / (rrf_k + s.rank_ix), 0.0) +
            coalesce(1.0 / (rrf_k + k.rank_ix), 0.0)
        )::double precision as hybrid_score
    from semantic s
    full outer join keyword k on s.id = k.id
    join public.document_chunks c on c.id = coalesce(s.id, k.id)
)
select
    id,
    document_id,
    page_number,
    chunk_index,
    content,
    semantic_score,
    keyword_score,
    hybrid_score
from combined
order by hybrid_score desc
limit match_count;
$$;
