"""Owner-confirmed promotion without granting the application UPDATE(role)."""

from alembic import op

revision = "035"
down_revision = "034"
SIGNATURE = "public.dm_promote_admin(uuid,text)"


def upgrade():
    op.execute("""CREATE FUNCTION public.dm_promote_admin(owner_sid uuid, target_email text)
        RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE promoted uuid;
        BEGIN
            PERFORM 1 FROM public.users u JOIN public.sessions s ON s.user_id=u.id
              WHERE u.id=public.dm_uid() AND u.role='admin' AND NOT u.suspended
              AND u.admin_role='owner'
              AND s.id=owner_sid AND s.expires_at>now()
              AND s.admin_step_up_at BETWEEN now()-interval '10 minutes' AND now()
              FOR SHARE OF u,s;
            IF NOT FOUND THEN RETURN NULL; END IF;
            UPDATE public.users SET role='admin', admin_role='admin'
              WHERE lower(email)=lower(target_email) AND verified_at IS NOT NULL
              AND NOT suspended AND role='user' AND id<>public.dm_uid()
              RETURNING id INTO promoted;
            IF promoted IS NOT NULL THEN
                DELETE FROM public.sessions WHERE user_id=promoted;
            END IF;
            RETURN promoted;
        END $$""")
    op.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC")
    for role in ("documind_app", "documind_web"):
        op.execute(f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
          GRANT EXECUTE ON FUNCTION {SIGNATURE} TO {role};
        END IF; END $$""")


def downgrade():
    op.execute(f"DROP FUNCTION {SIGNATURE}")
