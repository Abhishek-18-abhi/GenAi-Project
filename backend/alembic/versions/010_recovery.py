"""Allow the scheduler to claim overdue job identifiers without broad RLS access."""

from alembic import op

revision = "010"
down_revision = "009"


def upgrade():
    op.execute("""CREATE FUNCTION public.dm_claim_notifications()
    RETURNS TABLE(user_id uuid,document_id uuid)
    LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
    WITH due AS (
        SELECT j.id FROM public.ingestion_jobs j
        WHERE ((j.state='pending' AND j.available_at<=now()) OR
               (j.state='processing' AND j.expires_at<=now()))
        AND (j.notified_at IS NULL OR j.notified_at<now()-interval '60 seconds')
        ORDER BY j.notified_at NULLS FIRST,j.available_at,j.id
        LIMIT 48 FOR UPDATE SKIP LOCKED
    )
    UPDATE public.ingestion_jobs AS j SET notified_at=now() FROM due
    WHERE j.id=due.id RETURNING j.user_id,j.document_id
    $$""")
    op.execute("REVOKE ALL ON FUNCTION public.dm_claim_notifications() FROM PUBLIC")
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM pg_roles WHERE rolname='documind_web') THEN
        GRANT EXECUTE ON FUNCTION public.dm_claim_notifications() TO documind_web;
        END IF; END $$""")


def downgrade():
    op.execute("DROP FUNCTION public.dm_claim_notifications()")
