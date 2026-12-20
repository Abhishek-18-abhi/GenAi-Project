"""Private temporary bytes for resumable, size-bound uploads."""

from alembic import op

revision = "006"
down_revision = "005"


def upgrade():
    op.execute(
        "ALTER TABLE upload_intents ADD content bytea NOT NULL DEFAULT ''::bytea"
    )
    op.execute("""CREATE FUNCTION dm_cleanup() RETURNS void LANGUAGE sql SECURITY DEFINER
    SET search_path=pg_catalog,public AS $$ DELETE FROM public.upload_intents WHERE id IN
    (SELECT id FROM public.upload_intents WHERE expires_at<now() LIMIT 100 FOR UPDATE SKIP LOCKED) $$""")
    op.execute("REVOKE ALL ON FUNCTION dm_cleanup() FROM PUBLIC")
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM pg_roles WHERE rolname='documind_web') THEN
    GRANT EXECUTE ON FUNCTION dm_cleanup() TO documind_web; END IF; END $$""")


def downgrade():
    op.execute("DROP FUNCTION dm_cleanup()")
    op.execute("ALTER TABLE upload_intents DROP COLUMN content")
