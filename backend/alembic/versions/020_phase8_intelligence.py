"""Phase 8 multi-format document metadata and intelligence cache with FORCE RLS."""

from alembic import op

revision = "020"
down_revision = "019"

SELF = "user_id = (SELECT public.dm_uid())"
ROLES = ("documind_app", "documind_web")


def upgrade() -> None:
    op.execute(
        """ALTER TABLE public.documents
            ADD COLUMN source_format text NOT NULL DEFAULT 'pdf',
            ADD COLUMN content_version integer NOT NULL DEFAULT 1 CHECK (content_version >= 1)"""
    )

    op.execute(
        """CREATE TABLE public.intelligence_cache (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            cache_key text NOT NULL,
            payload jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute(
        "CREATE UNIQUE INDEX intelligence_cache_user_key_uidx "
        "ON public.intelligence_cache (user_id, cache_key)"
    )

    op.execute("ALTER TABLE public.intelligence_cache ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.intelligence_cache FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant ON public.intelligence_cache "
        f"USING ({SELF}) WITH CHECK ({SELF})"
    )
    op.execute("REVOKE ALL ON public.intelligence_cache FROM PUBLIC")

    for role in ROLES:
        op.execute(
            f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
                REVOKE ALL ON public.intelligence_cache FROM {role};
                GRANT SELECT, INSERT, UPDATE, DELETE ON public.intelligence_cache TO {role};
                END IF; END $$"""
        )


def downgrade() -> None:
    for role in ROLES:
        op.execute(
            f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
                REVOKE ALL ON public.intelligence_cache FROM {role};
                END IF; END $$"""
        )

    op.execute("DROP POLICY IF EXISTS tenant ON public.intelligence_cache")
    op.execute("ALTER TABLE public.intelligence_cache NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.intelligence_cache DISABLE ROW LEVEL SECURITY")
    op.execute("DROP TABLE IF EXISTS public.intelligence_cache")

    op.execute(
        """ALTER TABLE public.documents
            DROP COLUMN IF EXISTS content_version,
            DROP COLUMN IF EXISTS source_format"""
    )
