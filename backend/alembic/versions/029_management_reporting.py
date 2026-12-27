"""Administrator-only aggregates. Store no document text or conversation details."""

from alembic import op

revision = "029"
down_revision = "028"
TABLES = ("documents", "subscriptions", "messages", "ai_charges", "workspaces",
          "workspace_comments", "support_tickets", "conversations", "study_materials",
          "exam_attempts", "flashcards")
ADMIN = """EXISTS (SELECT FROM public.users WHERE id=(SELECT public.dm_uid())
                   AND role='admin' AND NOT suspended)"""


def upgrade():
    for table in TABLES:
        op.execute(f"""CREATE POLICY dm_reporting_read ON public.{table}
            FOR SELECT TO CURRENT_USER USING (
                current_setting('documind.operation',true)='management_report' AND {ADMIN})""")
    op.execute(f"""CREATE FUNCTION public.dm_management_report() RETURNS jsonb
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE prev text := current_setting('documind.operation', true);
                result jsonb;
        BEGIN
        PERFORM set_config('documind.operation', 'management_report', true);
        IF NOT {ADMIN} THEN
            PERFORM set_config('documind.operation', coalesce(prev, ''), true);
            RETURN NULL;
        END IF;
        result := (WITH people AS (
            SELECT created_at,suspended,greatest(created_at,last_active_at) AS seen
            FROM public.users
        ), activity AS (
            SELECT count(*) FILTER (WHERE NOT suspended AND seen>=now()-interval '1 day') AS dau,
                count(*) FILTER (WHERE NOT suspended AND seen>=now()-interval '30 days') AS mau,
                count(*) AS total,
                count(*) FILTER (WHERE created_at>=now()-interval '7 days') AS last_7d,
                count(*) FILTER (WHERE created_at>=now()-interval '30 days') AS last_30d,
                count(*) FILTER (WHERE suspended) AS suspended,
                count(*) FILTER (WHERE created_at<now()-interval '30 days') AS eligible,
                count(*) FILTER (WHERE created_at<now()-interval '30 days'
                    AND seen>=now()-interval '30 days' AND NOT suspended) AS retained
            FROM people
        ), conversions AS (
            SELECT count(*) FILTER (WHERE provider='simulated') AS simulated,
                count(*) FILTER (WHERE provider IN ('complimentary','admin','manual')) AS complimentary,
                count(*) FILTER (WHERE provider='razorpay') AS paid
            FROM public.subscriptions WHERE status IN ('active','canceling')
              AND period_start<=now() AND period_end>now()
        ), indexing AS (
            SELECT count(*) FILTER (WHERE status='ready') AS success,
                   count(*) FILTER (WHERE status='failed') AS failed,
                   count(*) FILTER (WHERE status IN ('pending','processing')) AS in_progress,
                   coalesce(sum(size_bytes),0) AS storage_bytes
            FROM public.documents WHERE deleted_at IS NULL
        ), latency AS (
            SELECT round(avg(latency_ms),1) AS average,
                percentile_cont(0.50) WITHIN GROUP (ORDER BY latency_ms) AS p50,
                percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95
            FROM public.messages WHERE created_at>=now()-interval '30 days'
            AND role='assistant' AND latency_ms IS NOT NULL
        ), spend AS (
            SELECT coalesce(sum(micros),0)/1000000.0 AS total_usd,
                coalesce(sum(micros) FILTER (WHERE created_at>=now()-interval '30 days'),0)/1000000.0 AS monthly_usd
            FROM public.ai_charges WHERE state IN ('complete','uncertain')
        ), trend AS (
            SELECT (created_at AT TIME ZONE 'UTC')::date AS day, sum(micros) AS micros, sum(tokens) AS tokens
            FROM public.ai_charges WHERE state IN ('complete','uncertain')
            AND created_at>=now()-interval '30 days' GROUP BY 1
        ), storage AS (
            SELECT (created_at AT TIME ZONE 'UTC')::date AS day, sum(size_bytes) AS uploaded_bytes
            FROM public.documents WHERE deleted_at IS NULL AND created_at>=now()-interval '30 days'
            GROUP BY 1
        )
        SELECT jsonb_build_object(
            'active_users',jsonb_build_object('dau',dau,'mau',mau),
            'registrations',to_jsonb(activity)-'dau'-'mau'-'eligible'-'retained',
            'retention',jsonb_build_object('eligible',eligible,'returning',activity.retained),
            'conversions',to_jsonb(conversions),'indexing',to_jsonb(indexing)-'storage_bytes',
            'storage_bytes',storage_bytes,'latency_ms',to_jsonb(latency),'ai_spend',to_jsonb(spend),
            'spend_trend',coalesce((SELECT jsonb_agg(trend ORDER BY day) FROM trend),'[]'),
            'storage_trend',coalesce((SELECT jsonb_agg(storage ORDER BY day) FROM storage),'[]'),
            'features',jsonb_build_object(
               'workspaces',(SELECT count(*) FROM public.workspaces),
               'workspace_comments',(SELECT count(*) FROM public.workspace_comments),
               'support_tickets',(SELECT count(*) FROM public.support_tickets),
               'conversations',(SELECT count(*) FROM public.conversations),
               'messages',(SELECT count(*) FROM public.messages),
               'study_materials',(SELECT count(*) FROM public.study_materials),
               'exams',(SELECT count(*) FROM public.exam_attempts),
               'flashcards',(SELECT count(*) FROM public.flashcards)))
        FROM activity,conversions,indexing,latency,spend);
        PERFORM set_config('documind.operation', coalesce(prev, ''), true);
        RETURN result;
        END $$""")
    op.execute("REVOKE ALL ON FUNCTION public.dm_management_report() FROM PUBLIC")
    for role in ("documind_app","documind_web"):
        op.execute(f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
          GRANT EXECUTE ON FUNCTION public.dm_management_report() TO {role};
        END IF; END $$""")


def downgrade():
    op.execute("DROP FUNCTION public.dm_management_report()")
    for table in TABLES:
        op.execute(f"DROP POLICY dm_reporting_read ON public.{table}")
