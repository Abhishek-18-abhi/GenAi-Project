"""Add admin RBAC roles, MFA fields, session step-up timestamp, and immutable audit columns."""

from alembic import op

revision = "030"
down_revision = "029"


def upgrade():
    op.execute(
        """ALTER TABLE public.users
        ADD COLUMN IF NOT EXISTS admin_role text
            CHECK (admin_role IN ('owner', 'admin', 'support', 'viewer')),
        ADD COLUMN IF NOT EXISTS admin_mfa_enabled boolean NOT NULL DEFAULT false,
        ADD COLUMN IF NOT EXISTS admin_mfa_secret_enc text,
        ADD COLUMN IF NOT EXISTS admin_mfa_recovery_hashes jsonb NOT NULL DEFAULT '[]'::jsonb"""
    )
    op.execute(
        """UPDATE public.users
        SET admin_role = 'owner'
        WHERE role = 'admin' AND admin_role IS NULL"""
    )
    op.execute(
        """ALTER TABLE public.sessions
        ADD COLUMN IF NOT EXISTS admin_step_up_at timestamptz"""
    )
    op.execute(
        """ALTER TABLE public.audit_logs
        ADD COLUMN IF NOT EXISTS actor_role text,
        ADD COLUMN IF NOT EXISTS ip_hint text,
        ADD COLUMN IF NOT EXISTS user_agent text,
        ADD COLUMN IF NOT EXISTS request_id text,
        ADD COLUMN IF NOT EXISTS target_id text,
        ADD COLUMN IF NOT EXISTS before_state jsonb,
        ADD COLUMN IF NOT EXISTS after_state jsonb,
        ADD COLUMN IF NOT EXISTS reason text,
        ADD COLUMN IF NOT EXISTS result text"""
    )
    op.execute(
        """CREATE OR REPLACE FUNCTION public.dm_audit_immutable_fn()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF TG_OP = 'UPDATE'
               AND pg_trigger_depth() > 0
               AND OLD.user_id IS NOT NULL
               AND NEW.user_id IS NULL
               AND NEW.id = OLD.id
               AND NEW.action = OLD.action
               AND NEW.details IS NOT DISTINCT FROM OLD.details
               AND NEW.created_at = OLD.created_at THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'audit_logs is append-only';
        END
        $$"""
    )
    op.execute("DROP TRIGGER IF EXISTS dm_audit_immutable ON public.audit_logs")
    op.execute(
        """CREATE TRIGGER dm_audit_immutable
        BEFORE UPDATE OR DELETE ON public.audit_logs
        FOR EACH ROW EXECUTE FUNCTION public.dm_audit_immutable_fn()"""
    )
    for role in ("documind_app", "documind_web"):
        op.execute(
            f"""DO $$ BEGIN
                IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN
                    REVOKE UPDATE, DELETE ON public.audit_logs FROM {role};
                    GRANT SELECT, INSERT ON public.audit_logs TO {role};
                    GRANT SELECT (admin_role, admin_mfa_enabled, admin_mfa_secret_enc, admin_mfa_recovery_hashes) ON public.users TO {role};
                    GRANT UPDATE (admin_role, admin_mfa_enabled, admin_mfa_secret_enc, admin_mfa_recovery_hashes) ON public.users TO {role};
                END IF;
            END $$"""
        )


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS dm_audit_immutable ON public.audit_logs")
    op.execute("DROP FUNCTION IF EXISTS public.dm_audit_immutable_fn()")
    op.execute(
        """ALTER TABLE public.audit_logs
        DROP COLUMN IF EXISTS result,
        DROP COLUMN IF EXISTS reason,
        DROP COLUMN IF EXISTS after_state,
        DROP COLUMN IF EXISTS before_state,
        DROP COLUMN IF EXISTS target_id,
        DROP COLUMN IF EXISTS request_id,
        DROP COLUMN IF EXISTS user_agent,
        DROP COLUMN IF EXISTS ip_hint,
        DROP COLUMN IF EXISTS actor_role"""
    )
    op.execute(
        """ALTER TABLE public.sessions
        DROP COLUMN IF EXISTS admin_step_up_at"""
    )
    op.execute(
        """ALTER TABLE public.users
        DROP COLUMN IF EXISTS admin_mfa_recovery_hashes,
        DROP COLUMN IF EXISTS admin_mfa_secret_enc,
        DROP COLUMN IF EXISTS admin_mfa_enabled,
        DROP COLUMN IF EXISTS admin_role"""
    )
