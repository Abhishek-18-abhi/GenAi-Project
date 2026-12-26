"""Phase 10 security, session metadata, privacy preferences, and security events with FORCE RLS."""

from alembic import op

revision = "022"
down_revision = "021"

SELF = "user_id = (SELECT public.dm_uid())"
ADMIN = "EXISTS (SELECT FROM public.users WHERE id = (SELECT public.dm_uid()) AND role = 'admin')"
ROLES = ("documind_app", "documind_web")


def upgrade() -> None:
    # 1. Additive session metadata columns on public.sessions
    op.execute(
        """ALTER TABLE public.sessions
            ADD COLUMN IF NOT EXISTS user_agent text,
            ADD COLUMN IF NOT EXISTS ip_hint text,
            ADD COLUMN IF NOT EXISTS label text,
            ADD COLUMN IF NOT EXISTS last_used_at timestamptz"""
    )

    # 2. Additive privacy preference and retention columns on public.users
    op.execute(
        """ALTER TABLE public.users
            ADD COLUMN IF NOT EXISTS privacy_prefs jsonb NOT NULL DEFAULT '{}'::jsonb,
            ADD COLUMN IF NOT EXISTS retention_days integer"""
    )
    op.execute(
        """DO $$ BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint WHERE conname = 'users_retention_days_check'
            ) THEN
                ALTER TABLE public.users
                    ADD CONSTRAINT users_retention_days_check
                    CHECK (retention_days IS NULL OR retention_days = 0 OR (retention_days BETWEEN 7 AND 3650));
            END IF;
        END $$"""
    )

    # 3. user_security_events table with FORCE RLS
    op.execute(
        """CREATE TABLE IF NOT EXISTS public.user_security_events (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            event_type text NOT NULL CHECK (length(event_type) BETWEEN 1 AND 80),
            summary text NOT NULL CHECK (length(summary) BETWEEN 1 AND 400),
            ip_hint text,
            user_agent text,
            metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS user_security_events_user_idx "
        "ON public.user_security_events (user_id, created_at DESC)"
    )
    op.execute("ALTER TABLE public.user_security_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.user_security_events FORCE ROW LEVEL SECURITY")
    op.execute(
        "DROP POLICY IF EXISTS security_events_select ON public.user_security_events"
    )
    op.execute(
        f"CREATE POLICY security_events_select ON public.user_security_events FOR SELECT "
        f"USING ({SELF} OR {ADMIN})"
    )
    op.execute(
        "DROP POLICY IF EXISTS security_events_insert ON public.user_security_events"
    )
    op.execute(
        f"CREATE POLICY security_events_insert ON public.user_security_events FOR INSERT "
        f"WITH CHECK ({SELF})"
    )
    op.execute(
        "DROP POLICY IF EXISTS security_events_delete ON public.user_security_events"
    )
    op.execute(
        f"CREATE POLICY security_events_delete ON public.user_security_events FOR DELETE "
        f"USING ({SELF})"
    )
    op.execute("REVOKE ALL ON public.user_security_events FROM PUBLIC")

    # 4. Conditional least-privilege runtime grants (NEVER grant password_hash)
    for role in ROLES:
        op.execute(
            f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
                GRANT SELECT (privacy_prefs, retention_days),
                      UPDATE (privacy_prefs, retention_days)
                      ON public.users TO {role};
                REVOKE ALL ON public.user_security_events FROM {role};
                GRANT SELECT, INSERT, DELETE ON public.user_security_events TO {role};
                END IF; END $$"""
        )


def downgrade() -> None:
    for role in ROLES:
        op.execute(
            f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
                REVOKE ALL ON public.user_security_events FROM {role};
                REVOKE SELECT (privacy_prefs, retention_days),
                       UPDATE (privacy_prefs, retention_days)
                       ON public.users FROM {role};
                END IF; END $$"""
        )

    op.execute(
        "DROP POLICY IF EXISTS security_events_delete ON public.user_security_events"
    )
    op.execute(
        "DROP POLICY IF EXISTS security_events_insert ON public.user_security_events"
    )
    op.execute(
        "DROP POLICY IF EXISTS security_events_select ON public.user_security_events"
    )
    op.execute(
        "ALTER TABLE IF EXISTS public.user_security_events NO FORCE ROW LEVEL SECURITY"
    )
    op.execute(
        "ALTER TABLE IF EXISTS public.user_security_events DISABLE ROW LEVEL SECURITY"
    )
    op.execute("DROP TABLE IF EXISTS public.user_security_events")

    op.execute(
        "ALTER TABLE public.users DROP CONSTRAINT IF EXISTS users_retention_days_check"
    )
    op.execute(
        """ALTER TABLE public.users
            DROP COLUMN IF EXISTS retention_days,
            DROP COLUMN IF EXISTS privacy_prefs"""
    )

    op.execute(
        """ALTER TABLE public.sessions
            DROP COLUMN IF EXISTS last_used_at,
            DROP COLUMN IF EXISTS label,
            DROP COLUMN IF EXISTS ip_hint,
            DROP COLUMN IF EXISTS user_agent"""
    )
