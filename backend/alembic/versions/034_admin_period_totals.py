"""Return period totals without granting the web role access to other accounts' contents."""

from alembic import op

revision = "034"
down_revision = "033"

SIGNATURE = "public.dm_period_totals(date,date)"


def upgrade():
    op.execute("""CREATE POLICY dm_payment_totals ON public.payments FOR SELECT
        TO CURRENT_USER USING (current_setting('documind.operation',true)='management_report'
          AND EXISTS (SELECT FROM public.users WHERE id=public.dm_uid()
                      AND role='admin' AND NOT suspended))""")
    op.execute("""CREATE FUNCTION public.dm_period_totals(lo date, hi date)
        RETURNS TABLE(uploads bigint, questions bigint, activated bigint, converted bigint)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog
        SET timezone='UTC' AS $$
        DECLARE prev text := current_setting('documind.operation',true);
        BEGIN
          IF NOT EXISTS (SELECT FROM public.users WHERE id=public.dm_uid()
                         AND role='admin' AND NOT suspended)
             OR lo IS NULL OR hi IS NULL OR hi<lo OR hi-lo>366 THEN RETURN; END IF;
          -- Neon restricts custom function SET clauses. Scope the flag as in revision 029.
          PERFORM set_config('documind.operation','management_report',true);
          RETURN QUERY SELECT
            (SELECT count(*) FROM public.documents
              WHERE created_at>=lo AND created_at<hi+1),
            (SELECT count(*) FROM public.messages
              WHERE role='user' AND created_at>=lo AND created_at<hi+1),
            (SELECT count(*) FROM public.users u
              WHERE u.created_at>=lo AND u.created_at<hi+1
                AND EXISTS (SELECT FROM public.documents d WHERE d.user_id=u.id AND d.created_at<hi+1)),
            (SELECT count(*) FROM (
               SELECT user_id FROM public.payments
                WHERE provider='razorpay' AND status='captured' AND amount_minor>0
                GROUP BY user_id HAVING min(created_at)>=lo AND min(created_at)<hi+1
            ) first_payments);
          PERFORM set_config('documind.operation',coalesce(prev,''),true);
        END $$""")
    op.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC")
    for role in ("documind_app", "documind_web"):
        op.execute(f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
          GRANT EXECUTE ON FUNCTION {SIGNATURE} TO {role};
        END IF; END $$""")


def downgrade():
    op.execute(f"DROP FUNCTION {SIGNATURE}")
    op.execute("DROP POLICY dm_payment_totals ON public.payments")
