# Plan: Scaffold Docker Compose and Project Structure

## Summary

Create the foundational project structure and Docker Compose orchestration for the Multi-Modal RAG Manual Assistant. This establishes the three-service architecture (frontend, backend, celery-worker) with networking to existing VPS infrastructure (Redis, PostgreSQL, MinIO, Qdrant, Langfuse). Includes Dockerfiles, environment configuration, Caddy reverse proxy, and minimal application skeletons to verify connectivity.

## User Story

As a developer
I want a reproducible Docker Compose setup
So that the entire stack can be spun up consistently on any machine

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | MEDIUM |
| Systems Affected | Docker, Frontend, Backend, Celery, Caddy |
| Jira Issue | STORY-01 |

---

## Patterns to Follow

### Directory Structure
```
// SOURCE: PRD §6
multimodal-rag-manual/
├── docker-compose.yml
├── .env
├── Caddyfile
├── frontend/
│   ├── app/
│   ├── components/
│   ├── lib/
│   └── package.json
└── backend/
    ├── app/
    │   ├── main.py
    │   ├── config.py
    │   ├── routers/
    │   ├── services/
    │   └── db/
    ├── celery_worker.py
    ├── requirements.txt
    └── Dockerfile
```

### Docker Compose Resource Limits
```
// SOURCE: PRD §9 Deployment Considerations
celery-worker:
  deploy:
    resources:
      limits:
        memory: 5g
        cpus: '2.0'
```

### Internal Service Access
```
// SOURCE: PRD §9 - Services on host accessible via host.docker.internal
extra_hosts:
  - "host-gateway:host-gateway"
environment:
  - REDIS_URL=redis://host.docker.internal:6379/0
  - DATABASE_URL=postgresql+asyncpg://user:pass@host.docker.internal:5432/rag_manuals
```

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `docker-compose.yml` | CREATE | Orchestrate frontend, backend, celery-worker services |
| `.env.example` | CREATE | Template for all environment variables |
| `.env` | CREATE | Local dev environment (gitignored) |
| `.gitignore` | CREATE | Exclude sensitive/generated files |
| `Caddyfile` | CREATE | Reverse proxy rules for host-level Caddy |
| `frontend/Dockerfile` | CREATE | Next.js multi-stage build |
| `frontend/.dockerignore` | CONTEXT | Exclude node_modules, .next |
| `frontend/package.json` | CREATE | Node.js dependencies (Next.js, React, CopilotKit, Tailwind, Auth.js) |
| `frontend/tsconfig.json` | CREATE | TypeScript configuration for Next.js 15 |
| `frontend/next.config.ts` | CREATE | Next.js configuration |
| `frontend/tailwind.config.ts` | CREATE | Tailwind CSS configuration |
| `frontend/postcss.config.mjs` | CREATE | PostCSS for Tailwind |
| `frontend/app/layout.tsx` | CREATE | Root layout with providers |
| `frontend/app/page.tsx` | CREATE | Main page placeholder |
| `frontend/app/globals.css` | CREATE | Tailwind base styles |
| `frontend/.gitignore` | CREATE | Next.js gitignore |
| `backend/Dockerfile` | CREATE | Python 3.11 base for FastAPI + Celery |
| `backend/.dockerignore` | CONTEXT | Exclude __pycache__, venv |
| `backend/requirements.txt` | CREATE | Python dependencies |
| `backend/app/__init__.py` | CREATE | Python package init |
| `backend/app/main.py` | CREATE | FastAPI app with health endpoint |
| `backend/app/config.py` | CREATE | Pydantic Settings for env vars |
| `backend/celery_worker.py` | CREATE | Celery app bootstrap |
| `backend/alembic.ini` | CREATE | Alembic configuration |
| `backend/alembic/env.py` | CREATE | Alembic async env setup |
| `README.md` | CREATE | Setup instructions and env var reference |

---

## Tasks

Execute in order. Each task is atomic and verifiable.

### Task 1: Create Project Root Configuration

- **Files**: `docker-compose.yml`, `.env.example`, `.env`, `.gitignore`, `Caddyfile`
- **Action**: CREATE
- **Implement**:

**`.gitignore`:**
```
.env
.env.local
node_modules/
__pycache__/
*.pyc
.venv/
venv/
.next/
dist/
build/
*.egg-info/
.pytest_cache/
.coverage
htmlcov/
*.log
.DS_Store
```

**`.env.example`:**
```bash
# Auth
NEXTAUTH_URL=http://localhost:3000
NEXTAUTH_SECRET=change-me-to-random-secret
GITHUB_CLIENT_ID=your-github-client-id
GITHUB_CLIENT_SECRET=your-github-client-secret

# Frontend -> Backend
COPILOT_RUNTIME_URL=http://backend:8000

# Backend
APP_ENV=development
DATABASE_URL=postgresql+asyncpg://user:pass@host.docker.internal:5432/rag_manuals
REDIS_URL=redis://host.docker.internal:6379/0
QDRANT_URL=http://host.docker.internal:6333
QDRANT_COLLECTION=manual_chunks
MINIO_ENDPOINT=host.docker.internal:9000
MINIO_ACCESS_KEY=minioadmin
MINIO_SECRET_KEY=minioadmin
MINIO_BUCKET_IMAGES=manual-images
MINIO_BUCKET_TEMP=manual-temp

# External APIs
OPENROUTER_API_KEY=your-openrouter-key
OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
OPENROUTER_MODEL_CAPTIONING=qwen/qwen2.5-vl-72b-instruct
OPENROUTER_MODEL_GENERATION=openai/gpt-4o

# Quotas
MAX_DOCUMENTS_PER_USER=3
MAX_PAGES_PER_DOCUMENT=10
MAX_FILE_SIZE_MB=100
MAX_UPLOADS_PER_HOUR=5

# Langfuse
LANGFUSE_PUBLIC_KEY=your-langfuse-public-key
LANGFUSE_SECRET_KEY=your-langfuse-secret-key
LANGFUSE_HOST=http://host.docker.internal:3000
```

**`docker-compose.yml`:**
```yaml
services:
  frontend:
    build:
      context: ./frontend
      dockerfile: Dockerfile
    ports:
      - "3000:3000"
    environment:
      - NEXTAUTH_URL=${NEXTAUTH_URL}
      - NEXTAUTH_SECRET=${NEXTAUTH_SECRET}
      - GITHUB_CLIENT_ID=${GITHUB_CLIENT_ID}
      - GITHUB_CLIENT_SECRET=${GITHUB_CLIENT_SECRET}
      - COPILOT_RUNTIME_URL=${COPILOT_RUNTIME_URL}
    extra_hosts:
      - "host-gateway:host-gateway"
    depends_on:
      - backend
    restart: unless-stopped

  backend:
    build:
      context: ./backend
      dockerfile: Dockerfile
    command: uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
    ports:
      - "8000:8000"
    environment:
      - APP_ENV=${APP_ENV}
      - DATABASE_URL=${DATABASE_URL}
      - REDIS_URL=${REDIS_URL}
      - QDRANT_URL=${QDRANT_URL}
      - QDRANT_COLLECTION=${QDRANT_COLLECTION}
      - MINIO_ENDPOINT=${MINIO_ENDPOINT}
      - MINIO_ACCESS_KEY=${MINIO_ACCESS_KEY}
      - MINIO_SECRET_KEY=${MINIO_SECRET_KEY}
      - MINIO_BUCKET_IMAGES=${MINIO_BUCKET_IMAGES}
      - MINIO_BUCKET_TEMP=${MINIO_BUCKET_TEMP}
      - OPENROUTER_API_KEY=${OPENROUTER_API_KEY}
      - OPENROUTER_BASE_URL=${OPENROUTER_BASE_URL}
      - LANGFUSE_PUBLIC_KEY=${LANGFUSE_PUBLIC_KEY}
      - LANGFUSE_SECRET_KEY=${LANGFUSE_SECRET_KEY}
      - LANGFUSE_HOST=${LANGFUSE_HOST}
    extra_hosts:
      - "host-gateway:host-gateway"
    volumes:
      - ./backend:/app
    restart: unless-stopped

  celery-worker:
    build:
      context: ./backend
      dockerfile: Dockerfile
    command: celery -A celery_worker worker --loglevel=info --concurrency=1
    environment:
      - APP_ENV=${APP_ENV}
      - DATABASE_URL=${DATABASE_URL}
      - REDIS_URL=${REDIS_URL}
      - QDRANT_URL=${QDRANT_URL}
      - QDRANT_COLLECTION=${QDRANT_COLLECTION}
      - MINIO_ENDPOINT=${MINIO_ENDPOINT}
      - MINIO_ACCESS_KEY=${MINIO_ACCESS_KEY}
      - MINIO_SECRET_KEY=${MINIO_SECRET_KEY}
      - MINIO_BUCKET_IMAGES=${MINIO_BUCKET_IMAGES}
      - MINIO_BUCKET_TEMP=${MINIO_BUCKET_TEMP}
      - OPENROUTER_API_KEY=${OPENROUTER_API_KEY}
      - OPENROUTER_BASE_URL=${OPENROUTER_BASE_URL}
      - LANGFUSE_PUBLIC_KEY=${LANGFUSE_PUBLIC_KEY}
      - LANGFUSE_SECRET_KEY=${LANGFUSE_SECRET_KEY}
      - LANGFUSE_HOST=${LANGFUSE_HOST}
    extra_hosts:
      - "host-gateway:host-gateway"
    volumes:
      - ./backend:/app
    deploy:
      resources:
        limits:
          memory: 5g
          cpus: '2.0'
    restart: unless-stopped
```

**`Caddyfile`:**
```
:80 {
    reverse_proxy /api/* localhost:8000
    reverse_proxy /docs localhost:8000
    reverse_proxy /openapi.json localhost:8000
    reverse_proxy localhost:3000
}
```

- **Validate**: `docker compose config` (validates YAML syntax without starting)

---

### Task 2: Create Backend Dockerfile and Dependencies

- **Files**: `backend/Dockerfile`, `backend/.dockerignore`, `backend/requirements.txt`
- **Action**: CREATE
- **Implement**:

**`backend/Dockerfile`:**
```dockerfile
FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000
```

**`backend/.dockerignore`:**
```
__pycache__
*.pyc
*.pyo
.venv
venv
.env
.git
.pytest_cache
.coverage
htmlcov
*.egg-info
dist
build
```

**`backend/requirements.txt`:**
```txt
# FastAPI
fastapi>=0.115.0
uvicorn[standard]>=0.32.0
python-multipart>=0.0.12

# Database
sqlalchemy[asyncio]>=2.0.0
asyncpg>=0.30.0
alembic>=1.14.0

# Celery
celery[redis]>=5.4.0
redis>=5.2.0

# Vector DB
qdrant-client>=1.12.0

# Object Storage
minio>=7.2.0

# PDF Processing
pymupdf>=1.24.0
docling>=2.0.0

# Embeddings
sentence-transformers>=3.2.0

# LLM
httpx>=0.27.0

# Observability
langfuse>=2.0.0

# Auth
python-jose[cryptography]>=3.3.0

# Config
pydantic-settings>=2.6.0
```

- **Validate**: `docker compose build backend`

---

### Task 3: Create Backend Application Skeleton

- **Files**: `backend/app/__init__.py`, `backend/app/config.py`, `backend/app/main.py`, `backend/celery_worker.py`
- **Action**: CREATE
- **Implement**:

**`backend/app/__init__.py`:**
```python
```

**`backend/app/config.py`:**
```python
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    app_env: str = "development"
    database_url: str = "postgresql+asyncpg://user:pass@localhost:5432/rag_manuals"
    redis_url: str = "redis://localhost:6379/0"
    qdrant_url: str = "http://localhost:6333"
    qdrant_collection: str = "manual_chunks"
    minio_endpoint: str = "localhost:9000"
    minio_access_key: str = "minioadmin"
    minio_secret_key: str = "minioadmin"
    minio_bucket_images: str = "manual-images"
    minio_bucket_temp: str = "manual-temp"
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model_captioning: str = "qwen/qwen2.5-vl-72b-instruct"
    openrouter_model_generation: str = "openai/gpt-4o"
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "http://localhost:3000"
    max_documents_per_user: int = 3
    max_pages_per_document: int = 10
    max_file_size_mb: int = 100
    max_uploads_per_hour: int = 5

    class Config:
        env_file = ".env"


settings = Settings()
```

**`backend/app/main.py`:**
```python
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield


app = FastAPI(
    title="Multi-Modal RAG Manual Assistant",
    version="0.1.0",
    lifespan=lifespan,
)


@app.get("/health")
async def health():
    return {"status": "ok", "version": "0.1.0"}
```

**`backend/celery_worker.py`:**
```python
from celery import Celery

from app.config import settings

app = Celery(
    "rag_worker",
    broker=settings.redis_url,
    backend=settings.redis_url,
)

app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=600,
    task_soft_time_limit=540,
)

app.autodiscover_tasks(["app.workers"])
```

- **Validate**: `docker compose build backend && docker compose run backend python -c "from app.config import settings; print(settings.qdrant_url)"`

---

### Task 4: Create Frontend Dockerfile and Package Configuration

- **Files**: `frontend/Dockerfile`, `frontend/.dockerignore`, `frontend/package.json`, `frontend/.gitignore`
- **Action**: CREATE
- **Implement**:

**`frontend/Dockerfile`:**
```dockerfile
FROM node:20-alpine AS base

FROM base AS deps
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm ci

FROM base AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM base AS runner
WORKDIR /app
ENV NODE_ENV=production

RUN addgroup --system --gid 1001 nodejs
RUN adduser --system --uid 1001 nextjs

COPY --from=builder /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static

USER nextjs

EXPOSE 3000
ENV PORT=3000

CMD ["node", "server.js"]
```

**`frontend/.dockerignore`:**
```
node_modules
.next
.git
.env
.env.local
dist
build
```

**`frontend/.gitignore`:**
```
node_modules/
.next/
out/
.env
.env.local
.env.development.local
.env.test.local
.env.production.local
npm-debug.log*
```

**`frontend/package.json`:**
```json
{
  "name": "multimodal-rag-frontend",
  "version": "0.1.0",
  "private": true,
  "scripts": {
    "dev": "next dev",
    "build": "next build",
    "start": "next start",
    "lint": "next lint",
    "typecheck": "tsc --noEmit"
  },
  "dependencies": {
    "@copilotkit/react-core": "^2.0.0",
    "@copilotkit/react-ui": "^2.0.0",
    "@copilotkit/runtime": "^2.0.0",
    "next": "^15.0.0",
    "next-auth": "^5.0.0",
    "react": "^19.0.0",
    "react-dom": "^19.0.0"
  },
  "devDependencies": {
    "@types/node": "^22.0.0",
    "@types/react": "^19.0.0",
    "@types/react-dom": "^19.0.0",
    "autoprefixer": "^10.4.0",
    "postcss": "^8.4.0",
    "tailwindcss": "^3.4.0",
    "typescript": "^5.6.0"
  }
}
```

- **Validate**: `cd frontend && npm install`

---

### Task 5: Create Frontend TypeScript and Tailwind Configuration

- **Files**: `frontend/tsconfig.json`, `frontend/next.config.ts`, `frontend/tailwind.config.ts`, `frontend/postcss.config.mjs`
- **Action**: CREATE
- **Implement**:

**`frontend/tsconfig.json`:**
```json
{
  "compilerOptions": {
    "target": "ES2017",
    "lib": ["dom", "dom.iterable", "esnext"],
    "allowJs": true,
    "skipLibCheck": true,
    "strict": true,
    "noEmit": true,
    "esModuleInterop": true,
    "module": "esnext",
    "moduleResolution": "bundler",
    "resolveJsonModule": true,
    "isolatedModules": true,
    "jsx": "preserve",
    "incremental": true,
    "plugins": [{ "name": "next" }],
    "paths": {
      "@/*": ["./*"]
    }
  },
  "include": ["next-env.d.ts", "**/*.ts", "**/*.tsx", ".next/types/**/*.ts"],
  "exclude": ["node_modules"]
}
```

**`frontend/next.config.ts`:**
```typescript
import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  output: "standalone",
};

export default nextConfig;
```

**`frontend/tailwind.config.ts`:**
```typescript
import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
    "./lib/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {},
  },
  plugins: [],
};

export default config;
```

**`frontend/postcss.config.mjs`:**
```javascript
/** @type {import('postcss-load-config').Config} */
const config = {
  plugins: {
    tailwindcss: {},
    autoprefixer: {},
  },
};

export default config;
```

- **Validate**: `cd frontend && npx tsc --noEmit`

---

### Task 6: Create Frontend Application Scaffold

- **Files**: `frontend/app/globals.css`, `frontend/app/layout.tsx`, `frontend/app/page.tsx`
- **Action**: CREATE
- **Implement**:

**`frontend/app/globals.css`:**
```css
@tailwind base;
@tailwind components;
@tailwind utilities;
```

**`frontend/app/layout.tsx`:**
```tsx
import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Manual Assistant",
  description: "Multi-Modal RAG Manual Assistant",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
```

**`frontend/app/page.tsx`:**
```tsx
export default function Home() {
  return (
    <main className="flex min-h-screen items-center justify-center">
      <h1 className="text-2xl font-bold">Manual Assistant</h1>
    </main>
  );
}
```

- **Validate**: `cd frontend && npm run build`

---

### Task 7: Create Alembic Configuration

- **Files**: `backend/alembic.ini`, `backend/alembic/env.py`, `backend/alembic/script.py.mako`, `backend/app/db/__init__.py`
- **Action**: CREATE
- **Implement**:

**`backend/alembic.ini`:**
```ini
[alembic]
script_location = alembic
prepend_sys_path = .
sqlalchemy.url = driver://user:pass@localhost/dbname

[loggers]
keys = root,sqlalchemy,alembic

[handlers]
keys = console

[formatters]
keys = generic

[logger_root]
level = WARN
handlers = console

[logger_sqlalchemy]
level = WARN
handlers =
qualname = sqlalchemy.engine

[logger_alembic]
level = INFO
handlers =
qualname = alembic

[handler_console]
class = StreamHandler
args = (sys.stderr,)
level = NOTSET
formatter = generic

[formatter_generic]
format = %(levelname)-5.5s [%(name)s] %(message)s
datefmt = %H:%M:%S
```

**`backend/alembic/env.py`:**
```python
import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.config import settings
from app.db import Base

config = context.config
config.set_main_option("sqlalchemy.url", settings.database_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection):
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations():
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
```

**`backend/alembic/script.py.mako`:**
```
"""${message}

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
Create Date: ${create_date}

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
${imports if imports else ""}

# revision identifiers, used by Alembic.
revision: str = ${repr(up_revision)}
down_revision: Union[str, None] = ${repr(down_revision)}
branch_labels: Union[str, Sequence[str], None] = ${repr(branch_labels)}
depends_on: Union[str, Sequence[str], None] = ${repr(depends_on)}


def upgrade() -> None:
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    ${downgrades if downgrades else "pass"}
```

**`backend/app/db/__init__.py`:**
```python
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass
```

- **Validate**: `cd backend && python -c "from alembic.config import Config; Config('alembic.ini')"`

---

### Task 8: Create README

- **Files**: `README.md`
- **Action**: CREATE
- **Implement**:

**`README.md`:**
```markdown
# Multi-Modal RAG Manual Assistant

Upload PDF instruction manuals and ask questions via a conversational chat interface. Retrieves both text passages and visual diagrams using a multi-modal RAG pipeline.

## Quick Start

1. Clone the repository
2. Copy `.env.example` to `.env` and fill in your values
3. Start services:
   ```bash
   docker compose up
   ```
4. Access the app at http://localhost:3000

## Environment Variables

See `.env.example` for all required variables.

| Variable | Description |
|----------|-------------|
| `NEXTAUTH_SECRET` | Random secret for Auth.js JWT |
| `GITHUB_CLIENT_ID` | GitHub OAuth App client ID |
| `GITHUB_CLIENT_SECRET` | GitHub OAuth App client secret |
| `OPENROUTER_API_KEY` | OpenRouter API key for LLM |
| `DATABASE_URL` | PostgreSQL connection string |
| `REDIS_URL` | Redis connection string |
| `QDRANT_URL` | Qdrant endpoint |
| `MINIO_ENDPOINT` | MinIO endpoint |
| `LANGFUSE_PUBLIC_KEY` | Langfuse public key |

## Architecture

- **Frontend:** Next.js 15 + CopilotKit v2 + Auth.js
- **Backend:** FastAPI + Celery + SQLAlchemy
- **Storage:** PostgreSQL, Qdrant, MinIO, Redis
- **AI:** OpenRouter (Qwen 2.5 VL / GPT-4o), nomic-embed-text-v1.5

## Development

```bash
# Frontend
cd frontend && npm install && npm run dev

# Backend
cd backend && pip install -r requirements.txt && uvicorn app.main:app --reload

# Celery
cd backend && celery -A celery_worker worker --loglevel=info
```
```

- **Validate**: File exists and is readable

---

## Validation

```bash
# Validate Docker Compose config
docker compose config

# Build all images
docker compose build

# Start services
docker compose up -d

# Verify health endpoint
curl http://localhost:8000/health

# Verify frontend loads
curl http://localhost:3000

# Check Celery worker connects to Redis
docker compose logs celery-worker

# Stop services
docker compose down
```

---

## Acceptance Criteria

- [ ] `docker compose up` brings up all three services without errors
- [ ] Backend `/health` endpoint returns `{"status": "ok"}`
- [ ] Frontend loads at `http://localhost:3000`
- [ ] Celery worker connects to Redis (visible in logs)
- [ ] Celery worker has `mem_limit: 5g` and `cpus: '2.0'` enforced
- [ ] `.env.example` contains all required variables with descriptions
- [ ] Project structure matches PRD directory layout
- [ ] All `.dockerignore` files exclude unnecessary files from build context
- [ ] Caddyfile routes `/api/*` to backend and `/` to frontend
- [ ] `backend/requirements.txt` includes all PRD-specified dependencies
- [ ] `frontend/package.json` includes all PRD-specified dependencies
