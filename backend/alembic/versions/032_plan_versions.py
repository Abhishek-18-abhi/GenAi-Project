"""Add plan_versions table with strict RLS for versioned published plans."""

from alembic import op

revision = "032"
down_revision = "031"

ADMIN_CHECK = (
    "EXISTS (SELECT FROM public.users "
    "WHERE id = public.dm_uid() AND role = 'admin' AND NOT suspended)"
)
ROLES = ("documind_app", "documind_web")


def upgrade() -> None:
    op.execute(
        """CREATE TABLE public.plan_versions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            plan text NOT NULL CHECK (plan IN ('Free','Pro','Business')),
            version integer NOT NULL CHECK (version >= 1),
            config jsonb NOT NULL,
            published_by uuid REFERENCES public.users(id) ON DELETE SET NULL,
            reason text,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (plan, version)
        )"""
    )
    op.execute(
        "CREATE INDEX idx_plan_versions_plan_version "
        "ON public.plan_versions (plan, version DESC)"
    )
    op.execute("ALTER TABLE public.plan_versions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.plan_versions FORCE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON public.plan_versions FROM PUBLIC")
    op.execute(
        """CREATE POLICY plan_versions_select ON public.plan_versions
        FOR SELECT USING (public.dm_uid() IS NOT NULL)"""
    )
    op.execute(
        f"""CREATE POLICY plan_versions_insert ON public.plan_versions
        FOR INSERT WITH CHECK ({ADMIN_CHECK})"""
    )
    op.execute(
        f"""CREATE POLICY plan_versions_update ON public.plan_versions
        FOR UPDATE USING ({ADMIN_CHECK}) WITH CHECK ({ADMIN_CHECK})"""
    )
    op.execute(
        f"""CREATE POLICY plan_versions_delete ON public.plan_versions
        FOR DELETE USING ({ADMIN_CHECK})"""
    )
    for role in ROLES:
        op.execute(
            f"""DO $$ BEGIN
                IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN
                    GRANT SELECT, INSERT, UPDATE, DELETE ON public.plan_versions TO {role};
                    GRANT DELETE ON public.plan_drafts TO {role};
                END IF;
            END $$"""
        )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS plan_versions_delete ON public.plan_versions")
    op.execute("DROP POLICY IF EXISTS plan_versions_update ON public.plan_versions")
    op.execute("DROP POLICY IF EXISTS plan_versions_insert ON public.plan_versions")
    op.execute("DROP POLICY IF EXISTS plan_versions_select ON public.plan_versions")
    op.execute("DROP INDEX IF EXISTS public.idx_plan_versions_plan_version")
    op.execute("DROP TABLE IF EXISTS public.plan_versions")
