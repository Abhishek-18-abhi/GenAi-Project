"""Notify event recipients inside the originating transaction, without content."""

from alembic import op

revision = "024"
down_revision = "023"

EVENTS = {
    "documents": "INSERT OR UPDATE OF status",
    "workspace_members": "INSERT",
    "subscriptions": "INSERT OR UPDATE OF status, plan_id",
}


def upgrade() -> None:
    # FORCE RLS also applies to non-bypass migration owners. Allow only the
    # trigger owner to insert across tenants, never to read or update a notice.
    op.execute("""CREATE POLICY dm_notice_insert ON public.notifications
        FOR INSERT TO CURRENT_USER WITH CHECK (
            pg_trigger_depth()>0 AND current_setting('documind.operation', true)='notify_event'
            AND kind IN ('indexing','invitation','plan') AND read_at IS NULL)""")
    op.execute("""CREATE FUNCTION public.dm_notify_event() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE category text; heading text; message text;
                prev text := current_setting('documind.operation', true);
        BEGIN
            PERFORM set_config('documind.operation', 'notify_event', true);
            IF TG_RELID='public.documents'::regclass THEN
                IF NEW.deleted_at IS NOT NULL OR NEW.status NOT IN ('ready','failed')
                   OR (TG_OP='UPDATE' AND OLD.status=NEW.status) THEN RETURN NULL; END IF;
                category := 'indexing';
                IF NEW.status='ready' THEN
                    heading := 'Document ready';
                    message := 'Open your library to start asking questions.';
                ELSE
                    heading := 'Indexing failed';
                    message := 'Open your library to review the error and retry.';
                END IF;
            ELSIF TG_RELID='public.workspace_members'::regclass THEN
                IF NEW.accepted THEN RETURN NULL; END IF;
                category := 'invitation';
                heading := 'Workspace invitation';
                message := 'Open Workspaces to review your invitation.';
            ELSIF TG_RELID='public.subscriptions'::regclass THEN
                category := 'plan';
                IF TG_OP='UPDATE' AND OLD.status=NEW.status
                   AND OLD.plan_id IS NOT DISTINCT FROM NEW.plan_id THEN RETURN NULL; END IF;
                IF NEW.status='active' THEN heading := 'Plan activated';
                ELSIF NEW.status='canceling' THEN heading := 'Plan cancellation scheduled';
                ELSIF NEW.status='ended' AND OLD.status IN ('active','canceling')
                    THEN heading := 'Plan ended';
                ELSE RETURN NULL;
                END IF;
                message := 'Open your account to check your plan and usage.';
            ELSE RETURN NULL;
            END IF;
            INSERT INTO public.notifications(user_id,kind,title,body)
            VALUES (NEW.user_id,category,heading,message);
            RETURN NULL;
        END $$""")
    op.execute("REVOKE ALL ON FUNCTION public.dm_notify_event() FROM PUBLIC")
    for table, event in EVENTS.items():
        op.execute(f"""CREATE TRIGGER dm_notify_event AFTER {event} ON public.{table}
                       FOR EACH ROW EXECUTE FUNCTION public.dm_notify_event()""")


def downgrade() -> None:
    for table in EVENTS:
        op.execute(f"DROP TRIGGER dm_notify_event ON public.{table}")
    op.execute("DROP FUNCTION public.dm_notify_event()")
    op.execute("DROP POLICY dm_notice_insert ON public.notifications")
