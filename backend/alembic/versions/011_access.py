"""Opt-in read-only workspaces and scoped developer credentials."""

from alembic import op

revision = "011"
down_revision = "010"


def upgrade():
    for sql in [
        """CREATE TABLE workspaces (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(), owner_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
          name text NOT NULL CHECK(length(name) BETWEEN 1 AND 80), UNIQUE(owner_id,id))""",
        """CREATE TABLE workspace_members (
          workspace_id uuid NOT NULL, owner_id uuid NOT NULL, user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
          accepted boolean NOT NULL DEFAULT false, PRIMARY KEY(workspace_id,user_id), CHECK(owner_id<>user_id),
          FOREIGN KEY(owner_id,workspace_id) REFERENCES workspaces(owner_id,id) ON DELETE CASCADE)""",
        "CREATE INDEX workspace_members_user ON workspace_members(user_id)",
        """CREATE TABLE workspace_docs (
          workspace_id uuid NOT NULL, owner_id uuid NOT NULL, document_id uuid NOT NULL,
          PRIMARY KEY(workspace_id,document_id),
          FOREIGN KEY(owner_id,workspace_id) REFERENCES workspaces(owner_id,id) ON DELETE CASCADE,
          FOREIGN KEY(owner_id,document_id) REFERENCES documents(user_id,id) ON DELETE CASCADE)""",
        "CREATE INDEX workspace_docs_document ON workspace_docs(document_id)",
        """CREATE TABLE developer_keys (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),owner_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
          name text NOT NULL CHECK(length(name) BETWEEN 1 AND 60), digest text UNIQUE NOT NULL,
          scope text NOT NULL CHECK(scope IN ('metadata','pages')),created_at timestamptz NOT NULL DEFAULT now(),
          expires_at timestamptz NOT NULL,last_used timestamptz, calls bigint NOT NULL DEFAULT 0)""",
        "CREATE INDEX developer_keys_owner ON developer_keys(owner_id)",
    ]:
        op.execute(sql)
    actor = "nullif(current_setting('documind.uid',true),'')::uuid"
    for table in (
        "workspaces",
        "workspace_members",
        "workspace_docs",
        "developer_keys",
    ):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY owner ON {table} USING(owner_id={actor}) WITH CHECK(owner_id={actor})"
        )
    op.execute(
        f"CREATE POLICY mine ON workspace_members FOR SELECT USING(user_id={actor})"
    )
    op.execute(
        f"CREATE POLICY respond ON workspace_members FOR UPDATE USING(user_id={actor}) WITH CHECK(user_id={actor})"
    )
    op.execute(
        f"CREATE POLICY leave_space ON workspace_members FOR DELETE USING(user_id={actor})"
    )
    op.execute(f"""CREATE POLICY invited ON workspaces FOR SELECT USING(
        EXISTS(SELECT FROM workspace_members m WHERE m.workspace_id=workspaces.id AND m.user_id={actor}))""")
    # These functions return only bounded text or metadata. Private document policies remain unchanged.
    op.execute(f"""CREATE FUNCTION public.dm_shared(w uuid, d uuid, p int)
        RETURNS TABLE(id uuid,filename text,page_count int,content text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
        SELECT f.id,f.filename,f.page_count,t.content
        FROM public.workspace_docs x JOIN public.documents f ON f.id=x.document_id AND f.user_id=x.owner_id
        LEFT JOIN public.document_pages t ON t.document_id=f.id AND t.user_id=x.owner_id AND t.page_number=p AND d=f.id
        WHERE x.workspace_id=w AND f.status='ready'
        AND ((d IS NULL AND p IS NULL) OR (d=f.id AND t.page_number=p))
        AND (x.owner_id={actor} OR EXISTS(SELECT FROM public.workspace_members m WHERE
          m.workspace_id=w AND m.user_id={actor} AND m.accepted))
        ORDER BY f.filename,f.id LIMIT 100
        $$""")
    op.execute("""CREATE FUNCTION public.dm_key(secret text, pages boolean)
        RETURNS uuid LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
        UPDATE public.developer_keys k SET last_used=now(),calls=calls+1
        WHERE k.digest=secret AND k.expires_at>now() AND (NOT pages OR k.scope='pages')
        AND public.dm_session_ok(k.owner_id,k.created_at) RETURNING k.owner_id
        $$""")
    op.execute(
        "REVOKE ALL ON FUNCTION public.dm_shared(uuid,uuid,int), public.dm_key(text,boolean) FROM PUBLIC"
    )
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM pg_roles WHERE rolname='documind_web') THEN
        GRANT SELECT,INSERT,DELETE ON workspaces,workspace_members,workspace_docs,developer_keys TO documind_web;
        GRANT UPDATE(accepted) ON workspace_members TO documind_web;
        GRANT EXECUTE ON FUNCTION public.dm_shared(uuid,uuid,int),public.dm_key(text,boolean) TO documind_web;
        END IF; END $$""")


def downgrade():
    op.execute(
        "DROP FUNCTION public.dm_shared(uuid,uuid,int),public.dm_key(text,boolean)"
    )
    op.execute("DROP TABLE workspace_docs,developer_keys")
    op.execute("DROP POLICY invited ON workspaces")
    op.execute("DROP TABLE workspace_members,workspaces")
