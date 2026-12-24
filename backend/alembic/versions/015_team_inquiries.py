"""Private Team inquiries with administrator-only inbox access."""

from alembic import op

revision = "015"
down_revision = "014"

ADMIN = "EXISTS (SELECT FROM public.users WHERE id=public.dm_uid() AND role='admin')"


def upgrade() -> None:
    op.execute("""CREATE TABLE public.team_inquiries (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
        organization text CHECK (length(organization) <= 120),
        team_size integer NOT NULL CHECK (team_size BETWEEN 1 AND 100000),
        message text NOT NULL CHECK (length(message) BETWEEN 10 AND 2000),
        created_at timestamptz NOT NULL DEFAULT now(),
        handled boolean NOT NULL DEFAULT false
    )""")
    op.execute("CREATE INDEX ON public.team_inquiries (user_id)")
    op.execute(
        "CREATE INDEX ON public.team_inquiries (handled, created_at DESC, id DESC)"
    )
    op.execute("ALTER TABLE public.team_inquiries ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.team_inquiries FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY submit ON public.team_inquiries FOR INSERT
        WITH CHECK (user_id=public.dm_uid() AND NOT handled AND EXISTS (
            SELECT FROM public.users WHERE id=public.dm_uid() AND verified_at IS NOT NULL))""")
    op.execute(f"""CREATE POLICY inbox ON public.team_inquiries FOR SELECT
        USING ({ADMIN})""")
    op.execute(f"""CREATE POLICY triage ON public.team_inquiries FOR UPDATE
        USING ({ADMIN}) WITH CHECK ({ADMIN})""")
    op.execute("REVOKE ALL ON public.team_inquiries FROM PUBLIC")
    for role in ("documind_app", "documind_web"):
        op.execute(f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
            REVOKE ALL ON public.team_inquiries FROM {role};
            GRANT SELECT, INSERT (user_id, organization, team_size, message), UPDATE (handled)
                ON public.team_inquiries TO {role};
            END IF; END $$""")


def downgrade() -> None:
    op.execute("DROP TABLE public.team_inquiries")
