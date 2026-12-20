"""Link managed users by stable subject, never by unverified email."""

from alembic import op

revision = "003"
down_revision = "002"


def upgrade() -> None:
    """Local credentials are absent for externally authenticated accounts."""
    op.execute(
        "ALTER TABLE users ADD neon_id text UNIQUE, ALTER COLUMN password_hash DROP NOT NULL"
    )
    op.execute(
        "ALTER TABLE users ADD CONSTRAINT account_identity CHECK(neon_id IS NOT NULL OR password_hash IS NOT NULL)"
    )


def downgrade() -> None:
    """Refuse to orphan managed users."""
    op.execute("ALTER TABLE users ALTER COLUMN password_hash SET NOT NULL")
    op.execute(
        "ALTER TABLE users DROP CONSTRAINT account_identity, DROP COLUMN neon_id"
    )
