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
url = make_url(os.environ["DATABASE_URL_UNPOOLED"].strip())
if url.database != "documind":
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
