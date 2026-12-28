"""Owner-confirmed admin revocation without granting the application UPDATE(role)."""

from alembic import op

revision = "036"
down_revision = "035"
SIGNATURE = "public.dm_revoke_admin(uuid,uuid)"


def upgrade():
    op.execute("""CREATE FUNCTION public.dm_revoke_admin(owner_sid uuid, target_uid uuid)
        RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE previous_rank text;
        BEGIN
            PERFORM 1 FROM public.users u JOIN public.sessions s ON s.user_id=u.id
              WHERE u.id=public.dm_uid() AND u.role='admin' AND NOT u.suspended
              AND u.admin_role='owner'
              AND s.id=owner_sid AND s.expires_at>now()
              AND s.admin_step_up_at BETWEEN now()-interval '10 minutes' AND now()
              FOR SHARE OF u,s;
            IF NOT FOUND THEN RETURN NULL; END IF;
            SELECT admin_role INTO previous_rank FROM public.users
              WHERE id=target_uid AND id<>public.dm_uid() AND role='admin'
              AND admin_role IN ('admin','support','viewer') FOR UPDATE;
            IF NOT FOUND THEN RETURN NULL; END IF;
            UPDATE public.users SET role='user', admin_role=NULL WHERE id=target_uid;
            DELETE FROM public.sessions WHERE user_id=target_uid;
            RETURN previous_rank;
        END $$""")
    op.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC")
    for role in ("documind_app", "documind_web"):
        op.execute(f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
          GRANT EXECUTE ON FUNCTION {SIGNATURE} TO {role};
        END IF; END $$""")


def downgrade():
    op.execute(f"DROP FUNCTION {SIGNATURE}")
