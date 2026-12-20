"""Single-process development runner with Windows-compatible psycopg loop."""

import asyncio

import uvicorn
from app.main import app

if __name__ == "__main__":
    asyncio.run(
        uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=8012, access_log=False)
        ).serve()
    )
