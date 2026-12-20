"""Activate only after the transaction-aware API is serving."""

from alembic import op

revision = "007"
down_revision = "006"
tables = (
    "documents",
    "document_pages",
    "document_blobs",
    "chunks",
    "conversations",
    "messages",
    "upload_intents",
    "ingestion_jobs",
)


def upgrade() -> None:
    """Require a transaction-local tenant for all private document data."""
    for name in tables:
        op.execute(f"""CREATE POLICY tenant ON {name}
        USING (user_id=nullif(current_setting('documind.uid',true),'')::uuid)
        WITH CHECK (user_id=nullif(current_setting('documind.uid',true),'')::uuid)""")
        op.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    for name in tables:
        op.execute(f"ALTER TABLE {name} DISABLE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY tenant ON {name}")
