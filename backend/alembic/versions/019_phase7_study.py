"""Phase 7 student and examination mode tables with strict FORCE RLS."""

from alembic import op

revision = "019"
down_revision = "018"

SELF = "user_id = (SELECT public.dm_uid())"
TABLES = ("study_materials", "flashcards", "exam_attempts", "study_plans")
ROLES = ("documind_app", "documind_web")


def upgrade() -> None:
    op.execute(
        """CREATE TABLE public.study_materials (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            document_id uuid REFERENCES public.documents(id) ON DELETE SET NULL,
            kind text NOT NULL CHECK (kind IN (
                'notes','concepts','definitions','formulas','mindmap',
                'revision','beginner','advanced','marks','syllabus_map','pyq_analysis'
            )),
            title text NOT NULL,
            content jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute(
        "CREATE INDEX study_materials_user_kind_created_idx ON public.study_materials (user_id, kind, created_at DESC)"
    )

    op.execute(
        """CREATE TABLE public.flashcards (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            document_id uuid NOT NULL REFERENCES public.documents(id) ON DELETE CASCADE,
            prompt text NOT NULL,
            answer text NOT NULL,
            evidence text NOT NULL DEFAULT '',
            page_number integer NOT NULL CHECK (page_number >= 1),
            ease numeric(4,2) NOT NULL DEFAULT 2.50,
            interval_days integer NOT NULL DEFAULT 1,
            repetitions integer NOT NULL DEFAULT 0,
            due_at timestamptz NOT NULL DEFAULT now(),
            created_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute(
        "CREATE INDEX flashcards_user_due_idx ON public.flashcards (user_id, due_at)"
    )

    op.execute(
        """CREATE TABLE public.exam_attempts (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            document_id uuid REFERENCES public.documents(id) ON DELETE SET NULL,
            mode text NOT NULL CHECK (mode IN ('mock','mcq','short','descriptive','viva')),
            title text NOT NULL,
            questions jsonb NOT NULL DEFAULT '[]'::jsonb,
            answers jsonb NOT NULL DEFAULT '{}'::jsonb,
            score numeric(5,2) NOT NULL DEFAULT 0,
            total integer NOT NULL DEFAULT 0,
            duration_seconds integer NOT NULL DEFAULT 0,
            weak_topics text[] NOT NULL DEFAULT '{}',
            created_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute(
        "CREATE INDEX exam_attempts_user_created_idx ON public.exam_attempts (user_id, created_at DESC)"
    )

    op.execute(
        """CREATE TABLE public.study_plans (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            subject text NOT NULL,
            exam_date date,
            daily_goal_minutes integer NOT NULL DEFAULT 45 CHECK (daily_goal_minutes BETWEEN 10 AND 600),
            topics jsonb NOT NULL DEFAULT '[]'::jsonb,
            completed_topics text[] NOT NULL DEFAULT '{}',
            streak_days integer NOT NULL DEFAULT 0,
            last_studied_on date,
            created_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute(
        "CREATE INDEX study_plans_user_exam_date_idx ON public.study_plans (user_id, exam_date)"
    )

    for table in TABLES:
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        if table == "flashcards":
            check = (
                f"{SELF} AND EXISTS (SELECT FROM public.documents d "
                f"WHERE d.id = document_id AND d.user_id = (SELECT public.dm_uid()))"
            )
        elif table in ("study_materials", "exam_attempts"):
            check = (
                f"{SELF} AND (document_id IS NULL OR EXISTS (SELECT FROM public.documents d "
                f"WHERE d.id = document_id AND d.user_id = (SELECT public.dm_uid())))"
            )
        else:
            check = SELF
        op.execute(
            f"CREATE POLICY tenant ON public.{table} USING ({SELF}) WITH CHECK ({check})"
        )
        op.execute(f"REVOKE ALL ON public.{table} FROM PUBLIC")

    for role in ROLES:
        op.execute(
            f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
                REVOKE ALL ON public.study_materials, public.flashcards, public.exam_attempts, public.study_plans FROM {role};
                GRANT SELECT, INSERT, UPDATE, DELETE ON public.study_materials, public.flashcards, public.exam_attempts, public.study_plans TO {role};
                END IF; END $$"""
        )


def downgrade() -> None:
    for role in ROLES:
        op.execute(
            f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
                REVOKE ALL ON public.study_materials, public.flashcards, public.exam_attempts, public.study_plans FROM {role};
                END IF; END $$"""
        )

    for table in ("study_plans", "exam_attempts", "flashcards", "study_materials"):
        op.execute(f"DROP POLICY IF EXISTS tenant ON public.{table}")
        op.execute(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY")
        op.execute(f"DROP TABLE IF EXISTS public.{table}")
