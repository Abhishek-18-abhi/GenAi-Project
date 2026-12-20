"""Add durable work, reservations and shared limits without rewriting old documents."""

import sqlalchemy as sa
from alembic import op

revision = "005"
down_revision = "004"
tables = (
    "ingestion_jobs",
    "limit_windows",
    "ai_charges",
    "payment_events",
    "upload_intents",
)


def upgrade() -> None:
    """Create the queue and transactional accounting data."""
    for sql in [
        """ALTER TABLE plans ADD monthly_tokens bigint NOT NULL DEFAULT 100000,
        ADD monthly_cents int NOT NULL DEFAULT 100, ADD summaries_daily int NOT NULL DEFAULT 5,
        ADD generation_slots int NOT NULL DEFAULT 1, ADD upload_slots int NOT NULL DEFAULT 1,
        ADD stored_mb int NOT NULL DEFAULT 100""",
        """UPDATE plans SET monthly_tokens=2000000, monthly_cents=1000,summaries_daily=50,
        generation_slots=2,upload_slots=3,stored_mb=2048 WHERE name='Pro'""",
        "ALTER TABLE documents ADD size_bytes bigint, ADD checksum text",
        """UPDATE documents d SET size_bytes=octet_length(b.content) FROM document_blobs b
        WHERE b.document_id=d.id AND b.user_id=d.user_id""",
        """CREATE TABLE ingestion_jobs(
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),user_id uuid NOT NULL,
            document_id uuid UNIQUE NOT NULL, usage_id uuid NOT NULL REFERENCES usage_records,
            state text NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','processing','ready','failed')),
            next_page int NOT NULL DEFAULT 1, next_position int NOT NULL DEFAULT 0, chars int NOT NULL DEFAULT 0,
            attempts int NOT NULL DEFAULT 0, lease uuid, expires_at timestamptz,
            available_at timestamptz NOT NULL DEFAULT now(), notified_at timestamptz,
            created_at timestamptz DEFAULT now(),updated_at timestamptz DEFAULT now(),
            FOREIGN KEY(user_id,document_id) REFERENCES documents(user_id,id) ON DELETE CASCADE)""",
        "CREATE INDEX jobs_due ON ingestion_jobs(available_at,expires_at) WHERE state IN ('pending','processing')",
        """CREATE TABLE limit_windows (bucket text PRIMARY KEY, expires_at timestamptz NOT NULL, hits int NOT NULL)""",
        "CREATE INDEX limit_expiry ON limit_windows(expires_at)",
        """CREATE TABLE ai_charges(
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
            usage_id uuid NOT NULL REFERENCES usage_records, operation text NOT NULL, model text NOT NULL,
            tokens bigint NOT NULL CHECK(tokens>=0), micros bigint NOT NULL CHECK(micros>=0),
            state text NOT NULL CHECK(state IN ('reserved','complete','uncertain','released')),
            created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL)""",
        "CREATE INDEX charges_month ON ai_charges(created_at,user_id)",
        "CREATE INDEX charges_user ON ai_charges(user_id,usage_id)",
        """CREATE TABLE payment_events (event_id text PRIMARY KEY,kind text NOT NULL, digest text NOT NULL,
        external_id text, state text NOT NULL,created_at timestamptz NOT NULL DEFAULT now())""",
        """CREATE TABLE upload_intents(id uuid PRIMARY KEY,user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
            name text NOT NULL,size_bytes bigint NOT NULL,checksum text NOT NULL,expires_at timestamptz NOT NULL,
            completed boolean NOT NULL DEFAULT false)""",
        "CREATE INDEX intents_expiry ON upload_intents(expires_at)",
        """CREATE FUNCTION dm_metrics(actor uuid) RETURNS TABLE(documents bigint,failed_jobs bigint)
        LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
        SELECT count(*),count(*) FILTER(WHERE status='failed') FROM public.documents
        WHERE EXISTS(SELECT 1 FROM public.users WHERE id=actor AND role='admin') $$""",
        """CREATE FUNCTION dm_session_ok(actor uuid,issued timestamptz) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
        DECLARE subject text; mail text; verified timestamptz;
        BEGIN SELECT neon_id,email,verified_at INTO subject,mail,verified FROM public.users WHERE id=actor;
        IF NOT FOUND THEN RETURN false; END IF;
        IF subject IS NULL THEN RETURN true; END IF;
        IF verified IS NULL OR to_regclass('neon_auth."user"') IS NULL THEN RETURN false; END IF;
        RETURN EXISTS(SELECT 1 FROM neon_auth."user" u WHERE u.id::text=subject
          AND lower(u.email)=lower(mail) AND u."emailVerified" AND NOT coalesce(u.banned,false)
          AND NOT EXISTS(SELECT 1 FROM neon_auth.account a WHERE a."userId"=u.id
                AND a."providerId"='credential' AND a."updatedAt">issued));
        END $$""",
        "REVOKE ALL ON FUNCTION dm_metrics(uuid),dm_session_ok(uuid,timestamptz) FROM PUBLIC",
    ]:
        op.execute(sql)
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='documind_web')")
    ):
        op.execute(
            "GRANT SELECT,INSERT,UPDATE,DELETE ON "
            + ",".join(tables)
            + " TO documind_web"
        )
        op.execute(
            "GRANT EXECUTE ON FUNCTION dm_metrics(uuid),dm_session_ok(uuid,timestamptz) TO documind_web"
        )


def downgrade() -> None:
    """Refuse silent loss of queued or accounting work."""
    for table in tables:
        if op.get_bind().scalar(sa.text(f"SELECT EXISTS(SELECT 1 FROM {table})")):
            raise RuntimeError(f"Archive {table} before downgrade")
    op.execute("DROP FUNCTION dm_metrics(uuid),dm_session_ok(uuid,timestamptz)")
    op.execute("DROP TABLE " + ",".join(tables))
    op.execute("ALTER TABLE documents DROP size_bytes,DROP checksum")
    op.execute(
        "ALTER TABLE plans DROP monthly_tokens,DROP monthly_cents,DROP summaries_daily,DROP generation_slots,DROP upload_slots,DROP stored_mb"
    )
