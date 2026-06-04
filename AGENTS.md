# CLAUDE.md - Multi-Modal RAG Manual Assistant

## Project Overview

A web application for uploading PDF instruction manuals and querying them via a conversational chat interface. Retrieves both text passages and visual diagrams using a multi-modal RAG pipeline, leveraging vision-capable LLMs for grounded answers.

**Target Users:** DIY enthusiasts, IT admins, technical writers working with image-rich technical documentation.

---

## Tech Stack

### Frontend
- **Framework:** Next.js 15 (App Router) + React 19
- **Language:** TypeScript 5.6+
- **Styling:** Tailwind CSS 3.4+
- **Chat UI:** CopilotKit v2 (`CopilotSidebar`, `useRenderTool`)
- **Auth:** Auth.js v5 (GitHub OAuth, JWT sessions)

### Backend
- **Runtime:** Python 3.11
- **Framework:** FastAPI 0.115+ with Uvicorn
- **ORM:** SQLAlchemy 2.0 (async) + Alembic
- **Task Queue:** Celery 5.4+ (Redis broker)
- **PDF Parsing:** Docling 2.0+ (text + image extraction)
- **PDF Validation:** PyMuPDF (fitz)
- **Embeddings:** sentence-transformers (nomic-embed-text-v1.5, 768-dim, CPU)
- **Vector DB:** Qdrant 1.12+
- **Object Storage:** MinIO (S3-compatible)
- **LLM API:** OpenRouter (Qwen 2.5 VL / GPT-4o)
- **Observability:** Langfuse
- **HTTP Client:** httpx

### Infrastructure (Existing on VPS)
- Redis 7.x, PostgreSQL 15.x, MinIO, Qdrant, Langfuse, Caddy 2.x

---

## Commands

### Docker Compose (Primary)
```bash
docker compose up              # Start all services
docker compose up -d           # Start detached
docker compose down            # Stop all services
docker compose logs -f         # Tail logs
docker compose build           # Rebuild images
```

### Frontend (Next.js)
```bash
cd frontend
npm install                    # Install dependencies
npm run dev                    # Dev server (port 3000)
npm run build                  # Production build
npm run lint                   # ESLint
npm run typecheck              # TypeScript check (tsc --noEmit)
```

### Backend (FastAPI)
```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload  # Dev server (port 8000)
alembic upgrade head           # Run migrations
alembic revision --autogenerate -m "description"  # New migration
pytest                         # Run tests
```

### Celery Worker
```bash
cd backend
celery -A celery_worker worker --loglevel=info --concurrency=1
```

---

## Project Structure

```
multi-modal-rag/
├── docker-compose.yml          # Service orchestration
├── .env                        # Environment variables
├── Caddyfile                   # Reverse proxy config
├── .agents/
│   ├── PRDs/PRD.md             # Product requirements
│   └── stories/                # Implementation stories
├── frontend/                   # Next.js 15 + CopilotKit v2
│   ├── app/
│   │   ├── layout.tsx          # Root layout (CopilotKitProvider + AuthProvider)
│   │   ├── page.tsx            # Main chat page
│   │   ├── api/
│   │   │   ├── auth/[...nextauth]/route.ts   # Auth.js GitHub OAuth
│   │   │   └── copilotkit/route.ts           # CopilotRuntime proxy
│   │   └── (auth)/login/page.tsx
│   ├── components/
│   │   ├── CopilotChatWrapper.tsx
│   │   ├── ImageRenderer.tsx        # useRenderTool for inline images
│   │   ├── UploadPanel.tsx
│   │   ├── UploadProgress.tsx
│   │   ├── DocumentList.tsx
│   │   └── Header.tsx
│   ├── lib/
│   │   ├── auth.ts             # Auth.js config
│   │   ├── session.ts          # JWT helper
│   │   └── api-client.ts       # Typed fetch helpers
│   └── package.json
├── backend/                    # FastAPI + Celery
│   ├── app/
│   │   ├── main.py             # App factory, lifespan events
│   │   ├── config.py           # Pydantic Settings
│   │   ├── dependencies.py     # Auth deps, DB session, clients
│   │   ├── routers/
│   │   │   ├── upload.py       # POST /upload, GET /upload/status/{task_id}
│   │   │   ├── chat.py         # POST /chat (SSE streaming)
│   │   │   ├── documents.py    # GET /documents, DELETE /documents/{id}
│   │   │   ├── cleanup.py      # POST /cleanup
│   │   │   └── health.py       # Health checks
│   │   ├── services/
│   │   │   ├── docling_parser.py
│   │   │   ├── image_captioner.py
│   │   │   ├── embedder.py
│   │   │   ├── retriever.py
│   │   │   ├── minio_service.py
│   │   │   ├── rate_limiter.py
│   │   │   ├── langfuse_monitor.py
│   │   │   └── auth.py
│   │   ├── db/
│   │   │   ├── models.py       # SQLAlchemy models
│   │   │   ├── engine.py       # Async engine + session
│   │   │   └── migrations/     # Alembic scripts
│   │   └── workers/
│   │       └── tasks.py        # Celery tasks
│   ├── celery_worker.py
│   ├── requirements.txt
│   ├── Dockerfile
│   └── alembic.ini
└── README.md
```

---

## Architecture

### Three-Tier Decoupled Architecture

1. **Frontend (Next.js):** UI, auth, chat streaming via CopilotKit
2. **API (FastAPI):** Orchestration, uploads, auth validation, retrieval, LLM proxy
3. **Worker (Celery):** CPU-intensive async tasks (Docling, captioning, embedding)

### Data Flow

**Ingestion:**
Upload → FastAPI validation → MinIO temp → Celery queue → Docling parse → MinIO images → OpenRouter captioning → nomic embedding → Qdrant upsert → PostgreSQL metadata

**Retrieval:**
Chat query → FastAPI auth → Query embedding → Qdrant search (filtered by user_id) → Context assembly (text + image presigned URLs) → OpenRouter streaming → CopilotKit SSE → Frontend rendering

### Key Patterns

- **Repository Pattern:** Database interactions through service modules; routers are thin
- **Dependency Injection:** FastAPI `Depends()` for auth, DB sessions, service clients
- **Event Streaming:** SSE via CopilotKit's AG-UI protocol for chat responses
- **Polling:** Frontend polls `GET /upload/status/{task_id}` for ingestion progress
- **Multi-Tenant Isolation:** All Qdrant payloads include `user_id`; all queries filter by it
- **Presigned URLs:** MinIO images served via time-limited (15-min) presigned URLs

---

## API Endpoints

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/upload` | Yes | Upload PDF (multipart) |
| GET | `/upload/status/{task_id}` | Yes | Poll upload progress |
| POST | `/chat` | Yes | SSE streaming chat |
| GET | `/documents` | Yes | List user documents |
| DELETE | `/documents/{doc_id}` | Yes | Delete document + cleanup |
| POST | `/cleanup/all` | Yes | Delete all user data |
| GET | `/health` | No | Health check |

### Upload Status States
`queued` → `parsing` → `captioning` → `embedding` → `completed` | `failed`

---

## Database Schema

### Tables
- **users:** id, github_id, email, name, created_at
- **documents:** id, user_id, filename, page_count, status, minio_path, created_at
- **images:** id, user_id, doc_id, minio_path, caption, page_number, created_at
- **chat_messages:** id, user_id, role, content, sources_json, created_at

### Qdrant Collection: `manual_chunks`
- **Dimensions:** 768 (nomic-embed-text-v1.5)
- **Distance:** Cosine
- **Payload:** user_id, doc_id, type (text|image_caption), content, image_url, page_number
- **Indexes:** user_id (keyword), doc_id (keyword)

---

## Configuration

### Environment Variables

```bash
# Auth
NEXTAUTH_URL=http://localhost:3000
NEXTAUTH_SECRET=<secret>
GITHUB_CLIENT_ID=<id>
GITHUB_CLIENT_SECRET=<secret>

# Backend
DATABASE_URL=postgresql+asyncpg://user:pass@postgres:5432/rag_manuals
REDIS_URL=redis://redis:6379/0
QDRANT_URL=http://qdrant:6333
QDRANT_COLLECTION=manual_chunks
MINIO_ENDPOINT=minio:9000
MINIO_ACCESS_KEY=<key>
MINIO_SECRET_KEY=<secret>
MINIO_BUCKET_IMAGES=manual-images
MINIO_BUCKET_TEMP=manual-temp

# External APIs
OPENROUTER_API_KEY=<key>
OPENROUTER_MODEL_CAPTIONING=qwen/qwen2.5-vl-72b-instruct
OPENROUTER_MODEL_GENERATION=openai/gpt-4o

# Quotas
MAX_DOCUMENTS_PER_USER=3
MAX_PAGES_PER_DOCUMENT=10
MAX_FILE_SIZE_MB=100
MAX_UPLOADS_PER_HOUR=5

# Langfuse
LANGFUSE_PUBLIC_KEY=<key>
LANGFUSE_SECRET_KEY=<secret>
LANGFUSE_HOST=http://langfuse:3000
```

---

## Conventions

### Python (Backend)
- Use async/await for all database and HTTP operations
- Pydantic models for request/response validation
- Service modules for business logic, routers for HTTP handling
- Type hints on all function signatures
- Structured error responses: `{"detail": "message"}`

### TypeScript (Frontend)
- Functional components with hooks
- Tailwind CSS for styling (no CSS modules)
- Typed API client helpers in `lib/api-client.ts`
- CopilotKit v2 API for chat components

### Docker
- Celery worker: `mem_limit: 5g`, `cpus: '2.0'`
- Internal services accessed via `host.docker.internal` or Docker network
- Caddy runs on host, not in container

---

## Key Constraints

- **VPS Resources:** 6 vCPU / 12GB RAM; Celery concurrency = 1
- **Document Limits:** 10 pages max, 100MB max, 3 docs/user, 5 uploads/hour
- **No GPU:** All inference is CPU-only or via external API
- **Single Tenant per User:** All data isolated by `user_id` in Qdrant and PostgreSQL

---

## Implementation Phases

1. **Phase 1 (Week 1):** Docker Compose, DB schema, Redis, Qdrant, Auth, Next.js scaffold
2. **Phase 2 (Week 2):** Upload endpoint, Docling, captioning, embedding pipeline
3. **Phase 3 (Week 3):** Chat SSE, retrieval, CopilotKit proxy, ImageRenderer, upload UI
4. **Phase 4 (Week 4):** Quotas UI, error handling, Langfuse, Caddy, README, E2E validation

---

## Reference Documents

- **PRD:** `.agents/PRDs/PRD.md` — Full product requirements
- **Stories:** `.agents/stories/jira-stories.md` — 25 implementation stories with dependencies
