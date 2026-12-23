"""Remove developer API credentials and their authorization function."""

from alembic import op

revision = "012"
down_revision = "011"


def upgrade():
    op.execute("DROP FUNCTION public.dm_key(text,boolean)")
    op.execute("DROP TABLE public.developer_keys")


def downgrade():
    op.execute(
        """CREATE TABLE public.developer_keys (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          owner_id uuid NOT NULL REFERENCES public.users ON DELETE CASCADE,
          name text NOT NULL CHECK(length(name) BETWEEN 1 AND 60),
          digest text UNIQUE NOT NULL,
          scope text NOT NULL CHECK(scope IN ('metadata','pages')),
          created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL,
          last_used timestamptz, calls bigint NOT NULL DEFAULT 0)"""
    )
    op.execute(
        "CREATE INDEX developer_keys_owner ON public.developer_keys(owner_id)"
    )
    actor = "nullif(current_setting('documind.uid',true),'')::uuid"
    op.execute("ALTER TABLE public.developer_keys ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY owner ON public.developer_keys USING(owner_id={actor}) WITH CHECK(owner_id={actor})"
    )
    op.execute("""CREATE FUNCTION public.dm_key(secret text, pages boolean)
        RETURNS uuid LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
        UPDATE public.developer_keys k SET last_used=now(),calls=calls+1
        WHERE k.digest=secret AND k.expires_at>now() AND (NOT pages OR k.scope='pages')
        AND public.dm_session_ok(k.owner_id,k.created_at) RETURNING k.owner_id
        $$""")
    op.execute("REVOKE ALL ON FUNCTION public.dm_key(text,boolean) FROM PUBLIC")
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM pg_roles WHERE rolname='documind_web') THEN
        GRANT SELECT,INSERT,DELETE ON public.developer_keys TO documind_web;
        GRANT EXECUTE ON FUNCTION public.dm_key(text,boolean) TO documind_web;
        END IF; END $$""")
