"""Admin-only account metadata and aggregate monthly usage, without content."""

from alembic import op

revision = "023"
down_revision = "022"

ADMIN = """EXISTS (SELECT FROM public.users WHERE id=(SELECT public.dm_uid())
                   AND role='admin' AND NOT suspended)"""
FUNCTIONS = (
    "public.dm_business_accounts(), public.dm_business_usage(uuid), "
    "public.dm_temp_pro(uuid,integer), public.dm_expire_pro(uuid)"
)
TABLES = ("subscriptions", "usage_records", "documents")


def upgrade() -> None:
    # Only the migration role may use these policies inside the checked functions.
    restricted = (
        op.get_bind()
        .exec_driver_sql(
            "SELECT NOT (rolsuper OR rolbypassrls) FROM pg_roles WHERE rolname=current_user"
        )
        .scalar_one()
    )
    if restricted:
        # Admin grants use the scoped policies from 016. Account holders may
        # only retire their own already-expired complimentary grant.
        op.execute("""CREATE POLICY dm_expired_grant ON public.subscriptions
            FOR UPDATE TO CURRENT_USER USING (
                current_setting('documind.operation',true)='admin_pro'
                AND user_id=public.dm_uid() AND provider='complimentary'
                AND status='active' AND period_end<=now())
            WITH CHECK (user_id=public.dm_uid() AND provider='complimentary'
                        AND status='ended' AND period_end<=now())""")
        for table in TABLES:
            op.execute(f"""CREATE POLICY dm_business_read ON public.{table}
                FOR SELECT TO CURRENT_USER USING (
                    current_setting('documind.operation',true)='business_summary'
                    AND {ADMIN})""")
    op.execute(f"""CREATE FUNCTION public.dm_expire_pro(target uuid)
        RETURNS void LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE prev text := current_setting('documind.operation', true);
        BEGIN
            PERFORM set_config('documind.operation', 'admin_pro', true);
            IF target IS DISTINCT FROM public.dm_uid() AND NOT {ADMIN} THEN
                PERFORM set_config('documind.operation', coalesce(prev, ''), true);
                RETURN;
            END IF;
            PERFORM FROM public.users WHERE id=target FOR UPDATE;
            UPDATE public.subscriptions SET status='ended'
            WHERE user_id=target AND provider='complimentary' AND status='active'
                  AND period_end<=now();
            PERFORM set_config('documind.operation', coalesce(prev, ''), true);
        END $$""")
    op.execute(f"""CREATE FUNCTION public.dm_temp_pro(target uuid, days integer)
        RETURNS timestamptz LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE expiry timestamptz; prev text := current_setting('documind.operation', true);
        BEGIN
            PERFORM set_config('documind.operation', 'admin_pro', true);
            IF NOT {ADMIN} OR days NOT BETWEEN 1 AND 365 THEN
                PERFORM set_config('documind.operation', coalesce(prev, ''), true);
                RETURN NULL;
            END IF;
            PERFORM FROM public.users WHERE id=target AND role<>'admin' FOR UPDATE;
            IF NOT FOUND THEN
                PERFORM set_config('documind.operation', coalesce(prev, ''), true);
                RETURN NULL;
            END IF;
            PERFORM public.dm_expire_pro(target);
            PERFORM set_config('documind.operation', 'admin_pro', true);
            IF EXISTS (SELECT FROM public.subscriptions WHERE user_id=target
                       AND status IN ('pending','active','canceling')) THEN
                PERFORM set_config('documind.operation', coalesce(prev, ''), true);
                RETURN NULL;
            END IF;
            INSERT INTO public.subscriptions(user_id,plan_id,provider,status,period_start,period_end)
                SELECT target,id,'complimentary','active',now(),now()+days*interval '24 hours'
                FROM public.plans WHERE name='Pro' AND active
                ON CONFLICT DO NOTHING RETURNING period_end INTO expiry;
            PERFORM set_config('documind.operation', coalesce(prev, ''), true);
            RETURN expiry;
        END $$""")
    op.execute(f"""CREATE FUNCTION public.dm_business_accounts()
        RETURNS TABLE(id uuid, name text, email text, plan text,
            complimentary boolean, can_grant boolean, verified boolean,
            created_at timestamptz, last_active_at timestamptz, suspended boolean,
            period_end timestamptz)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        #variable_conflict use_column
        DECLARE prev text := current_setting('documind.operation', true);
        BEGIN
        PERFORM set_config('documind.operation', 'business_summary', true);
        RETURN QUERY
        SELECT u.id, coalesce(u.name,''), u.email,
               CASE WHEN s.status IN ('active','canceling')
                      AND s.period_start<=now() AND s.period_end>now()
                    THEN CASE WHEN p.name='Team' THEN 'Business' ELSE p.name END
                    ELSE 'Free' END,
               coalesce(s.provider='complimentary',false),
               s.id IS NULL AND EXISTS (SELECT FROM public.plans WHERE name='Pro' AND active),
               u.verified_at IS NOT NULL, u.created_at,
               greatest(u.last_active_at, l.last_seen), u.suspended, s.period_end
        FROM public.users u
        LEFT JOIN public.subscriptions s ON s.user_id=u.id
              AND s.status IN ('active','canceling','pending')
              AND NOT (s.provider IS NOT DISTINCT FROM 'complimentary' AND s.status='active'
                       AND s.period_end<=now())
        LEFT JOIN public.plans p ON p.id=s.plan_id
        LEFT JOIN (
            SELECT user_id, max(greatest(created_at,updated_at,last_used_at)) last_seen
            FROM public.sessions GROUP BY user_id
        ) l ON l.user_id=u.id
        WHERE {ADMIN};
        PERFORM set_config('documind.operation', coalesce(prev, ''), true);
        END $$""")
    op.execute(f"""CREATE FUNCTION public.dm_business_usage(target uuid)
        RETURNS TABLE(documents integer, questions integer, storage_bytes bigint)
        LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path=pg_catalog AS $$
        #variable_conflict use_column
        DECLARE prev text := current_setting('documind.operation', true);
        BEGIN
        PERFORM set_config('documind.operation', 'business_summary', true);
        RETURN QUERY
        SELECT coalesce(m.documents_processed,0), coalesce(m.questions_asked,0),
               (SELECT coalesce(sum(size_bytes),0)::bigint
                FROM public.documents WHERE user_id=target)
        FROM public.users u
        LEFT JOIN public.usage_records m ON m.user_id=u.id
            AND m.period_start=date_trunc('month',now() AT TIME ZONE 'UTC')::date
        WHERE u.id=target AND {ADMIN};
        PERFORM set_config('documind.operation', coalesce(prev, ''), true);
        END $$""")
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTIONS} FROM PUBLIC")
    for role in ("documind_app", "documind_web"):
        op.execute(f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
            GRANT EXECUTE ON FUNCTION {FUNCTIONS} TO {role};
            END IF; END $$""")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTIONS}")
    op.execute("DROP POLICY IF EXISTS dm_expired_grant ON public.subscriptions")
    for table in TABLES:
        op.execute(f"DROP POLICY IF EXISTS dm_business_read ON public.{table}")
