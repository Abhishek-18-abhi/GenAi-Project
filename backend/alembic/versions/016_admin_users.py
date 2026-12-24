"""Administrator directory and revocable complimentary Pro access."""

from alembic import op

revision = "016"
down_revision = "015"

ADMIN = "EXISTS (SELECT FROM public.users WHERE id=public.dm_uid() AND role='admin')"
FUNCTIONS = "public.dm_admin_users(integer,text), public.dm_admin_pro(uuid,boolean)"
OPEN = "status IN ('pending','active','canceling')"
SELF = "user_id=(SELECT public.dm_uid())"


def _erasure(upgrading: bool) -> None:
    # Preserve the installed managed-identity checks and grants in dm_erase.
    old = "AND status IN ('active','pending')) THEN RETURN 'subscription'"
    new = "AND provider IS DISTINCT FROM 'complimentary' " + old
    before, after = (old, new) if upgrading else (new, old)
    definition = (
        op.get_bind()
        .exec_driver_sql(
            "SELECT pg_catalog.pg_get_functiondef('public.dm_erase(uuid,uuid,text)'::regprocedure)"
        )
        .scalar_one()
    )
    if definition.count(before) != 1 or (upgrading and new in definition):
        raise RuntimeError("Unexpected subscription check in dm_erase")
    op.execute(definition.replace(before, after))


def upgrade() -> None:
    # Users can read their own grants. Only the admin function can write them.
    writable = f"{SELF} AND provider IS DISTINCT FROM 'complimentary'"
    op.execute(f"""CREATE POLICY dm_self_read ON public.subscriptions
        FOR SELECT USING ({SELF})""")
    op.execute(f"""ALTER POLICY tenant ON public.subscriptions
        USING ({writable}) WITH CHECK ({writable})""")
    # As in 013, only a non-BYPASSRLS function owner needs scoped policies.
    # Never grant app connections a cross-account policy or change dm_uid().
    restricted = (
        op.get_bind()
        .exec_driver_sql(
            "SELECT NOT (rolsuper OR rolbypassrls) FROM pg_roles WHERE rolname=current_user"
        )
        .scalar_one()
    )
    scope = "SET documind.operation='admin_pro'" if restricted else ""
    if restricted:
        guard = f"current_setting('documind.operation',true)='admin_pro' AND {ADMIN}"
        op.execute(f"""CREATE POLICY dm_pro_read ON public.subscriptions
            FOR SELECT TO CURRENT_USER USING ({guard} AND {OPEN})""")
        op.execute(f"""CREATE POLICY dm_pro_grant ON public.subscriptions
            FOR INSERT TO CURRENT_USER WITH CHECK ({guard}
                AND provider='complimentary' AND status='active'
                AND plan_id=(SELECT id FROM public.plans WHERE name='Pro'))""")
        op.execute(f"""CREATE POLICY dm_pro_revoke ON public.subscriptions
            FOR UPDATE TO CURRENT_USER USING ({guard} AND provider='complimentary')
            WITH CHECK ({guard} AND provider='complimentary' AND status='ended')""")

    op.execute(f"""CREATE FUNCTION public.dm_admin_users(page_offset integer, search_term text)
        RETURNS TABLE(id uuid, name text, email text, plan text,
                      complimentary boolean, can_grant boolean, verified boolean)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog {scope} AS $$
        SELECT u.id, coalesce(u.name,''), u.email,
               CASE WHEN s.status IN ('active','canceling')
                      AND s.period_start<=now() AND s.period_end>now()
                    THEN p.name ELSE 'Free' END,
               coalesce(s.provider='complimentary', false),
               s.id IS NULL AND EXISTS (SELECT FROM public.plans WHERE name='Pro' AND active),
               u.verified_at IS NOT NULL
        FROM (
            SELECT id,name,email,verified_at,created_at FROM public.users
            WHERE {ADMIN} AND (strpos(lower(email),lower(search_term))>0
                            OR strpos(lower(name),lower(search_term))>0)
            ORDER BY created_at DESC,id DESC LIMIT 21 OFFSET page_offset
        ) u
        LEFT JOIN public.subscriptions s ON s.user_id=u.id AND s.{OPEN}
        LEFT JOIN public.plans p ON p.id=s.plan_id
        ORDER BY u.created_at DESC,u.id DESC
        $$""")

    op.execute(f"""CREATE FUNCTION public.dm_admin_pro(target uuid, enabled boolean)
        RETURNS text LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path=pg_catalog {scope} AS $$
        DECLARE current_provider text;
        BEGIN
            IF NOT {ADMIN} THEN RETURN 'forbidden'; END IF;
            -- Same lock order as checkout, quota resolution and account erasure.
            PERFORM FROM public.users WHERE id=target FOR UPDATE;
            IF NOT FOUND THEN RETURN 'missing'; END IF;
            SELECT provider INTO current_provider FROM public.subscriptions
                WHERE user_id=target AND {OPEN};
            IF FOUND THEN
                IF current_provider IS DISTINCT FROM 'complimentary' THEN RETURN 'conflict'; END IF;
                IF NOT enabled THEN
                    UPDATE public.subscriptions SET status='ended', period_end=now()
                    WHERE user_id=target AND provider='complimentary' AND {OPEN};
                END IF;
            ELSIF enabled THEN
                INSERT INTO public.subscriptions(user_id,plan_id,provider,status,period_start,period_end)
                    SELECT target,id,'complimentary','active',now(),'9999-12-31 00:00:00+00'
                    FROM public.plans WHERE name='Pro' AND active
                    ON CONFLICT DO NOTHING;
                IF NOT FOUND THEN RETURN 'conflict'; END IF;
            END IF;
            RETURN 'ok';
        END $$""")

    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTIONS} FROM PUBLIC")
    for role in ("documind_app", "documind_web"):
        op.execute(f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
            GRANT EXECUTE ON FUNCTION {FUNCTIONS} TO {role};
            END IF; END $$""")
    _erasure(True)


def downgrade() -> None:
    _erasure(False)
    op.execute(f"DROP FUNCTION {FUNCTIONS}")
    for policy in ("dm_pro_read", "dm_pro_grant", "dm_pro_revoke", "dm_self_read"):
        op.execute(f"DROP POLICY IF EXISTS {policy} ON public.subscriptions")
    op.execute(f"""ALTER POLICY tenant ON public.subscriptions
        USING ({SELF}) WITH CHECK ({SELF})""")
