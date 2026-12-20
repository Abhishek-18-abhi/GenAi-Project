"""Unit tests require neither actual credentials nor network access."""

import os
import secrets

if not os.getenv("TEST_NEON"):
    os.environ["DATABASE_URL"] = "postgresql://localhost/documind"
    os.environ["JWT_SECRET"] = secrets.token_urlsafe(48)
