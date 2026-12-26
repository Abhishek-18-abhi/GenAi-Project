"""Phase 9 business collaboration, support tickets, and platform admin with FORCE RLS."""

from alembic import op

revision = "021"
down_revision = "020"

SELF = "user_id = (SELECT public.dm_uid())"
ADMIN = "EXISTS (SELECT FROM public.users WHERE id = (SELECT public.dm_uid()) AND role = 'admin')"
WS_OWNER = (
    "EXISTS (SELECT FROM public.workspaces w "
    "WHERE w.id = workspace_id AND w.owner_id = (SELECT public.dm_uid()))"
)
WS_MEMBER = (
    "EXISTS (SELECT FROM public.workspace_members m "
    "WHERE m.workspace_id = workspace_id AND m.user_id = (SELECT public.dm_uid()) AND m.accepted)"
)
WS_ANY_MEMBER = (
    "EXISTS (SELECT FROM public.workspace_members m "
    "WHERE m.workspace_id = workspace_id AND m.user_id = (SELECT public.dm_uid()))"
)
ROLES = ("documind_app", "documind_web")


def upgrade() -> None:
    # 1. Extend existing workspace & user tables (strictly additive)
    op.execute(
        """ALTER TABLE public.workspaces
            ADD COLUMN IF NOT EXISTS department text,
            ADD COLUMN IF NOT EXISTS brand_color text,
            ADD COLUMN IF NOT EXISTS brand_name text"""
    )
    op.execute(
        """ALTER TABLE public.workspace_members
            ADD COLUMN IF NOT EXISTS role text NOT NULL DEFAULT 'viewer'
                CHECK (role IN ('owner','admin','editor','viewer')),
            ADD COLUMN IF NOT EXISTS expires_at timestamptz"""
    )
    op.execute(
        """ALTER TABLE public.workspace_docs
            ADD COLUMN IF NOT EXISTS approval_status text NOT NULL DEFAULT 'approved'
                CHECK (approval_status IN ('pending','approved','rejected'))"""
    )
    op.execute(
        """ALTER TABLE public.users
            ADD COLUMN IF NOT EXISTS suspended boolean NOT NULL DEFAULT false,
            ADD COLUMN IF NOT EXISTS pro_expires_at timestamptz,
            ADD COLUMN IF NOT EXISTS last_active_at timestamptz"""
    )

    # 2. workspace_comments
    op.execute(
        """CREATE TABLE public.workspace_comments (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id uuid NOT NULL REFERENCES public.workspaces(id) ON DELETE CASCADE,
            document_id uuid REFERENCES public.documents(id) ON DELETE SET NULL,
            user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            body text NOT NULL CHECK (length(body) BETWEEN 1 AND 4000),
            mentions text[] NOT NULL DEFAULT '{}',
            created_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute(
        "CREATE INDEX workspace_comments_ws_idx "
        "ON public.workspace_comments (workspace_id, created_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX workspace_comments_doc_idx "
        "ON public.workspace_comments (document_id)"
    )
    op.execute("ALTER TABLE public.workspace_comments ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.workspace_comments FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY ws_comments_select ON public.workspace_comments FOR SELECT "
        f"USING ({WS_OWNER} OR {WS_MEMBER})"
    )
    op.execute(
        f"CREATE POLICY ws_comments_insert ON public.workspace_comments FOR INSERT "
        f"WITH CHECK (user_id = (SELECT public.dm_uid()) AND ({WS_OWNER} OR {WS_MEMBER}))"
    )
    op.execute(
        f"CREATE POLICY ws_comments_delete ON public.workspace_comments FOR DELETE "
        f"USING (user_id = (SELECT public.dm_uid()) OR {WS_OWNER})"
    )
    op.execute("REVOKE ALL ON public.workspace_comments FROM PUBLIC")

    # 3. workspace_activity
    op.execute(
        """CREATE TABLE public.workspace_activity (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id uuid NOT NULL REFERENCES public.workspaces(id) ON DELETE CASCADE,
            actor_id uuid REFERENCES public.users(id) ON DELETE SET NULL,
            action text NOT NULL CHECK (length(action) BETWEEN 1 AND 120),
            details jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute(
        "CREATE INDEX workspace_activity_ws_idx "
        "ON public.workspace_activity (workspace_id, created_at DESC, id DESC)"
    )
    op.execute("ALTER TABLE public.workspace_activity ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.workspace_activity FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY ws_activity_select ON public.workspace_activity FOR SELECT "
        f"USING ({WS_OWNER} OR {WS_ANY_MEMBER})"
    )
    op.execute(
        f"CREATE POLICY ws_activity_insert ON public.workspace_activity FOR INSERT "
        f"WITH CHECK ({WS_OWNER} OR {WS_MEMBER})"
    )
    op.execute("REVOKE ALL ON public.workspace_activity FROM PUBLIC")

    # 4. support_tickets
    op.execute(
        """CREATE TABLE public.support_tickets (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            subject text NOT NULL CHECK (length(subject) BETWEEN 1 AND 200),
            message text NOT NULL CHECK (length(message) BETWEEN 1 AND 4000),
            category text NOT NULL DEFAULT 'general' CHECK (length(category) BETWEEN 1 AND 60),
            status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','in_progress','resolved')),
            admin_note text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute(
        "CREATE INDEX support_tickets_user_idx "
        "ON public.support_tickets (user_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX support_tickets_status_idx "
        "ON public.support_tickets (status, created_at DESC)"
    )
    op.execute("ALTER TABLE public.support_tickets ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.support_tickets FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tickets_select ON public.support_tickets FOR SELECT "
        f"USING ({SELF} OR {ADMIN})"
    )
    op.execute(
        f"CREATE POLICY tickets_insert ON public.support_tickets FOR INSERT "
        f"WITH CHECK ({SELF})"
    )
    op.execute(
        f"CREATE POLICY tickets_admin_update ON public.support_tickets FOR UPDATE "
        f"USING ({ADMIN}) WITH CHECK ({ADMIN})"
    )
    op.execute("REVOKE ALL ON public.support_tickets FROM PUBLIC")

    # 5. platform_settings
    op.execute(
        """CREATE TABLE public.platform_settings (
            key text PRIMARY KEY CHECK (length(key) BETWEEN 1 AND 100),
            value jsonb NOT NULL DEFAULT '{}'::jsonb,
            updated_by uuid REFERENCES public.users(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute("ALTER TABLE public.platform_settings ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.platform_settings FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY platform_settings_select ON public.platform_settings FOR SELECT "
        "USING ((SELECT public.dm_uid()) IS NOT NULL)"
    )
    op.execute(
        f"CREATE POLICY platform_settings_admin_insert ON public.platform_settings FOR INSERT "
        f"WITH CHECK ({ADMIN})"
    )
    op.execute(
        f"CREATE POLICY platform_settings_admin_update ON public.platform_settings FOR UPDATE "
        f"USING ({ADMIN}) WITH CHECK ({ADMIN})"
    )
    op.execute(
        f"CREATE POLICY platform_settings_admin_delete ON public.platform_settings FOR DELETE "
        f"USING ({ADMIN})"
    )
    op.execute("REVOKE ALL ON public.platform_settings FROM PUBLIC")

    # 6. Conditional least-privilege runtime grants (NEVER grant password_hash)
    for role in ROLES:
        op.execute(
            f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
                GRANT SELECT (suspended, pro_expires_at, last_active_at),
                      UPDATE (suspended, pro_expires_at, last_active_at)
                      ON public.users TO {role};
                GRANT UPDATE (department, brand_color, brand_name, owner_id)
                      ON public.workspaces TO {role};
                GRANT UPDATE (role, expires_at, owner_id)
                      ON public.workspace_members TO {role};
                GRANT UPDATE (approval_status, owner_id)
                      ON public.workspace_docs TO {role};
                REVOKE ALL ON public.workspace_comments, public.workspace_activity,
                    public.support_tickets, public.platform_settings FROM {role};
                GRANT SELECT, INSERT, DELETE ON public.workspace_comments TO {role};
                GRANT SELECT, INSERT ON public.workspace_activity TO {role};
                GRANT SELECT, INSERT (user_id, subject, message, category),
                      UPDATE (status, admin_note, updated_at)
                      ON public.support_tickets TO {role};
                GRANT SELECT, INSERT, UPDATE, DELETE ON public.platform_settings TO {role};
                END IF; END $$"""
        )


def downgrade() -> None:
    for role in ROLES:
        op.execute(
            f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
                REVOKE ALL ON public.workspace_comments, public.workspace_activity,
                    public.support_tickets, public.platform_settings FROM {role};
                REVOKE SELECT (suspended, pro_expires_at, last_active_at),
                       UPDATE (suspended, pro_expires_at, last_active_at)
                       ON public.users FROM {role};
                REVOKE UPDATE (department, brand_color, brand_name, owner_id)
                       ON public.workspaces FROM {role};
                REVOKE UPDATE (role, expires_at, owner_id)
                       ON public.workspace_members FROM {role};
                REVOKE UPDATE (approval_status, owner_id)
                       ON public.workspace_docs FROM {role};
                END IF; END $$"""
        )

    # Drop platform_settings
    op.execute("DROP POLICY IF EXISTS platform_settings_admin_delete ON public.platform_settings")
    op.execute("DROP POLICY IF EXISTS platform_settings_admin_update ON public.platform_settings")
    op.execute("DROP POLICY IF EXISTS platform_settings_admin_insert ON public.platform_settings")
    op.execute("DROP POLICY IF EXISTS platform_settings_select ON public.platform_settings")
    op.execute("ALTER TABLE public.platform_settings NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.platform_settings DISABLE ROW LEVEL SECURITY")
    op.execute("DROP TABLE IF EXISTS public.platform_settings")

    # Drop support_tickets
    op.execute("DROP POLICY IF EXISTS tickets_admin_update ON public.support_tickets")
    op.execute("DROP POLICY IF EXISTS tickets_insert ON public.support_tickets")
    op.execute("DROP POLICY IF EXISTS tickets_select ON public.support_tickets")
    op.execute("ALTER TABLE public.support_tickets NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.support_tickets DISABLE ROW LEVEL SECURITY")
    op.execute("DROP TABLE IF EXISTS public.support_tickets")

    # Drop workspace_activity
    op.execute("DROP POLICY IF EXISTS ws_activity_insert ON public.workspace_activity")
    op.execute("DROP POLICY IF EXISTS ws_activity_select ON public.workspace_activity")
    op.execute("ALTER TABLE public.workspace_activity NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.workspace_activity DISABLE ROW LEVEL SECURITY")
    op.execute("DROP TABLE IF EXISTS public.workspace_activity")

    # Drop workspace_comments
    op.execute("DROP POLICY IF EXISTS ws_comments_delete ON public.workspace_comments")
    op.execute("DROP POLICY IF EXISTS ws_comments_insert ON public.workspace_comments")
    op.execute("DROP POLICY IF EXISTS ws_comments_select ON public.workspace_comments")
    op.execute("ALTER TABLE public.workspace_comments NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.workspace_comments DISABLE ROW LEVEL SECURITY")
    op.execute("DROP TABLE IF EXISTS public.workspace_comments")

    # Revert column additions
    op.execute(
        """ALTER TABLE public.users
            DROP COLUMN IF EXISTS last_active_at,
            DROP COLUMN IF EXISTS pro_expires_at,
            DROP COLUMN IF EXISTS suspended"""
    )
    op.execute(
        """ALTER TABLE public.workspace_docs
            DROP COLUMN IF EXISTS approval_status"""
    )
    op.execute(
        """ALTER TABLE public.workspace_members
            DROP COLUMN IF EXISTS expires_at,
            DROP COLUMN IF EXISTS role"""
    )
    op.execute(
        """ALTER TABLE public.workspaces
            DROP COLUMN IF EXISTS brand_name,
            DROP COLUMN IF EXISTS brand_color,
            DROP COLUMN IF EXISTS department"""
    )
