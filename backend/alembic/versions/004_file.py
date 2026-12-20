"""Durable uploads for stateless deployments."""

from alembic import op

revision = "004"
down_revision = "003"


def upgrade() -> None:
    """Store only cloud uploads, with the same access boundary as pages."""
    op.execute("""CREATE TABLE document_blobs(
    document_id uuid PRIMARY KEY, user_id uuid NOT NULL, content bytea NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(user_id,document_id) REFERENCES documents(user_id,id) ON DELETE CASCADE)""")


def downgrade() -> None:
    """Require an explicit archive before removing originals."""
    op.execute(
        "DO $$ BEGIN IF EXISTS(SELECT 1 FROM document_blobs) THEN RAISE EXCEPTION 'Archive uploaded PDFs first'; END IF; END $$"
    )
    op.execute("DROP TABLE document_blobs")
