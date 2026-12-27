"""Admin-only planning drafts, scoped grants and in-app inquiry replies."""

from alembic import op

revision = "028"
down_revision = "027"

ADMIN = """EXISTS (SELECT FROM public.users WHERE id=public.dm_uid()
            AND role='admin' AND NOT suspended)"""
FUNCTIONS = "public.dm_access(uuid,text,text,timestamptz), public.dm_subscription_history(uuid,integer)"


def upgrade() -> None:
    op.execute("""ALTER TABLE public.team_inquiries
        ADD status text CHECK (status IN ('New','Under review','Awaiting response','Approved','Rejected','Resolved')),
        ADD response text CHECK (length(response)<=1500)""")
    op.execute("""CREATE TABLE public.plan_drafts(
        plan text PRIMARY KEY CHECK(plan IN ('Free','Pro','Business')),
        proposal jsonb NOT NULL, updated_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("ALTER TABLE public.plan_drafts ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.plan_drafts FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY drafts ON public.plan_drafts USING ({ADMIN}) WITH CHECK ({ADMIN})"
    )
    op.execute("""CREATE POLICY dm_inquiry_notice ON public.notifications FOR INSERT TO CURRENT_USER
        WITH CHECK (pg_trigger_depth()>0 AND current_setting('documind.operation',true)='inquiry_notice'
            AND kind='plan' AND read_at IS NULL)""")
    op.execute(f"""CREATE FUNCTION public.dm_inquiry_notice() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE prev text := current_setting('documind.operation', true);
        BEGIN
            PERFORM set_config('documind.operation', 'inquiry_notice', true);
            IF NOT {ADMIN} THEN RAISE EXCEPTION 'Forbidden'; END IF;
            INSERT INTO public.notifications(user_id,kind,title,body)
            VALUES (NEW.user_id,'plan','Team inquiry · '||NEW.status,
                    'Request '||NEW.id||coalesce(' · '||NEW.response,''));
            PERFORM set_config('documind.operation', coalesce(prev, ''), true);
            RETURN NULL;
        END $$""")
    op.execute("REVOKE ALL ON FUNCTION public.dm_inquiry_notice() FROM PUBLIC")
    op.execute("""CREATE TRIGGER dm_inquiry_notice AFTER UPDATE OF status ON public.team_inquiries
        FOR EACH ROW EXECUTE FUNCTION public.dm_inquiry_notice()""")
    op.execute(f"""CREATE POLICY dm_business_grant ON public.subscriptions FOR INSERT TO CURRENT_USER
        WITH CHECK (current_setting('documind.operation',true)='admin_pro' AND {ADMIN}
            AND provider='complimentary' AND status='active'
            AND plan_id=(SELECT id FROM public.plans WHERE name='Team'))""")
    op.execute(f"""CREATE FUNCTION public.dm_access(target uuid, expected text, desired text, expiry timestamptz)
        RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE current_plan text; source text; target_role text;
                prev text := current_setting('documind.operation', true);
        BEGIN
            PERFORM set_config('documind.operation', 'admin_pro', true);
            IF NOT {ADMIN} OR target=public.dm_uid() THEN RETURN 'forbidden'; END IF;
            SELECT role INTO target_role FROM public.users WHERE id=target FOR UPDATE;
            IF NOT FOUND THEN RETURN 'missing'; END IF;
            IF target_role='admin' THEN RETURN 'forbidden'; END IF;
            IF desired IS NULL OR desired NOT IN ('Pro','Business','Free') OR
               (expiry IS NOT NULL AND (expiry<=now() OR expiry>now()+interval '366 days'))
               THEN RETURN 'invalid'; END IF;
            PERFORM public.dm_expire_pro(target);
            PERFORM set_config('documind.operation', 'admin_pro', true);
            SELECT CASE WHEN p.name='Team' THEN 'Business' ELSE p.name END,s.provider
            INTO current_plan,source FROM public.subscriptions s JOIN public.plans p ON p.id=s.plan_id
            WHERE s.user_id=target AND s.status IN ('active','pending','canceling');
            IF coalesce(current_plan,'Free') IS DISTINCT FROM expected OR
               (FOUND AND source IS DISTINCT FROM 'complimentary') OR
               (desired='Free' AND current_plan IS NULL) THEN RETURN 'conflict'; END IF;
            UPDATE public.subscriptions SET status='ended',period_end=now()
              WHERE user_id=target AND provider='complimentary' AND status='active';
            IF desired<>'Free' THEN
                INSERT INTO public.subscriptions(user_id,plan_id,provider,status,period_start,period_end)
                SELECT target,id,'complimentary','active',now(),coalesce(expiry,'9999-12-31 00:00:00+00')
                FROM public.plans WHERE (desired='Pro' AND name='Pro' AND active)
                    OR (desired='Business' AND name='Team')
                ON CONFLICT DO NOTHING;
                IF NOT FOUND THEN RAISE EXCEPTION 'Unavailable' USING ERRCODE='unique_violation'; END IF;
            END IF;
            PERFORM set_config('documind.operation', coalesce(prev, ''), true);
            RETURN 'ok';
        EXCEPTION WHEN unique_violation THEN RETURN 'conflict';
        END $$""")
    op.execute(f"""CREATE FUNCTION public.dm_subscription_history(target uuid,skip integer)
        RETURNS TABLE(user_id uuid,email text,plan text,complimentary boolean,status text,
            started timestamptz,expires timestamptz)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        #variable_conflict use_column
        DECLARE prev text := current_setting('documind.operation', true);
        BEGIN
        PERFORM set_config('documind.operation', 'business_summary', true);
        RETURN QUERY
        SELECT u.id,u.email,CASE WHEN p.name='Team' THEN 'Business' ELSE p.name END,
               coalesce(s.provider='complimentary',false),
               CASE WHEN s.status IN ('active','canceling') AND s.period_end<=now() THEN 'expired'
                    WHEN s.status='ended' AND s.period_end<s.updated_at-interval '1 second' THEN 'expired'
                    ELSE s.status END,coalesce(s.period_start,s.created_at),s.period_end
        FROM public.subscriptions s JOIN public.users u ON u.id=s.user_id
        JOIN public.plans p ON p.id=s.plan_id
        WHERE {ADMIN} AND (target IS NULL OR target=u.id)
        ORDER BY s.created_at DESC,s.id DESC LIMIT 21 OFFSET skip;
        PERFORM set_config('documind.operation', coalesce(prev, ''), true);
        END $$""")
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTIONS} FROM PUBLIC")
    for role in ("documind_app", "documind_web"):
        op.execute(f"""DO $$ BEGIN IF EXISTS(SELECT FROM pg_roles WHERE rolname='{role}') THEN
            GRANT EXECUTE ON FUNCTION {FUNCTIONS} TO {role};
            GRANT UPDATE(status,response) ON public.team_inquiries TO {role};
            REVOKE ALL ON public.plan_drafts FROM {role};
            GRANT SELECT,INSERT,UPDATE ON public.plan_drafts TO {role};
        END IF; END $$""")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {FUNCTIONS}")
    op.execute("DROP POLICY dm_business_grant ON public.subscriptions")
    op.execute("DROP TRIGGER dm_inquiry_notice ON public.team_inquiries")
    op.execute("DROP FUNCTION public.dm_inquiry_notice()")
    op.execute("DROP POLICY dm_inquiry_notice ON public.notifications")
    op.execute("ALTER TABLE public.team_inquiries DROP status,DROP response")
    op.execute("DROP TABLE public.plan_drafts")
