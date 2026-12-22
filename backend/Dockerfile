FROM node:24-bookworm-slim AS sdk
WORKDIR /sdk
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts --omit=dev
FROM python:3.12-slim-bookworm
WORKDIR /srv
COPY --from=sdk /usr/local/bin/node /usr/local/bin/node
COPY --from=sdk /sdk/node_modules node_modules
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
COPY backend/requirements.txt backend/
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/app app
COPY backend/alembic alembic
COPY backend/alembic.ini .
RUN useradd -m documind && mkdir /storage && chown documind /storage
USER documind
ENV STORAGE=/storage
CMD ["sh","-c","alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log"]
