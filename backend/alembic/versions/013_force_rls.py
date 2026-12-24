"""Force tenant isolation, including billing, and bound cross-tenant operations.

Run as the owner of the existing dm_* functions. Users and sessions are used
before the tenant is known (login, token validation and refresh). Keep their
managed-auth column grants, which exclude password_hash, separate from RLS.
"""

from alembic import op

revision = "013"
down_revision = "012"

DOCUMENTS = (
    "documents",
    "document_pages",
    "document_blobs",
    "chunks",
    "conversations",
    "messages",
    "upload_intents",
    "ingestion_jobs",
)
WORKSPACES = ("workspaces", "workspace_members", "workspace_docs")
BILLING = ("subscriptions", "payments", "usage_records", "ai_charges")
OLD_UID = "nullif(current_setting('documind.uid',true),'')::uuid"
UID = "(SELECT public.dm_uid())"
ADMIN = f"EXISTS (SELECT FROM public.users WHERE id={UID} AND role='admin')"
FUNCTIONS = (
    "public.dm_uid(), public.dm_budget(), public.dm_admin_stats(), "
    "public.dm_admin_costs(integer)"
)


def _existing_policies(uid):
    for table in DOCUMENTS + WORKSPACES:
        policy, key = (
            ("owner", "owner_id") if table in WORKSPACES else ("tenant", "user_id")
        )
        check = f"{key}={uid}"
        if table == "ingestion_jobs" and uid == UID:
            check += f" AND EXISTS (SELECT FROM public.usage_records r WHERE r.id=usage_id AND r.user_id={uid})"
        op.execute(
            f"ALTER POLICY {policy} ON public.{table} USING ({key}={uid}) WITH CHECK ({check})"
        )
    for name in ("mine", "respond", "leave_space"):
        check = f" WITH CHECK (user_id={uid})" if name == "respond" else ""
        op.execute(
            f"ALTER POLICY {name} ON public.workspace_members USING (user_id={uid}){check}"
        )
    op.execute(f"""ALTER POLICY invited ON public.workspaces USING (
        EXISTS (SELECT FROM public.workspace_members m
                WHERE m.workspace_id=workspaces.id AND m.user_id={uid}))""")


def _update_context_checks(old, new):
    # Preserve the existing functions' ACLs and logic, including managed erasure.
    for signature in ("dm_shared(uuid,uuid,int)", "dm_erase(uuid,uuid,text)"):
        body = (
            op.get_bind()
            .exec_driver_sql(
                f"SELECT pg_catalog.pg_get_functiondef('public.{signature}'::regprocedure)"
            )
            .scalar_one()
        )
        if old not in body:
            raise RuntimeError(f"Unexpected tenant check in {signature}")
        op.execute(body.replace(old, new))


# FORCE also applies to normal table owners inside SECURITY DEFINER functions.
# TO CURRENT_USER is resolved to the migration owner at policy creation. Setting
# the custom parameter on an app connection cannot grant it any of these rights.
SCOPES = {
    "dm_shared(uuid,uuid,int)": "shared",
    "dm_cleanup()": "cleanup",
    "dm_claim_notifications()": "recover",
    "dm_metrics(uuid)": "metrics",
}
DUE = """((state='pending' AND available_at<=now())
          OR (state='processing' AND expires_at<=now()))"""
EXCEPTIONS = (
    ("upload_intents", "cleanup", "SELECT", "expires_at<now()"),
    ("upload_intents", "cleanup", "UPDATE", "expires_at<now()"),
    ("upload_intents", "cleanup", "DELETE", "expires_at<now()"),
    ("ingestion_jobs", "recover", "SELECT", DUE),
    ("ingestion_jobs", "recover", "UPDATE", DUE),
    (
        "workspace_docs",
        "shared",
        "SELECT",
        f"""EXISTS (
        SELECT FROM public.workspace_members m WHERE m.workspace_id=workspace_docs.workspace_id
        AND m.user_id={UID} AND m.accepted)""",
    ),
    (
        "documents",
        "shared",
        "SELECT",
        """status='ready' AND EXISTS (
        SELECT FROM public.workspace_docs x WHERE x.document_id=documents.id)""",
    ),
    (
        "document_pages",
        "shared",
        "SELECT",
        """EXISTS (
        SELECT FROM public.workspace_docs x WHERE x.document_id=document_pages.document_id)""",
    ),
    ("documents", "metrics", "SELECT", ADMIN),
    ("usage_records", "admin", "SELECT", ADMIN),
    ("ai_charges", "admin", "SELECT", ADMIN),
    (
        "ai_charges",
        "budget",
        "SELECT",
        f"""{UID} IS NOT NULL
        AND created_at>=date_trunc('month',now(),'UTC')""",
    ),
)


def _metrics(upgrade):
    guard = "actor=public.dm_uid() AND " if upgrade else ""
    path = "pg_catalog" if upgrade else "pg_catalog,public"
    op.execute(f"""CREATE OR REPLACE FUNCTION public.dm_metrics(actor uuid)
        RETURNS TABLE(documents bigint,failed_jobs bigint)
        LANGUAGE sql SECURITY DEFINER SET search_path={path} AS $$
        SELECT count(*),count(*) FILTER(WHERE status='failed') FROM public.documents
        WHERE {guard}EXISTS(SELECT 1 FROM public.users WHERE id=actor AND role='admin') $$""")


def _needs_owner_scopes():
    # Managed owners with BYPASSRLS do not use exception policies. Neon
    # disallows installing custom function settings under these roles.
    return op.get_bind().exec_driver_sql(
        "SELECT NOT (rolsuper OR rolbypassrls) FROM pg_roles WHERE rolname=current_user"
    ).scalar_one()


def _aggregates(scoped):
    budget_scope = "SET documind.operation='budget'" if scoped else ""
    admin_scope = "SET documind.operation='admin'" if scoped else ""
    # Return only the current month's service totals and the caller's own usage.
    op.execute(f"""CREATE FUNCTION public.dm_budget()
        RETURNS TABLE(total numeric, spend numeric, personal numeric, cost numeric)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog
        {budget_scope} AS $$
        WITH erased AS (SELECT tokens,micros FROM public.erased_usage
            WHERE month=date_trunc('month',now() AT TIME ZONE 'UTC')::date)
        SELECT coalesce(sum(tokens),0)+coalesce((SELECT tokens FROM erased),0),
               coalesce(sum(micros),0)+coalesce((SELECT micros FROM erased),0),
               coalesce(sum(tokens) FILTER (WHERE user_id={UID}),0),
               coalesce(sum(micros) FILTER (WHERE user_id={UID}),0)
        FROM public.ai_charges WHERE created_at>=date_trunc('month',now(),'UTC')
        HAVING EXISTS (SELECT FROM public.users WHERE id={UID})
        $$""")
    op.execute(f"""CREATE FUNCTION public.dm_admin_stats()
        RETURNS TABLE(users bigint,tokens numeric,pages bigint,questions bigint,
                      documents bigint,failed_jobs bigint,micros numeric,monthly_micros numeric)
        LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog
        {admin_scope} AS $$
        SELECT (SELECT count(*) FROM public.users), r.*, d.*, c.*
        FROM (SELECT coalesce(sum(tokens_used),0),coalesce(sum(pages_processed),0),
                     coalesce(sum(questions_asked),0) FROM public.usage_records) r
        CROSS JOIN public.dm_metrics({UID}) d
        CROSS JOIN (SELECT coalesce(sum(micros),0),coalesce(sum(micros) FILTER (
            WHERE created_at>=date_trunc('month',now(),'UTC')),0) FROM public.ai_charges) c
        WHERE {ADMIN}
        $$""")
    op.execute(f"""CREATE FUNCTION public.dm_admin_costs(page_offset integer)
        RETURNS TABLE(id uuid,email text,tokens bigint,estimated_usd numeric,
                      requests bigint,unsettled bigint)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog
        {admin_scope} AS $$
        SELECT u.id,u.email,coalesce(sum(a.tokens),0)::bigint,
               coalesce(sum(a.micros),0)/1000000.0,count(a.id),
               count(*) FILTER (WHERE a.state IN ('reserved','uncertain'))
        FROM public.users u LEFT JOIN public.ai_charges a ON a.user_id=u.id
            AND a.created_at>=date_trunc('month',now(),'UTC')
        WHERE {ADMIN}
        GROUP BY u.id,u.email ORDER BY 4 DESC,3 DESC,u.id
        LIMIT 51 OFFSET page_offset
        $$""")
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTIONS} FROM PUBLIC")
    for role in ("documind_web", "documind_app"):
        op.execute(f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
            GRANT EXECUTE ON FUNCTION {FUNCTIONS} TO {role};
            END IF; END $$""")


def upgrade():
    op.execute("""CREATE FUNCTION public.dm_uid() RETURNS uuid
        LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
        SELECT CASE WHEN uid ~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
                    THEN uid::uuid END
        FROM (SELECT current_setting('documind.uid',true) uid) s
        $$""")
    _existing_policies(UID)
    _update_context_checks(OLD_UID, "public.dm_uid()")
    _metrics(True)
    scoped = _needs_owner_scopes()
    _aggregates(scoped)
    for table in BILLING:
        check = f"user_id={UID}"
        if table == "payments":
            check += f""" AND (subscription_id IS NULL OR EXISTS (
                SELECT FROM public.subscriptions s WHERE s.id=subscription_id AND s.user_id={UID}))"""
        if table == "ai_charges":
            check += f""" AND EXISTS (
                SELECT FROM public.usage_records r WHERE r.id=usage_id AND r.user_id={UID})"""
        op.execute(f"""CREATE POLICY tenant ON public.{table}
            USING (user_id={UID}) WITH CHECK ({check})""")
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER FUNCTION public.dm_cleanup() SET search_path=pg_catalog")
    for signature, scope in (SCOPES.items() if scoped else ()):
        op.execute(
            f"ALTER FUNCTION public.{signature} SET documind.operation='{scope}'"
        )
    for table, scope, cmd, predicate in EXCEPTIONS:
        op.execute(f"""CREATE POLICY dm_{scope}_{cmd} ON public.{table}
            FOR {cmd} TO CURRENT_USER USING (
                current_setting('documind.operation',true)='{scope}' AND ({predicate}))""")
    for table in DOCUMENTS + WORKSPACES + BILLING:
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")


def downgrade():
    for table in DOCUMENTS + WORKSPACES + BILLING:
        op.execute(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
    for table, scope, cmd, _ in EXCEPTIONS:
        op.execute(f"DROP POLICY dm_{scope}_{cmd} ON public.{table}")
    for signature in SCOPES:
        if op.get_bind().exec_driver_sql(
            f"SELECT EXISTS (SELECT FROM pg_proc, unnest(proconfig) setting "
            f"WHERE oid='public.{signature}'::regprocedure AND setting LIKE 'documind.operation=%%')"
        ).scalar_one():
            op.execute(f"ALTER FUNCTION public.{signature} RESET documind.operation")
    op.execute("ALTER FUNCTION public.dm_cleanup() SET search_path=pg_catalog,public")
    for table in BILLING:
        op.execute(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY tenant ON public.{table}")
    _metrics(False)
    _update_context_checks("public.dm_uid()", OLD_UID)
    _existing_policies(OLD_UID)
    op.execute(f"DROP FUNCTION {FUNCTIONS}")
