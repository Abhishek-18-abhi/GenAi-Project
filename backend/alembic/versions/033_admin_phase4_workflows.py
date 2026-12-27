"""Phase 4 admin workflows: inquiry/ticket workflow columns, canned responses, and v2 announcements."""

from alembic import op

revision = "033"
down_revision = "032"

ADMIN_CHECK = (
    "EXISTS (SELECT FROM public.users "
    "WHERE id = public.dm_uid() AND role = 'admin' AND NOT suspended)"
)
SELF_CHECK = "user_id = public.dm_uid()"
ROLES = ("documind_app", "documind_web")


def upgrade() -> None:
    op.execute(
        """ALTER TABLE public.team_inquiries
            ADD COLUMN IF NOT EXISTS assigned_to uuid REFERENCES public.users(id) ON DELETE SET NULL,
            ADD COLUMN IF NOT EXISTS internal_notes jsonb NOT NULL DEFAULT '[]'::jsonb,
            ADD COLUMN IF NOT EXISTS workflow_status text,
            ADD COLUMN IF NOT EXISTS sla_due_at timestamptz"""
    )

    op.execute(
        """ALTER TABLE public.support_tickets
            ADD COLUMN IF NOT EXISTS assigned_to uuid REFERENCES public.users(id) ON DELETE SET NULL,
            ADD COLUMN IF NOT EXISTS priority text NOT NULL DEFAULT 'normal',
            ADD COLUMN IF NOT EXISTS internal_notes jsonb NOT NULL DEFAULT '[]'::jsonb,
            ADD COLUMN IF NOT EXISTS first_response_at timestamptz,
            ADD COLUMN IF NOT EXISTS sla_due_at timestamptz"""
    )

    op.execute(
        """CREATE TABLE public.admin_canned_responses (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            title text NOT NULL,
            category text NOT NULL DEFAULT 'general',
            body text NOT NULL,
            created_by uuid REFERENCES public.users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute("ALTER TABLE public.admin_canned_responses ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.admin_canned_responses FORCE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON public.admin_canned_responses FROM PUBLIC")
    op.execute(
        f"""CREATE POLICY admin_canned_responses_select ON public.admin_canned_responses
        FOR SELECT USING ({ADMIN_CHECK})"""
    )
    op.execute(
        f"""CREATE POLICY admin_canned_responses_insert ON public.admin_canned_responses
        FOR INSERT WITH CHECK ({ADMIN_CHECK})"""
    )
    op.execute(
        f"""CREATE POLICY admin_canned_responses_update ON public.admin_canned_responses
        FOR UPDATE USING ({ADMIN_CHECK}) WITH CHECK ({ADMIN_CHECK})"""
    )
    op.execute(
        f"""CREATE POLICY admin_canned_responses_delete ON public.admin_canned_responses
        FOR DELETE USING ({ADMIN_CHECK})"""
    )

    op.execute(
        """CREATE TABLE public.admin_announcements (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            title text NOT NULL,
            body text NOT NULL,
            severity text NOT NULL DEFAULT 'info',
            delivery text NOT NULL DEFAULT 'both',
            audience text NOT NULL DEFAULT 'all',
            pinned boolean NOT NULL DEFAULT false,
            starts_at timestamptz,
            ends_at timestamptz,
            archived_at timestamptz,
            created_by uuid REFERENCES public.users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute(
        "CREATE INDEX idx_admin_announcements_active "
        "ON public.admin_announcements (archived_at, pinned DESC, created_at DESC)"
    )
    op.execute("ALTER TABLE public.admin_announcements ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.admin_announcements FORCE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON public.admin_announcements FROM PUBLIC")
    op.execute(
        f"""CREATE POLICY admin_announcements_select ON public.admin_announcements
        FOR SELECT USING (
            {ADMIN_CHECK}
            OR (
                public.dm_uid() IS NOT NULL
                AND archived_at IS NULL
                AND (starts_at IS NULL OR starts_at <= now())
                AND (ends_at IS NULL OR ends_at > now())
            )
        )"""
    )
    op.execute(
        f"""CREATE POLICY admin_announcements_insert ON public.admin_announcements
        FOR INSERT WITH CHECK ({ADMIN_CHECK})"""
    )
    op.execute(
        f"""CREATE POLICY admin_announcements_update ON public.admin_announcements
        FOR UPDATE USING ({ADMIN_CHECK}) WITH CHECK ({ADMIN_CHECK})"""
    )
    op.execute(
        f"""CREATE POLICY admin_announcements_delete ON public.admin_announcements
        FOR DELETE USING ({ADMIN_CHECK})"""
    )

    op.execute(
        """CREATE TABLE public.announcement_dismissals (
            announcement_id uuid NOT NULL REFERENCES public.admin_announcements(id) ON DELETE CASCADE,
            user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            dismissed_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (announcement_id, user_id)
        )"""
    )
    op.execute("ALTER TABLE public.announcement_dismissals ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.announcement_dismissals FORCE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON public.announcement_dismissals FROM PUBLIC")
    op.execute(
        f"""CREATE POLICY announcement_dismissals_select ON public.announcement_dismissals
        FOR SELECT USING ({SELF_CHECK} OR {ADMIN_CHECK})"""
    )
    op.execute(
        f"""CREATE POLICY announcement_dismissals_insert ON public.announcement_dismissals
        FOR INSERT WITH CHECK ({SELF_CHECK})"""
    )
    op.execute(
        f"""CREATE POLICY announcement_dismissals_delete ON public.announcement_dismissals
        FOR DELETE USING ({SELF_CHECK} OR {ADMIN_CHECK})"""
    )

    for role in ROLES:
        op.execute(
            f"""DO $$ BEGIN
                IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN
                    GRANT SELECT, INSERT, UPDATE, DELETE ON public.admin_canned_responses TO {role};
                    GRANT SELECT, INSERT, UPDATE, DELETE ON public.admin_announcements TO {role};
                    GRANT SELECT, INSERT, DELETE ON public.announcement_dismissals TO {role};
                    GRANT UPDATE (status, response, handled, workflow_status, assigned_to, internal_notes, sla_due_at) ON public.team_inquiries TO {role};
                    GRANT UPDATE (status, priority, assigned_to, internal_notes, first_response_at, sla_due_at, admin_note, updated_at) ON public.support_tickets TO {role};
                END IF;
            END $$"""
        )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS announcement_dismissals_delete ON public.announcement_dismissals")
    op.execute("DROP POLICY IF EXISTS announcement_dismissals_insert ON public.announcement_dismissals")
    op.execute("DROP POLICY IF EXISTS announcement_dismissals_select ON public.announcement_dismissals")
    op.execute("DROP TABLE IF EXISTS public.announcement_dismissals")

    op.execute("DROP POLICY IF EXISTS admin_announcements_delete ON public.admin_announcements")
    op.execute("DROP POLICY IF EXISTS admin_announcements_update ON public.admin_announcements")
    op.execute("DROP POLICY IF EXISTS admin_announcements_insert ON public.admin_announcements")
    op.execute("DROP POLICY IF EXISTS admin_announcements_select ON public.admin_announcements")
    op.execute("DROP INDEX IF EXISTS public.idx_admin_announcements_active")
    op.execute("DROP TABLE IF EXISTS public.admin_announcements")

    op.execute("DROP POLICY IF EXISTS admin_canned_responses_delete ON public.admin_canned_responses")
    op.execute("DROP POLICY IF EXISTS admin_canned_responses_update ON public.admin_canned_responses")
    op.execute("DROP POLICY IF EXISTS admin_canned_responses_insert ON public.admin_canned_responses")
    op.execute("DROP POLICY IF EXISTS admin_canned_responses_select ON public.admin_canned_responses")
    op.execute("DROP TABLE IF EXISTS public.admin_canned_responses")

    op.execute(
        """ALTER TABLE public.support_tickets
            DROP COLUMN IF EXISTS sla_due_at,
            DROP COLUMN IF EXISTS first_response_at,
            DROP COLUMN IF EXISTS internal_notes,
            DROP COLUMN IF EXISTS assigned_to"""
    )
    op.execute(
        """ALTER TABLE public.team_inquiries
            DROP COLUMN IF EXISTS sla_due_at,
            DROP COLUMN IF EXISTS workflow_status,
            DROP COLUMN IF EXISTS internal_notes,
            DROP COLUMN IF EXISTS assigned_to"""
    )
