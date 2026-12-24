"""Increase the Free plan's monthly PDF and per-PDF page limits."""

from alembic import op

revision = "014"
down_revision = "013"


def upgrade() -> None:
    """Apply the new limits to all Free accounts."""
    op.execute("UPDATE plans SET monthly_documents=10, max_pages=100 WHERE name='Free'")


def downgrade() -> None:
    """Restore the original Free limits."""
    op.execute("UPDATE plans SET monthly_documents=3, max_pages=20 WHERE name='Free'")
