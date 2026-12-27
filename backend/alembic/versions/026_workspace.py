"""Scope sharing, discussions, knowledge retrieval and ownership changes."""

from alembic import op

revision = "026"
down_revision = "025"

ACTIVE = """EXISTS (SELECT FROM public.workspace_members m WHERE
 m.workspace_id={table}.workspace_id AND m.user_id=public.dm_uid() AND m.accepted
 AND (m.expires_at IS NULL OR m.expires_at>now()) {extra})"""
MANAGER = "AND m.role='admin'"
VISIBLE = """AND (m.role='admin' OR (workspace_docs.approval_status='approved'
 AND (workspace_docs.minimum_role='viewer' OR
 (workspace_docs.minimum_role='editor' AND m.role='editor'))))"""
SHARED_CHECK = """ AND f.deleted_at IS NULL AND (x.owner_id=public.dm_uid() OR EXISTS (
 SELECT FROM public.workspace_members v WHERE v.workspace_id=w AND v.user_id=public.dm_uid()
 AND v.accepted AND (v.expires_at IS NULL OR v.expires_at>now())
 AND (v.role='admin' OR (x.approval_status='approved' AND
 (x.minimum_role='viewer' OR (x.minimum_role='editor' AND v.role='editor'))))))"""


def shared(up):
    body = (
        op.get_bind()
        .exec_driver_sql(
            "SELECT pg_get_functiondef('public.dm_shared(uuid,uuid,int)'::regprocedure)"
        )
        .scalar_one()
    )
    marker = "AND f.status='ready'"
    if (marker if up else marker + SHARED_CHECK) not in body:
        raise RuntimeError("Unexpected dm_shared definition")
    op.execute(
        body.replace(marker, marker + SHARED_CHECK)
        if up
        else body.replace(SHARED_CHECK, "")
    )


def upgrade():
    execute = op.execute
    execute("""ALTER TABLE public.workspace_docs ADD COLUMN minimum_role text NOT NULL
      DEFAULT 'viewer' CHECK(minimum_role IN ('admin','editor','viewer')),
      ADD COLUMN department text CHECK(length(department)<=120)""")
    execute("""ALTER TABLE public.workspace_members ADD CONSTRAINT member_not_owner
        CHECK(role<>'owner') NOT VALID""")
    execute("""ALTER TABLE public.workspace_comments
      DROP CONSTRAINT workspace_comments_document_id_fkey,
      ADD CONSTRAINT discussion_document FOREIGN KEY(workspace_id,document_id)
      REFERENCES public.workspace_docs(workspace_id,document_id) ON DELETE CASCADE NOT VALID,
      ADD COLUMN kind text NOT NULL DEFAULT 'comment' CHECK(kind IN ('note','comment','annotation')),
      ADD COLUMN page_number int CHECK(page_number>0),
      ADD COLUMN parent_id uuid REFERENCES public.workspace_comments(id) ON DELETE CASCADE""")
    execute("CREATE INDEX discussion_parent ON public.workspace_comments(parent_id)")
    execute("""ALTER TABLE public.workspace_members
      DROP CONSTRAINT workspace_members_owner_id_workspace_id_fkey,
      ADD CONSTRAINT workspace_members_owner_id_workspace_id_fkey
      FOREIGN KEY(owner_id,workspace_id) REFERENCES public.workspaces(owner_id,id)
      ON DELETE CASCADE ON UPDATE CASCADE""")
    execute("""CREATE POLICY admin_settings ON public.workspaces FOR UPDATE USING (
      EXISTS (SELECT FROM public.workspace_members m WHERE m.workspace_id=workspaces.id
      AND m.user_id=public.dm_uid() AND m.accepted AND m.role='admin'
      AND (m.expires_at IS NULL OR m.expires_at>now())))""")
    execute(f"""CREATE POLICY member_read ON public.workspace_docs FOR SELECT USING (
      {ACTIVE.format(table="workspace_docs", extra=VISIBLE)})""")
    execute(f"""CREATE POLICY admin_approval ON public.workspace_docs FOR UPDATE USING (
      {ACTIVE.format(table="workspace_docs", extra=MANAGER)})""")
    for table, prefix in [
        ("workspace_comments", "ws_comments"),
        ("workspace_activity", "ws_activity"),
    ]:
        predicate = f"""(EXISTS (SELECT FROM public.workspaces w WHERE w.id={table}.workspace_id
        AND w.owner_id=public.dm_uid()) OR {ACTIVE.format(table=table, extra="")})"""
        actor = "actor_id"
        if table == "workspace_comments":
            actor = "user_id"
            predicate += """ AND (document_id IS NULL OR EXISTS (SELECT FROM public.workspace_docs d
                WHERE d.document_id=workspace_comments.document_id
                AND d.workspace_id=workspace_comments.workspace_id))"""
        execute(f"ALTER POLICY {prefix}_select ON public.{table} USING ({predicate})")
        execute(f"""ALTER POLICY {prefix}_insert ON public.{table}
            WITH CHECK ({actor}=public.dm_uid() AND {predicate})""")
    execute("""CREATE FUNCTION public.dm_member_guard() RETURNS trigger LANGUAGE plpgsql
      SET search_path=pg_catalog AS $$ BEGIN
      IF OLD.user_id=public.dm_uid() AND
        (OLD.role<>NEW.role OR (OLD.expires_at IS DISTINCT FROM NEW.expires_at AND NOT
         (NOT OLD.accepted AND NEW.accepted AND NEW.expires_at IS NULL))
         OR (NOT OLD.accepted AND OLD.expires_at<=now()))
      THEN RAISE EXCEPTION 'Invalid membership change' USING ERRCODE='42501'; END IF;
      RETURN NEW; END $$""")
    execute(
        "CREATE TRIGGER guard_member BEFORE UPDATE ON public.workspace_members FOR EACH ROW EXECUTE FUNCTION public.dm_member_guard()"
    )
    shared(True)
    scoped = (
        op.get_bind()
        .exec_driver_sql(
            "SELECT NOT (rolsuper OR rolbypassrls) FROM pg_roles WHERE rolname=current_user"
        )
        .scalar_one()
    )
    transfer = "PERFORM set_config('documind.operation','handover',true);" if scoped else ""
    search = "PERFORM set_config('documind.operation','shared',true);" if scoped else ""
    notice = "PERFORM set_config('documind.operation','mention',true);" if scoped else ""
    for table in ("workspaces", "workspace_members"):
        execute(f"""CREATE POLICY handover ON public.{table} TO CURRENT_USER
             USING(current_setting('documind.operation',true)='handover')""")
    execute(f"""CREATE FUNCTION public.dm_handover(w uuid, target uuid) RETURNS boolean
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
      DECLARE actor uuid := public.dm_uid();
      BEGIN
        {transfer}
        PERFORM 1 FROM public.workspaces WHERE id=w AND owner_id=actor FOR UPDATE;
        IF NOT FOUND THEN RETURN false; END IF;
        PERFORM 1 FROM public.users WHERE id=target AND NOT suspended FOR UPDATE;
        IF NOT FOUND OR (SELECT count(*) FROM public.workspaces WHERE owner_id=target)>=10
           OR EXISTS (SELECT FROM public.workspace_docs WHERE workspace_id=w) THEN RETURN false; END IF;
        DELETE FROM public.workspace_members WHERE workspace_id=w AND user_id=target
          AND accepted AND (expires_at IS NULL OR expires_at>now());
        IF NOT FOUND THEN RETURN false; END IF;
        UPDATE public.workspaces SET owner_id=target WHERE id=w;
        INSERT INTO public.workspace_members(workspace_id,owner_id,user_id,accepted,role)
          VALUES(w,target,actor,true,'admin');
        RETURN true;
      END $$""")
    execute(f"""CREATE FUNCTION public.dm_workspace_search(w uuid, q text, dept text)
      RETURNS TABLE(document_id uuid,filename text,page_number int,excerpt text)
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
      #variable_conflict use_column
      BEGIN
        {search}
        RETURN QUERY
        WITH hits AS (
          SELECT f.id,f.filename,t.page_number,t.content,websearch_to_tsquery('english',left(q,300)) query
          FROM public.dm_shared(w,NULL,NULL) f JOIN public.workspace_docs d
          ON d.workspace_id=w AND d.document_id=f.id JOIN public.document_pages t ON t.document_id=f.id
          AND t.user_id=d.owner_id WHERE dept IS NULL OR d.department=dept
        )
        SELECT id,filename,page_number,ts_headline('english',content,query,'MaxWords=60,MinWords=15')
        FROM hits WHERE to_tsvector('english',content) @@ query
        ORDER BY ts_rank_cd(to_tsvector('english',content),query) DESC,id,page_number LIMIT 10;
      END $$""")
    execute("""CREATE POLICY mention ON public.notifications FOR INSERT TO CURRENT_USER
      WITH CHECK (pg_trigger_depth()>0 AND current_setting('documind.operation',true)='mention'
      AND kind='system')""")
    execute("""CREATE POLICY mention_targets ON public.workspace_members FOR SELECT TO CURRENT_USER
      USING (pg_trigger_depth()>0 AND current_setting('documind.operation',true)='mention')""")
    execute(f"""CREATE FUNCTION public.dm_mentions() RETURNS trigger LANGUAGE plpgsql
      SECURITY DEFINER SET search_path=pg_catalog AS $$
      DECLARE n int;
      BEGIN
        {notice}
        IF cardinality(NEW.mentions)=0 THEN RETURN NULL; END IF;
        INSERT INTO public.notifications(user_id,kind,title,body)
          SELECT a.id,'system','Workspace mention','Open Workspaces to read the discussion.'
          FROM public.users a JOIN public.workspaces w ON w.id=NEW.workspace_id
          LEFT JOIN public.workspace_members m ON m.workspace_id=w.id AND m.user_id=a.id
          LEFT JOIN public.workspace_docs d ON d.workspace_id=w.id AND d.document_id=NEW.document_id
          WHERE lower(a.email)=ANY(NEW.mentions) AND a.id<>NEW.user_id
          AND (a.id=w.owner_id OR (m.accepted AND (m.expires_at IS NULL OR m.expires_at>now())
            AND (NEW.document_id IS NULL OR m.role='admin' OR (d.approval_status='approved'
            AND (d.minimum_role='viewer' OR (d.minimum_role='editor' AND m.role='editor'))))));
        GET DIAGNOSTICS n=ROW_COUNT;
        IF n<>cardinality(NEW.mentions) THEN RAISE EXCEPTION 'Invalid mention' USING ERRCODE='23514'; END IF;
        RETURN NULL;
      END $$""")
    execute(
        "CREATE TRIGGER mentions AFTER INSERT ON public.workspace_comments FOR EACH ROW EXECUTE FUNCTION public.dm_mentions()"
    )
    execute("REVOKE ALL ON FUNCTION public.dm_mentions() FROM PUBLIC")
    funcs = "public.dm_handover(uuid,uuid),public.dm_workspace_search(uuid,text,text)"
    execute(f"REVOKE ALL ON FUNCTION {funcs} FROM PUBLIC")
    for role in ("documind_app", "documind_web"):
        execute(f"""DO $$ BEGIN IF EXISTS(SELECT FROM pg_roles WHERE rolname='{role}') THEN
            GRANT EXECUTE ON FUNCTION {funcs} TO {role};
            GRANT UPDATE(minimum_role,department) ON public.workspace_docs TO {role};
            REVOKE UPDATE(owner_id) ON public.workspaces FROM {role};
            REVOKE UPDATE(owner_id) ON public.workspace_docs FROM {role};
            REVOKE UPDATE(owner_id) ON public.workspace_members FROM {role};
        END IF; END $$""")


def downgrade():
    # A rollback would silently publish restricted shares via the old page reader.
    raise RuntimeError(
        "Restore the pre-026 snapshot to retain workspace confidentiality."
    )
