"""Ownership constraints, session rotation and plan settings."""

from alembic import op

revision = "002"
down_revision = "001"
scoped = [
    "users",
    "documents",
    "conversations",
    "subscriptions",
    "usage_records",
    "payments",
    "audit_logs",
    "document_pages",
    "chunks",
    "messages",
]
children = [
    ("document_pages", "documents", "document_id"),
    ("chunks", "documents", "document_id"),
    ("messages", "conversations", "conversation_id"),
]


def upgrade() -> None:
    """Backfill ownership before making each child key mandatory."""
    op.execute(
        "CREATE TABLE organizations(id uuid PRIMARY KEY DEFAULT gen_random_uuid(),name text NOT NULL,created_at timestamptz DEFAULT now(),updated_at timestamptz DEFAULT now())"
    )
    for table in scoped:
        op.execute(
            f"ALTER TABLE {table} ADD organization_id uuid REFERENCES organizations"
        )
    op.execute(
        "ALTER TABLE conversations ADD CONSTRAINT conversation_owner UNIQUE(user_id,id)"
    )
    for table, parent, key in children:
        op.execute(f"ALTER TABLE {table} ADD user_id uuid")
        op.execute(
            f"UPDATE {table} c SET user_id=p.user_id FROM {parent} p WHERE p.id=c.{key}"
        )
        op.execute(
            f"ALTER TABLE {table} ALTER user_id SET NOT NULL, ADD CONSTRAINT owned_{table} FOREIGN KEY(user_id,{key}) REFERENCES {parent}(user_id,id) ON DELETE CASCADE"
        )
        op.execute(f"CREATE INDEX ON {table}(user_id,{key})")
    op.execute("""CREATE TABLE sessions(id uuid PRIMARY KEY, user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
        organization_id uuid REFERENCES organizations, nonce uuid NOT NULL, expires_at timestamptz NOT NULL,
        created_at timestamptz DEFAULT now(), updated_at timestamptz DEFAULT now())""")
    op.execute("CREATE INDEX ON sessions(user_id)")
    op.execute(
        "ALTER TABLE plans ADD max_mb int NOT NULL DEFAULT 10, ADD fair_use int NOT NULL DEFAULT 1000"
    )
    op.execute("UPDATE plans SET max_mb=50 WHERE name='Pro'")
    op.execute(
        "ALTER TABLE subscriptions ADD checkout_url text, ADD event_time bigint DEFAULT 0"
    )
    op.execute(
        "CREATE UNIQUE INDEX subscription_open ON subscriptions(user_id) WHERE status IN ('pending','active','canceling')"
    )
    op.execute("CREATE UNIQUE INDEX doc_storage ON documents(storage_key)")


def downgrade() -> None:
    """Reverse account extensions."""
    op.execute("DROP INDEX doc_storage")
    op.execute("DROP INDEX subscription_open")
    op.execute("ALTER TABLE subscriptions DROP checkout_url,DROP event_time")
    op.execute("ALTER TABLE plans DROP max_mb,DROP fair_use")
    op.execute("DROP TABLE sessions")
    for table, _, _ in children:
        op.execute(f"ALTER TABLE {table} DROP user_id")
    op.execute("ALTER TABLE conversations DROP CONSTRAINT conversation_owner")
    for table in scoped:
        op.execute(f"ALTER TABLE {table} DROP organization_id")
    op.execute("DROP TABLE organizations")
