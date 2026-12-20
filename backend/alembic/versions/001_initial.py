"""Initial DocuMind database."""

from alembic import op

revision = "001"
down_revision = None

USER = "user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE"
DOC = "document_id uuid NOT NULL REFERENCES documents ON DELETE CASCADE"
TABLES = {
    "users": """email text NOT NULL, password_hash text NOT NULL, name text,
        role text NOT NULL DEFAULT 'user' CHECK(role IN ('user','admin')),
        verified_at timestamptz""",
    "plans": """name text UNIQUE NOT NULL, monthly_documents int,
        max_pages int, monthly_questions int, active boolean DEFAULT true""",
    "subscriptions": f"""{USER}, plan_id uuid NOT NULL REFERENCES plans,
        provider text, external_id text, status text NOT NULL,
        period_start timestamptz, period_end timestamptz, UNIQUE(provider, external_id)""",
    "usage_records": f"""{USER}, period_start date NOT NULL, period_end date NOT NULL,
        documents_processed int NOT NULL DEFAULT 0, pages_processed int NOT NULL DEFAULT 0,
        questions_asked int NOT NULL DEFAULT 0, tokens_used bigint NOT NULL DEFAULT 0,
        CHECK(period_end > period_start), UNIQUE(user_id, period_start)""",
    "documents": f"""{USER}, filename text NOT NULL, storage_key text NOT NULL,
        page_count int, status text NOT NULL DEFAULT 'pending', error text, summaries jsonb,
        UNIQUE(user_id,id)""",
    "document_pages": f"""{DOC}, page_number int NOT NULL CHECK(page_number>0),
        content text NOT NULL, UNIQUE(document_id,page_number)""",
    "chunks": f"""{DOC}, position int NOT NULL, page_start int NOT NULL, page_end int NOT NULL,
        CHECK(page_end>=page_start AND page_start>0), content text NOT NULL,
        embedding vector(384), UNIQUE(document_id,position)""",
    "conversations": f"""{USER}, document_id uuid, title text,
        FOREIGN KEY(user_id,document_id) REFERENCES documents(user_id,id) ON DELETE CASCADE""",
    "messages": """conversation_id uuid NOT NULL REFERENCES conversations ON DELETE CASCADE,
        role text NOT NULL, content text NOT NULL, citations jsonb NOT NULL DEFAULT '[]',
        model text, tokens int, cost_usd numeric(14,8)""",
    "payments": f"""{USER}, subscription_id uuid REFERENCES subscriptions ON DELETE SET NULL,
        amount_minor bigint NOT NULL CHECK(amount_minor>=0), currency text NOT NULL DEFAULT 'INR',
        provider text NOT NULL, external_id text NOT NULL, status text NOT NULL,
        UNIQUE(provider,external_id)""",
    "audit_logs": """user_id uuid REFERENCES users ON DELETE SET NULL,
        action text NOT NULL, request_id text, details jsonb""",
}


def upgrade() -> None:
    """Create tables and indexes."""
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("""CREATE FUNCTION touch_updated() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN NEW.updated_at = now(); RETURN NEW; END; $$""")
    for table, columns in TABLES.items():
        op.execute(f"""CREATE TABLE {table} (id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
            {columns})""")
        op.execute(f"""CREATE TRIGGER touch BEFORE UPDATE ON {table}
            FOR EACH ROW EXECUTE FUNCTION touch_updated()""")
    for table in [
        "subscriptions",
        "conversations",
        "payments",
        "audit_logs",
        "documents",
    ]:
        op.execute(f"CREATE INDEX ON {table}(user_id, created_at)")
    op.execute("CREATE INDEX ON messages(conversation_id, created_at)")
    op.execute("CREATE UNIQUE INDEX ON users(lower(email))")
    op.execute("CREATE INDEX ON chunks USING hnsw(embedding vector_cosine_ops)")
    op.execute("""INSERT INTO plans(name,monthly_documents,max_pages,monthly_questions,active)
        VALUES ('Free',3,20,30,true),('Pro',100,300,NULL,true),('Team',NULL,NULL,NULL,false)""")


def downgrade() -> None:
    """Remove application objects."""
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE {table}")
    op.execute("DROP FUNCTION touch_updated()")
