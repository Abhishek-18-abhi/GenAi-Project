"""Phase 6 productivity tables, organization columns, and user preferences."""

from alembic import op

revision = "018"
down_revision = "017"

SELF = "user_id = (SELECT public.dm_uid())"
TABLES = ("folders", "annotations", "notifications")
ROLES = ("documind_app", "documind_web")


def upgrade() -> None:
    op.execute(
        """CREATE TABLE public.folders (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            parent_id uuid REFERENCES public.folders(id) ON DELETE CASCADE,
            kind text NOT NULL CHECK (kind IN ('document','chat')),
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
            created_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute(
        "CREATE INDEX folders_user_kind_parent_idx ON public.folders (user_id, kind, parent_id)"
    )

    op.execute(
        """CREATE TABLE public.annotations (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            document_id uuid NOT NULL REFERENCES public.documents(id) ON DELETE CASCADE,
            page_number integer NOT NULL CHECK (page_number >= 1),
            kind text NOT NULL CHECK (kind IN ('note','bookmark','saved_passage')),
            content text NOT NULL DEFAULT '',
            quote text NOT NULL DEFAULT '',
            created_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute(
        "CREATE INDEX annotations_user_doc_page_idx ON public.annotations (user_id, document_id, page_number)"
    )

    op.execute(
        """CREATE TABLE public.notifications (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            kind text NOT NULL CHECK (kind IN ('indexing','invitation','plan','system')),
            title text NOT NULL,
            body text NOT NULL DEFAULT '',
            read_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute(
        "CREATE INDEX notifications_user_read_created_idx ON public.notifications (user_id, read_at, created_at DESC)"
    )

    for table in TABLES:
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        check = SELF
        if table == "annotations":
            check = (
                f"{SELF} AND EXISTS (SELECT FROM public.documents d "
                f"WHERE d.id = document_id AND d.user_id = (SELECT public.dm_uid()))"
            )
        op.execute(
            f"CREATE POLICY tenant ON public.{table} USING ({SELF}) WITH CHECK ({check})"
        )
        op.execute(f"REVOKE ALL ON public.{table} FROM PUBLIC")

    op.execute(
        """ALTER TABLE public.documents
            ADD COLUMN folder_id uuid REFERENCES public.folders(id) ON DELETE SET NULL,
            ADD COLUMN tags text[] NOT NULL DEFAULT '{}',
            ADD COLUMN category text,
            ADD COLUMN is_favorite boolean NOT NULL DEFAULT false,
            ADD COLUMN last_opened_at timestamptz,
            ADD COLUMN last_page integer NOT NULL DEFAULT 1 CHECK (last_page >= 1),
            ADD COLUMN deleted_at timestamptz"""
    )
    op.execute(
        "CREATE INDEX documents_user_deleted_created_idx ON public.documents (user_id, deleted_at, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX documents_user_checksum_idx ON public.documents (user_id, checksum)"
    )

    op.execute(
        """ALTER TABLE public.conversations
            ADD COLUMN folder_id uuid REFERENCES public.folders(id) ON DELETE SET NULL,
            ADD COLUMN is_pinned boolean NOT NULL DEFAULT false"""
    )

    op.execute(
        """ALTER TABLE public.messages
            ADD COLUMN is_saved boolean NOT NULL DEFAULT false,
            ADD COLUMN feedback text CHECK (feedback IS NULL OR feedback IN ('up','down')),
            ADD COLUMN latency_ms integer"""
    )

    op.execute(
        """ALTER TABLE public.users
            ADD COLUMN preferences jsonb NOT NULL DEFAULT '{}'::jsonb,
            ADD COLUMN avatar_data text"""
    )

    for role in ROLES:
        op.execute(
            f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
                REVOKE ALL ON public.folders, public.annotations, public.notifications FROM {role};
                GRANT SELECT, INSERT, UPDATE, DELETE ON public.folders, public.annotations, public.notifications TO {role};
                GRANT SELECT (preferences, avatar_data), UPDATE (preferences, avatar_data) ON public.users TO {role};
                END IF; END $$"""
        )


def downgrade() -> None:
    for role in ROLES:
        op.execute(
            f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN
                REVOKE SELECT (preferences, avatar_data), UPDATE (preferences, avatar_data) ON public.users FROM {role};
                REVOKE ALL ON public.folders, public.annotations, public.notifications FROM {role};
                END IF; END $$"""
        )

    op.execute(
        """ALTER TABLE public.users
            DROP COLUMN IF EXISTS avatar_data,
            DROP COLUMN IF EXISTS preferences"""
    )

    op.execute(
        """ALTER TABLE public.messages
            DROP COLUMN IF EXISTS latency_ms,
            DROP COLUMN IF EXISTS feedback,
            DROP COLUMN IF EXISTS is_saved"""
    )

    op.execute(
        """ALTER TABLE public.conversations
            DROP COLUMN IF EXISTS is_pinned,
            DROP COLUMN IF EXISTS folder_id"""
    )

    op.execute("DROP INDEX IF EXISTS documents_user_checksum_idx")
    op.execute("DROP INDEX IF EXISTS documents_user_deleted_created_idx")
    op.execute(
        """ALTER TABLE public.documents
            DROP COLUMN IF EXISTS deleted_at,
            DROP COLUMN IF EXISTS last_page,
            DROP COLUMN IF EXISTS last_opened_at,
            DROP COLUMN IF EXISTS is_favorite,
            DROP COLUMN IF EXISTS category,
            DROP COLUMN IF EXISTS tags,
            DROP COLUMN IF EXISTS folder_id"""
    )

    for table in ("notifications", "annotations", "folders"):
        op.execute(f"DROP POLICY IF EXISTS tenant ON public.{table}")
        op.execute(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY")
        op.execute(f"DROP TABLE IF EXISTS public.{table}")
