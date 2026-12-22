"""Account erasure and anonymous service budget carryover."""

from alembic import op

revision = "009"
down_revision = "008"


def upgrade():
    op.execute("""CREATE TABLE public.erased_usage (
        month date PRIMARY KEY, tokens bigint NOT NULL, micros bigint NOT NULL)""")
    op.execute("""CREATE FUNCTION public.dm_erase(actor uuid, session_id uuid, expected_subject text)
        RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE subject text; mail text;
        BEGIN
          IF actor IS DISTINCT FROM nullif(current_setting('documind.uid',true),'')::uuid
            THEN RETURN 'expired'; END IF;
          SELECT u.neon_id,u.email INTO subject,mail FROM public.users u
            JOIN public.sessions s ON s.user_id=u.id
            WHERE u.id=actor AND s.id=session_id AND s.expires_at>now()
            AND public.dm_session_ok(actor,s.created_at) FOR UPDATE OF u,s;
          IF NOT FOUND OR subject IS DISTINCT FROM expected_subject THEN RETURN 'expired'; END IF;
          PERFORM 1 FROM public.subscriptions WHERE user_id=actor FOR UPDATE;
          IF EXISTS(SELECT 1 FROM public.subscriptions WHERE user_id=actor
             AND status IN ('active','pending')) THEN RETURN 'subscription'; END IF;
          PERFORM pg_advisory_xact_lock(740061);
          INSERT INTO public.erased_usage AS e(month,tokens,micros)
            SELECT date_trunc('month',now() AT TIME ZONE 'UTC')::date,sum(tokens),sum(micros)
            FROM public.ai_charges WHERE user_id=actor AND created_at>=date_trunc('month',now(),'UTC')
            HAVING count(*)>0 ON CONFLICT(month) DO UPDATE SET
            tokens=e.tokens+excluded.tokens,micros=e.micros+excluded.micros;
          DELETE FROM public.payment_events p USING public.subscriptions s
            WHERE s.user_id=actor AND p.external_id=s.external_id;
          DELETE FROM public.audit_logs WHERE user_id=actor;
          DELETE FROM public.documents WHERE user_id=actor;
          DELETE FROM public.ai_charges WHERE user_id=actor;
          IF subject IS NOT NULL THEN
            DELETE FROM neon_auth."user" WHERE id=subject::uuid AND lower(email)=lower(mail);
            IF NOT FOUND THEN RAISE EXCEPTION 'Identity changed'; END IF;
            DELETE FROM neon_auth.verification WHERE lower(identifier) IN
              ('email-verification-otp-'||lower(mail),'forget-password-otp-'||lower(mail),
               'sign-in-otp-'||lower(mail),'email-verification-'||lower(mail));
          END IF;
          DELETE FROM public.users WHERE id=actor;
          RETURN 'deleted';
        END $$""")
    op.execute("REVOKE ALL ON FUNCTION public.dm_erase(uuid,uuid,text) FROM PUBLIC")
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM pg_roles WHERE rolname='documind_web') THEN
        GRANT EXECUTE ON FUNCTION public.dm_erase(uuid,uuid,text) TO documind_web;
        GRANT SELECT ON public.erased_usage TO documind_web;
        END IF; END $$""")


def downgrade():
    op.execute("DROP FUNCTION public.dm_erase(uuid,uuid,text)")
    op.execute("DROP TABLE public.erased_usage")
