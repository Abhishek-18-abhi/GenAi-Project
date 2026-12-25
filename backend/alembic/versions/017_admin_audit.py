"""Force row security on audit_logs and grant append-only admin access."""

from alembic import op

revision = "017"
down_revision = "016"

ADMIN = "EXISTS (SELECT FROM public.users WHERE id=public.dm_uid() AND role='admin')"


def upgrade() -> None:
    op.execute("CREATE INDEX IF NOT EXISTS audit_logs_created_idx ON public.audit_logs (created_at DESC, id DESC)")
    op.execute("ALTER TABLE public.audit_logs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.audit_logs FORCE ROW LEVEL SECURITY")
    op.execute(f"""CREATE POLICY admin_read ON public.audit_logs FOR SELECT
        USING ({ADMIN})""")
    op.execute(f"""CREATE POLICY admin_insert ON public.audit_logs FOR INSERT
        WITH CHECK (user_id=public.dm_uid() AND {ADMIN})""")
    op.execute("REVOKE ALL ON public.audit_logs FROM PUBLIC")
    for role in ("documind_app", "documind_web"):
        op.execute(f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
            REVOKE ALL ON public.audit_logs FROM {role};
            GRANT SELECT, INSERT (user_id, action, request_id, details)
                ON public.audit_logs TO {role};
            END IF; END $$""")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS admin_insert ON public.audit_logs")
    op.execute("DROP POLICY IF EXISTS admin_read ON public.audit_logs")
    op.execute("ALTER TABLE public.audit_logs NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.audit_logs DISABLE ROW LEVEL SECURITY")
    op.execute("DROP INDEX IF EXISTS audit_logs_created_idx")
