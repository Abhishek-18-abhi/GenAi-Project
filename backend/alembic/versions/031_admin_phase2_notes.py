"""Add admin_user_notes table with strict admin-only RLS."""

from alembic import op

revision = "031"
down_revision = "030"

ADMIN_CHECK = (
    "EXISTS (SELECT FROM public.users "
    "WHERE id = public.dm_uid() AND role = 'admin' AND NOT suspended)"
)
ROLES = ("documind_app", "documind_web")


def upgrade():
    op.execute(
        """CREATE TABLE public.admin_user_notes (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            author_id uuid REFERENCES public.users(id) ON DELETE SET NULL,
            body text NOT NULL CHECK (char_length(body) BETWEEN 1 AND 1000),
            created_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute(
        "CREATE INDEX idx_admin_user_notes_user_created "
        "ON public.admin_user_notes (user_id, created_at DESC)"
    )
    op.execute("ALTER TABLE public.admin_user_notes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.admin_user_notes FORCE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON public.admin_user_notes FROM PUBLIC")
    op.execute(
        f"""CREATE POLICY admin_user_notes_select ON public.admin_user_notes
        FOR SELECT USING ({ADMIN_CHECK})"""
    )
    op.execute(
        f"""CREATE POLICY admin_user_notes_insert ON public.admin_user_notes
        FOR INSERT WITH CHECK ({ADMIN_CHECK})"""
    )
    op.execute(
        f"""CREATE POLICY admin_user_notes_delete ON public.admin_user_notes
        FOR DELETE USING ({ADMIN_CHECK})"""
    )
    for role in ROLES:
        op.execute(
            f"""DO $$ BEGIN
                IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN
                    GRANT SELECT, INSERT, DELETE ON public.admin_user_notes TO {role};
                END IF;
            END $$"""
        )


def downgrade():
    op.execute("DROP POLICY IF EXISTS admin_user_notes_delete ON public.admin_user_notes")
    op.execute("DROP POLICY IF EXISTS admin_user_notes_insert ON public.admin_user_notes")
    op.execute("DROP POLICY IF EXISTS admin_user_notes_select ON public.admin_user_notes")
    op.execute("DROP INDEX IF EXISTS public.idx_admin_user_notes_user_created")
    op.execute("DROP TABLE IF EXISTS public.admin_user_notes")
