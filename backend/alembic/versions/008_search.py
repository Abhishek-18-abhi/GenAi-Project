"""Index English full-text search over existing and future chunks."""

from alembic import op

revision = "008"
down_revision = "007"


def upgrade():
    with op.get_context().autocommit_block():
        op.execute("""CREATE INDEX CONCURRENTLY IF NOT EXISTS chunks_english_fts
        ON chunks USING gin(to_tsvector('english'::regconfig,content))""")


def downgrade():
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS chunks_english_fts")
