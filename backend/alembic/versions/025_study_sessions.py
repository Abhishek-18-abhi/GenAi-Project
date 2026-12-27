"""Tenant-owned exam keys and independent daily study streaks."""

from alembic import op

revision = "025"
down_revision = "024"


def upgrade() -> None:
    op.execute("""CREATE TABLE public.study_exams (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
        document_id uuid NOT NULL REFERENCES public.documents(id) ON DELETE CASCADE,
        title text NOT NULL, mode text NOT NULL, questions jsonb NOT NULL,
        started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        limit_seconds integer NOT NULL CHECK (limit_seconds BETWEEN 60 AND 86400)
    )""")
    op.execute("CREATE INDEX study_exams_owner ON public.study_exams(user_id, started_at)")
    op.execute("""CREATE TABLE public.study_streaks (
        user_id uuid PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
        last_day date NOT NULL, days integer NOT NULL CHECK (days > 0)
    )""")
    for table in ("study_exams", "study_streaks"):
        check = "user_id=(SELECT public.dm_uid())"
        if table == "study_exams":
            check += """ AND EXISTS (SELECT FROM public.documents d
                WHERE d.id=document_id AND d.user_id=(SELECT public.dm_uid())
                AND d.deleted_at IS NULL AND d.status='ready')"""
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY tenant ON public.{table}
            USING (user_id=(SELECT public.dm_uid())) WITH CHECK ({check})""")
        for role in ("documind_app", "documind_web"):
            grants = "SELECT, INSERT, DELETE" if table == "study_exams" else "SELECT, INSERT, UPDATE"
            op.execute(f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
                GRANT {grants} ON public.{table} TO {role};
                END IF; END $$""")


def downgrade() -> None:
    op.execute("DROP TABLE public.study_exams, public.study_streaks")
