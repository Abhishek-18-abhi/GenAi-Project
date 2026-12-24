"""Run online migrations against DocuMind."""

import os
import time
from pathlib import Path

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import create_engine, make_url
from sqlalchemy.exc import OperationalError

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
load_dotenv(Path(__file__).resolve().parents[2] / ".env.local")
if os.getenv("LOCALAPPDATA"):
    load_dotenv(Path(os.environ["LOCALAPPDATA"]) / "DocuMindAI" / ".env")
url = make_url(
    (os.getenv("MIGRATION_DATABASE_URL") or os.environ["DATABASE_URL_UNPOOLED"]).strip()
)
local_test = (
    url.host == "127.0.0.1"
    and url.port == 55432
    and bool(url.database)
    and url.database == os.getenv("TEST_DISPOSABLE_DATABASE")
)
if url.database != "documind" and not local_test:
    raise ValueError("Expected documind database")
engine = create_engine(url.set(drivername="postgresql+psycopg"), pool_pre_ping=True)
for attempt in range(4):
    try:
        connection = engine.connect()
        break
    except OperationalError:
        if attempt == 3:
            raise
        time.sleep(2**attempt)

with connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
        print(
            connection.exec_driver_sql(
                "SELECT current_database(),version_num FROM alembic_version"
            ).all()
        )
