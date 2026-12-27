"""Support conversations and scheduled in-app notices with private receipts."""

from alembic import op

revision = "027"
down_revision = "026"

ADMIN = """EXISTS (SELECT FROM public.users WHERE id=(SELECT public.dm_uid())
           AND role='admin' AND NOT suspended)"""
SELF = "user_id=(SELECT public.dm_uid())"
ROLES = ("documind_app", "documind_web")


def upgrade():
    op.execute("""ALTER TABLE public.support_tickets DROP CONSTRAINT support_tickets_status_check,
        ADD CONSTRAINT support_tickets_status_check CHECK
        (status IN ('open','in_progress','awaiting_user','resolved','closed')),
        ADD COLUMN priority text NOT NULL DEFAULT 'normal'
        CHECK (priority IN ('low','normal','high','urgent'))""")
    op.execute(f"""CREATE POLICY ticket_owner_update ON public.support_tickets
        FOR UPDATE USING ({SELF} AND status<>'closed')
        WITH CHECK ({SELF} AND status IN ('open','closed'))""")
    op.execute(f"""CREATE FUNCTION public.dm_ticket_guard() RETURNS trigger LANGUAGE plpgsql
        SET search_path=pg_catalog AS $$
        BEGIN
            IF (NEW.priority IS DISTINCT FROM OLD.priority
                OR NEW.admin_note IS DISTINCT FROM OLD.admin_note) AND NOT {ADMIN}
            THEN RAISE insufficient_privilege; END IF;
            RETURN NEW;
        END $$""")
    op.execute("REVOKE ALL ON FUNCTION public.dm_ticket_guard() FROM PUBLIC")
    op.execute("""CREATE TRIGGER dm_ticket_guard BEFORE UPDATE ON public.support_tickets
        FOR EACH ROW EXECUTE FUNCTION public.dm_ticket_guard()""")
    op.execute(f"""CREATE POLICY dm_ticket_notice ON public.notifications FOR INSERT
        WITH CHECK ({ADMIN} AND kind='system' AND title='Support ticket updated'
            AND body='Open Help & Support to view your ticket.' AND read_at IS NULL
            AND EXISTS (SELECT FROM public.support_tickets t WHERE t.user_id=notifications.user_id))""")
    op.execute("""CREATE TABLE public.ticket_replies (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        ticket_id uuid NOT NULL REFERENCES public.support_tickets(id) ON DELETE CASCADE,
        from_admin boolean NOT NULL,
        message text NOT NULL CHECK(length(btrim(message)) BETWEEN 1 AND 4000),
        created_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE INDEX ticket_thread ON public.ticket_replies(ticket_id,id)")
    op.execute("""CREATE TABLE public.announcements (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        title text NOT NULL CHECK(length(btrim(title)) BETWEEN 1 AND 140),
        body text NOT NULL CHECK(length(btrim(body)) BETWEEN 1 AND 4000),
        kind text NOT NULL CHECK(kind IN ('general','feature','maintenance','important','subscription')),
        audience text NOT NULL CHECK(audience IN ('All','Free','Pro','Business')),
        publish_at timestamptz,
        expires_at timestamptz CHECK (expires_at>publish_at),
        archived boolean NOT NULL DEFAULT false,
        updated_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("""CREATE TABLE public.announcement_reads (
        announcement_id uuid NOT NULL REFERENCES public.announcements(id) ON DELETE CASCADE,
        user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
        read_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(user_id,announcement_id))""")
    for table in ("ticket_replies", "announcements", "announcement_reads"):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON public.{table} FROM PUBLIC")
    op.execute("""CREATE POLICY thread_read ON public.ticket_replies FOR SELECT
        USING (EXISTS (SELECT FROM public.support_tickets WHERE id=ticket_id))""")
    op.execute(f"""CREATE POLICY thread_insert ON public.ticket_replies FOR INSERT
        WITH CHECK ((from_admin AND {ADMIN}) OR (NOT from_admin AND EXISTS
            (SELECT FROM public.support_tickets WHERE id=ticket_id AND {SELF} AND status<>'closed')))""")
    # Resolve at read time so scheduling, expiry and plan changes need no fanout job.
    op.execute("""CREATE FUNCTION public.dm_notice_audience() RETURNS text
        LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog AS $$
        SELECT coalesce((SELECT CASE WHEN p.name='Team' THEN 'Business' ELSE p.name END
            FROM public.subscriptions s JOIN public.plans p ON p.id=s.plan_id
            WHERE s.user_id=public.dm_uid() AND s.status IN ('active','canceling')
            AND s.period_start<=now() AND s.period_end>now() LIMIT 1),'Free') $$""")
    op.execute("REVOKE ALL ON FUNCTION public.dm_notice_audience() FROM PUBLIC")
    op.execute(f"""CREATE POLICY manage_announcements ON public.announcements
        USING ({ADMIN}) WITH CHECK ({ADMIN})""")
    op.execute("""CREATE POLICY published_announcements ON public.announcements FOR SELECT
        USING (public.dm_uid() IS NOT NULL AND NOT archived AND publish_at<=now()
               AND (expires_at IS NULL OR expires_at>now())
               AND audience IN ('All',(SELECT public.dm_notice_audience())))""")
    op.execute(f"""CREATE POLICY own_receipts ON public.announcement_reads
        USING ({SELF}) WITH CHECK ({SELF} AND EXISTS
          (SELECT FROM public.announcements WHERE id=announcement_id))""")
    for role in ROLES:
        op.execute(f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
            GRANT UPDATE(priority) ON public.support_tickets TO {role};
            GRANT EXECUTE ON FUNCTION public.dm_notice_audience() TO {role};
            GRANT SELECT, INSERT(ticket_id,from_admin,message) ON public.ticket_replies TO {role};
            GRANT SELECT, INSERT, UPDATE ON public.announcements TO {role};
            GRANT SELECT, INSERT(user_id,announcement_id) ON public.announcement_reads TO {role};
            END IF; END $$""")


def downgrade():
    op.execute(
        "DROP TABLE public.announcement_reads, public.announcements, public.ticket_replies"
    )
    op.execute("DROP FUNCTION public.dm_notice_audience()")
    op.execute("DROP POLICY dm_ticket_notice ON public.notifications")
    op.execute("DROP POLICY ticket_owner_update ON public.support_tickets")
    op.execute("DROP TRIGGER dm_ticket_guard ON public.support_tickets")
    op.execute("DROP FUNCTION public.dm_ticket_guard()")
    op.execute("ALTER TABLE public.support_tickets NO FORCE ROW LEVEL SECURITY")
    op.execute("""UPDATE public.support_tickets SET status=CASE WHEN status='closed'
        THEN 'resolved' ELSE 'in_progress' END WHERE status IN ('closed','awaiting_user')""")
    op.execute("ALTER TABLE public.support_tickets FORCE ROW LEVEL SECURITY")
    op.execute("""ALTER TABLE public.support_tickets DROP CONSTRAINT support_tickets_status_check,
        ADD CONSTRAINT support_tickets_status_check CHECK(status IN ('open','in_progress','resolved')),
        DROP COLUMN priority""")
