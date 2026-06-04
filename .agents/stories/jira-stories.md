# Jira Stories: Multi-Modal RAG Manual Assistant

Generated from PRD: `.agents/PRDs/PRD.md`

---

## Story Summary

| Phase | Count | Focus |
|---|---|---|
| Phase 1: Foundation | 7 | Infrastructure, Auth, Database, Docker |
| Phase 2: Ingestion | 7 | Upload, Docling, Captioning, Embedding |
| Phase 3: Chat & Retrieval | 6 | RAG Chat, Streaming, CopilotKit Integration |
| Phase 4: Polish & Deploy | 5 | Quotas, Error Handling, Documentation, E2E |
| **Total** | **25** | |

## All Stories at a Glance

| ID | Title | Phase | Type | Priority | Complexity | Labels | Blocked By | Implementation Summary |
|---|---|---|---|---|---|---|---|---|
| STORY-01 | Scaffold Docker Compose and Project Structure | Phase 1 | Task | High | Medium | `infrastructure`, `docker`, `devops` | — | Create `docker-compose.yml` with frontend, backend, celery services. Add `.dockerignore`, `.env.example`. Wire internal networking for Redis, Postgres, MinIO, Qdrant, Langfuse. |
| STORY-02 | Create PostgreSQL Schema with Alembic Migrations | Phase 1 | Task | High | Medium | `backend`, `database`, `sqlalchemy` | STORY-01 | Define SQLAlchemy 2.0 async models (User, Document, Image, ChatMessage). Configure Alembic with asyncpg. Generate and test initial migration. |
| STORY-03 | Configure Redis Client and Basic Utilities | Phase 1 | Task | High | Small | `backend`, `redis`, `infrastructure` | STORY-01 | Build singleton `redis.asyncio` wrapper with connection pooling. Include `increment_with_ttl()`, `get()`, `set()`, `delete()`, `exists()` helpers. |
| STORY-04 | Bootstrap Qdrant Collection with Payload Schema | Phase 1 | Task | High | Small | `backend`, `qdrant`, `vector-db` | STORY-01 | Create `manual_chunks` collection (768 dims, Cosine distance). Add payload indexes on `user_id` and `doc_id`. Initialize via FastAPI lifespan event. |
| STORY-05 | Implement GitHub OAuth with Auth.js (Frontend) | Phase 1 | Story | High | Medium | `frontend`, `auth`, `nextjs` | STORY-01 | Configure Auth.js v5 with GitHub provider. Build login page, Header component with avatar/logout. JWT stored in HTTP-only cookie. |
| STORY-06 | Build FastAPI Auth Dependency with JWT Verification | Phase 1 | Story | High | Medium | `backend`, `auth`, `api`, `fastapi` | STORY-01, STORY-02, STORY-05 | Create `get_current_user()` dependency using `python-jose`. Decode JWT, auto-create user in PostgreSQL on first login. |
| STORY-07 | Set up Next.js Scaffold with Tailwind and CopilotKit v2 | Phase 1 | Task | High | Medium | `frontend`, `nextjs`, `copilotkit`, `tailwind` | STORY-01 | Init Next.js 15 App Router. Install CopilotKit v2, Tailwind. Create root layout with `CopilotKitProvider`. Build basic `CopilotSidebar` page. |
| STORY-08 | Create MinIO Service Wrapper for Upload and Presigned URLs | Phase 2 | Task | High | Medium | `backend`, `minio`, `storage`, `api` | STORY-01 | Build `MinIOService` class with `upload_file()`, `get_presigned_url()` (15-min TTL), `delete_objects_by_prefix()`. Handle `manual-images` and `manual-temp` buckets. |
| STORY-09 | Implement Upload Pre-Validation with PyMuPDF | Phase 2 | Story | High | Medium | `backend`, `api`, `upload`, `validation` | STORY-01, STORY-06 | Use PyMuPDF (`fitz`) to inspect page count and detect images. Reject PDFs >10 pages, zero images, or >100MB. Return structured 400/413 errors. |
| STORY-10 | Build Upload Endpoint with Quota and Rate Limit Checks | Phase 2 | Story | High | Medium | `backend`, `api`, `upload`, `rate-limiting` | STORY-02, STORY-03, STORY-06, STORY-08, STORY-09 | `POST /upload` endpoint. Check Redis rate limit (5/hr), PostgreSQL quota (3 docs), PyMuPDF validation. Save to MinIO temp, enqueue Celery task. |
| STORY-11 | Implement Celery Worker Bootstrap and Redis Broker | Phase 2 | Task | High | Medium | `backend`, `celery`, `async`, `infrastructure` | STORY-01, STORY-03 | Configure Celery app with Redis broker/result backend. Set concurrency=1. Add task discovery, timeouts, retry policies. Health check via Redis heartbeat. |
| STORY-12 | Integrate Docling for PDF Parsing and Image Extraction | Phase 2 | Task | High | Large | `backend`, `docling`, `pdf`, `nlp`, `celery` | STORY-10, STORY-11 | Use `docling.document_converter.DocumentConverter` to extract markdown + images. Preserve page numbers and reading order. Handle exceptions gracefully. |
| STORY-13 | Build Image Captioning Service with OpenRouter | Phase 2 | Story | High | Medium | `backend`, `openrouter`, `vision-llm`, `captioning`, `celery` | STORY-10, STORY-11, STORY-12 | Call OpenRouter `qwen/qwen2.5-vl-72b-instruct` with extracted images. Generate descriptive captions. Save to PostgreSQL `images` table. Retry up to 3x on failure. |
| STORY-14 | Implement Text Embedding and Qdrant Upsert | Phase 2 | Task | High | Medium | `backend`, `embeddings`, `qdrant`, `vector-db`, `celery` | STORY-04, STORY-12, STORY-13 | Use `sentence-transformers/nomic-embed-text-v1.5` (768-dim, CPU). Batch embed text chunks + image captions. Upsert to Qdrant with metadata payload. |
| STORY-15 | Implement Qdrant Retrieval with User Filtering | Phase 3 | Task | High | Medium | `backend`, `qdrant`, `retrieval`, `rag` | STORY-04, STORY-14 | `qdrant_client.search()` with `query_filter` on `user_id`. Return top_k=8 results with full payload (content, page, type, image_url). |
| STORY-16 | Build SSE Chat Endpoint with Context Assembly | Phase 3 | Story | High | Large | `backend`, `api`, `chat`, `sse`, `streaming` | STORY-03, STORY-06, STORY-14, STORY-15 | `POST /chat` with FastAPI `StreamingResponse`. Redis guard, embed query, retrieve from Qdrant, assemble context (text + image URLs), stream LLM response via SSE. |
| STORY-17 | Integrate OpenRouter Streaming with Vision LLM | Phase 3 | Story | High | Large | `backend`, `openrouter`, `llm`, `streaming`, `vision` | STORY-16 | Stream OpenRouter GPT-4o/Qwen 2.5 VL response. Handle multimodal message blocks (text + image_url). Parse `choices[].delta` chunks. Graceful error on stream failure. |
| STORY-18 | Create CopilotKit Runtime Proxy to FastAPI | Phase 3 | Task | High | Large | `frontend`, `copilotkit`, `api`, `nextjs` | STORY-07, STORY-16 | `CopilotRuntime` with `BuiltInAgent` factory. Fetch from FastAPI `/chat`, read SSE stream, yield AG-UI events (`TEXT_MESSAGE_CHUNK`, `TOOL_CALL_*`). |
| STORY-19 | Build ImageRenderer Component with useRenderTool | Phase 3 | Story | High | Medium | `frontend`, `copilotkit`, `react`, `ui` | STORY-07, STORY-18 | Register `show_image` tool via `useRenderTool()`. Render `<img>` with `max-w-md`, rounded corners, caption below. Fallback placeholder on load error. |
| STORY-20 | Implement Frontend Upload Panel with Progress Polling | Phase 3 | Story | High | Medium | `frontend`, `upload`, `ui`, `polling` | STORY-07, STORY-10, STORY-14, STORY-15, STORY-16, STORY-17, STORY-18, STORY-19 | Drag-and-drop upload zone. Poll `GET /upload/status/{task_id}` every 2s. Show step progress. Unlock chat on completion. Error message with retry on failure. |
| STORY-21 | Build Document Management Sidebar with Quota Indicators | Phase 4 | Story | Medium | Medium | `frontend`, `ui`, `documents`, `quotas` | STORY-02, STORY-06, STORY-08, STORY-20 | Fetch `GET /documents`. Show "X of 3 documents" and "Y uploads remaining". Delete via `DELETE /documents/{id}` with confirmation modal. Lock chat on last delete. |
| STORY-22 | Add Graceful Error Handling and Edge Case Coverage | Phase 4 | Story | Medium | Medium | `frontend`, `backend`, `error-handling`, `ux` | STORY-09, STORY-10, STORY-16, STORY-20 | Standardize error format `{detail, code, retry_after}`. Map HTTP codes to user-friendly messages. Add React error boundary. Log errors to Langfuse. |
| STORY-23 | Integrate Langfuse Tracing for LLM and Retrieval Monitoring | Phase 4 | Task | Medium | Small | `backend`, `langfuse`, `observability`, `monitoring` | STORY-15, STORY-16, STORY-17 | Create decorators: `@trace_retrieval`, `@trace_generation`. Trace = chat session, Spans = retrieval/context, Generation = LLM call. Log model, tokens, cost. |
| STORY-24 | Configure Caddy Reverse Proxy and Resource Limits | Phase 4 | Task | Medium | Small | `infrastructure`, `caddy`, `deployment`, `devops` | STORY-01 | Create `Caddyfile` with reverse proxy to frontend (3000) and backend (8000). Add Docker Compose `mem_limit` and `cpus` for all services. |
| STORY-25 | Write README and Perform End-to-End Validation | Phase 4 | Task | Medium | Small | `documentation`, `testing`, `e2e` | ALL | Write README with Quick Start, env vars, architecture, Caddy config. Include `.env.example`. Run full E2E: login → upload → chat → delete. 24h stability check. |

---

## Phase 1: Foundation & Infrastructure (Week 1)

---

### [STORY-01] Scaffold Docker Compose and Project Structure

**Type**: Technical
**Jira Type**: Task
**Priority**: High
**Complexity**: Medium
**Phase**: Phase 1
**Labels**: `infrastructure`, `docker`, `devops`

### Description
As a developer, I want a reproducible Docker Compose setup so that the entire stack (frontend, backend, Celery worker) can be spun up consistently on any machine.

### Acceptance Criteria
- [ ] Given a fresh clone, when I run `docker compose up`, then all three services (frontend, backend, celery) start without errors
- [ ] Given the Docker network, when containers start, then the backend can reach Redis, PostgreSQL, MinIO, Qdrant, and Langfuse
- [ ] Given the `docker-compose.yml`, when reviewed, then it includes resource limits for the Celery worker (5GB RAM, 2 CPUs)
- [ ] Given the project structure, when inspected, then it matches the PRD directory layout with all expected folders created

### Technical Notes
- Create `docker-compose.yml` with services: `frontend`, `backend`, `celery-worker`
- Use `host.docker.internal` or direct host IP for existing services (Redis, Postgres, MinIO, Qdrant, Langfuse)
- Ensure `.dockerignore` files for frontend and backend
- Create `.env.example` with all required variables

### Dependencies
- Blocked by: None
- Blocks: STORY-02, STORY-03, STORY-04, STORY-05, STORY-06, STORY-07

---

### [STORY-02] Create PostgreSQL Schema with Alembic Migrations

**Type**: Technical
**Jira Type**: Task
**Priority**: High
**Complexity**: Medium
**Phase**: Phase 1
**Labels**: `backend`, `database`, `sqlalchemy`

### Description
As a developer, I want a defined PostgreSQL schema with migrations so that user data, documents, images, and chat messages are persistently stored with referential integrity.

### Acceptance Criteria
- [ ] Given Alembic is configured, when I run `alembic upgrade head`, then all tables (users, documents, images, chat_messages) are created
- [ ] Given the schema, when inspected, then all foreign keys and indexes match the PRD data model
- [ ] Given a `User` row, when a `Document` is created with the same `user_id`, then the relationship enforces referential integrity
- [ ] Given the `ChatMessage` table, when queried, then messages are ordered by `created_at` ASC by default

### Technical Notes
- SQLAlchemy 2.0 async models in `backend/app/db/models.py`
- Alembic `env.py` configured for async PostgreSQL (`asyncpg`)
- Tables: `users` (id, github_id, email, name, created_at), `documents` (id, user_id, filename, page_count, status, minio_path, created_at), `images` (id, user_id, doc_id, minio_path, caption, page_number, created_at), `chat_messages` (id, user_id, role, content, sources_json, created_at)

### Dependencies
- Blocked by: STORY-01
- Blocks: STORY-05, STORY-06, STORY-07, STORY-10, STORY-11

---

### [STORY-03] Configure Redis Client and Basic Utilities

**Type**: Technical
**Jira Type**: Task
**Priority**: High
**Complexity**: Small
**Phase**: Phase 1
**Labels**: `backend`, `redis`, `infrastructure`

### Description
As a developer, I want a reusable Redis client utility so that rate limiting, Celery broker, and feature flags can be managed consistently.

### Acceptance Criteria
- [ ] Given the Redis URL, when the app starts, then a connection pool is established and health-checked
- [ ] Given a rate limit key, when `increment_counter()` is called, then it returns the new count and sets TTL on first call
- [ ] Given a feature flag key, when `set_flag()` and `get_flag()` are used, then values persist and expire correctly
- [ ] Given Redis is down, when the app attempts a read, then it fails gracefully with a clear error message

### Technical Notes
- Create `backend/app/services/redis_client.py` as a singleton wrapper around `redis.asyncio`
- Include helper methods: `increment_with_ttl()`, `get()`, `set()`, `delete()`, `exists()`
- Use connection pooling with `max_connections=20`

### Dependencies
- Blocked by: STORY-01
- Blocks: STORY-12, STORY-13, STORY-18, STORY-19

---

### [STORY-04] Bootstrap Qdrant Collection with Payload Schema

**Type**: Technical
**Jira Type**: Task
**Priority**: High
**Complexity**: Small
**Phase**: Phase 1
**Labels**: `backend`, `qdrant`, `vector-db`

### Description
As a developer, I want a Qdrant collection for manual chunks so that text and image caption embeddings can be stored and retrieved with metadata filtering.

### Acceptance Criteria
- [ ] Given the Qdrant client, when the app starts, then it creates the `manual_chunks` collection if it doesn't exist
- [ ] Given the collection schema, when inspected, then it supports 768-dimensional vectors (nomic-embed-text-v1.5)
- [ ] Given the payload schema, when a point is inserted, then it accepts `user_id`, `doc_id`, `type`, `content`, `image_url`, `page_number`
- [ ] Given the collection exists, when a duplicate startup occurs, then it does not error or recreate

### Technical Notes
- Collection config: `size=768`, `distance=Cosine`
- Payload indexes on `user_id` (keyword) and `doc_id` (keyword) for fast filtering
- Create a startup script or FastAPI lifespan event to initialize
- File: `backend/app/services/qdrant_setup.py`

### Dependencies
- Blocked by: STORY-01
- Blocks: STORY-15, STORY-16, STORY-20

---

### [STORY-05] Implement GitHub OAuth with Auth.js (Frontend)

**Type**: Feature
**Jira Type**: Story
**Priority**: High
**Complexity**: Medium
**Phase**: Phase 1
**Labels**: `frontend`, `auth`, `nextjs`

### Description
As a new user, I want to log in with my GitHub account so that I can securely access my uploaded documents across sessions without creating a new password.

### Acceptance Criteria
- [ ] Given I am not logged in, when I visit the app, then I see a "Sign in with GitHub" button
- [ ] Given I click the GitHub button, when I authorize the app, then I am redirected back and see my GitHub avatar/email in the header
- [ ] Given I am logged in, when I click logout, then my session is cleared and I am redirected to the login page
- [ ] Given the JWT cookie, when the frontend makes API calls, then it includes the token in the `Authorization` header

### Technical Notes
- Configure Auth.js v5 in `frontend/lib/auth.ts` with GitHub provider
- Store JWT in HTTP-only cookie with `NEXTAUTH_SECRET`
- Create login page at `frontend/app/(auth)/login/page.tsx`
- Create `Header.tsx` component showing user info and logout
- Use `NEXTAUTH_URL=http://localhost:3000` for local dev

### Dependencies
- Blocked by: STORY-01
- Blocks: STORY-06, STORY-09, STORY-10, STORY-11

---

### [STORY-06] Build FastAPI Auth Dependency with JWT Verification

**Type**: Feature
**Jira Type**: Story
**Priority**: High
**Complexity**: Medium
**Phase**: Phase 1
**Labels**: `backend`, `auth`, `api`, `fastapi`

### Description
As a backend service, I want to verify JWT tokens from the frontend so that only authenticated users can access protected endpoints.

### Acceptance Criteria
- [ ] Given a valid JWT in the `Authorization: Bearer <token>` header, when a protected endpoint is called, then the user is authenticated and their `user_id` is available in the request context
- [ ] Given an invalid or expired JWT, when a protected endpoint is called, then the API returns `401 Unauthorized` with a clear error
- [ ] Given a valid token for a new user, when they first access the API, then a `User` row is auto-created in PostgreSQL with their GitHub info
- [ ] Given a valid token, when the same user calls again, then their existing `User` row is returned (not duplicated)

### Technical Notes
- Create `backend/app/dependencies.py` with `get_current_user()` dependency
- Use `jose` (python-jose) to verify JWT signature against `NEXTAUTH_SECRET`
- Decode token payload to get GitHub user ID, email, name
- Sync user to PostgreSQL via `backend/app/services/auth.py`
- Return Pydantic `User` model from dependency

### Dependencies
- Blocked by: STORY-01, STORY-02, STORY-05
- Blocks: STORY-10, STORY-11, STORY-12, STORY-13, STORY-18, STORY-19, STORY-20

---

### [STORY-07] Set up Next.js Scaffold with Tailwind and CopilotKit v2

**Type**: Technical
**Jira Type**: Task
**Priority**: High
**Complexity**: Medium
**Phase**: Phase 1
**Labels**: `frontend`, `nextjs`, `copilotkit`, `tailwind`

### Description
As a developer, I want a Next.js 15 scaffold with Tailwind CSS and CopilotKit v2 installed so that the chat UI can be built on top of a solid foundation.

### Acceptance Criteria
- [ ] Given the project, when I run `npm install`, then all dependencies (Next.js 15, React 19, Tailwind, CopilotKit v2) install without peer dependency conflicts
- [ ] Given the app starts, when I visit `/`, then the CopilotKit provider is active and the chat sidebar renders
- [ ] Given the layout, when inspected, then it imports `@copilotkit/react-core/v2/styles.css`
- [ ] Given the app, when a basic message is sent, then the CopilotKit chat interface handles it (even if backend isn't ready)

### Technical Notes
- Initialize Next.js 15 with App Router (`npx create-next-app@latest` or manual setup)
- Install `@copilotkit/react-core@^2.0`
- Configure Tailwind with `tailwind.config.ts`
- Create root layout with `CopilotKitProvider` pointing to `/api/copilotkit`
- Create basic `page.tsx` with `CopilotSidebar`

### Dependencies
- Blocked by: STORY-01
- Blocks: STORY-17, STORY-18, STORY-19, STORY-20, STORY-21, STORY-22

---

## Phase 2: Ingestion Pipeline (Week 2)

---

### [STORY-08] Create MinIO Service Wrapper for Upload and Presigned URLs

**Type**: Technical
**Jira Type**: Task
**Priority**: High
**Complexity**: Medium
**Phase**: Phase 2
**Labels**: `backend`, `minio`, `storage`, `api`

### Description
As a backend developer, I want a reusable MinIO service so that PDFs and extracted images can be stored and served securely via presigned URLs.

### Acceptance Criteria
- [ ] Given a file bytes object, when `upload_file()` is called with a path, then the object is stored in the correct MinIO bucket
- [ ] Given a stored object path, when `get_presigned_url()` is called, then it returns a time-limited (15-minute) URL
- [ ] Given a document ID, when `delete_objects_by_prefix()` is called, then all objects under that prefix are removed
- [ ] Given an invalid MinIO endpoint, when the service initializes, then it raises a clear connection error

### Technical Notes
- Create `backend/app/services/minio_service.py` with a `MinIOService` class
- Buckets: `manual-images` and `manual-temp`
- Path structure: `temp/{user_id}/{doc_id}/{filename}` and `images/{user_id}/{doc_id}/page_{n}_img_{i}.png`
- Use `minio` Python SDK with `get_presigned_url()` for GET operations

### Dependencies
- Blocked by: STORY-01
- Blocks: STORY-10, STORY-11, STORY-13, STORY-14

---

### [STORY-09] Implement Upload Pre-Validation with PyMuPDF

**Type**: Feature
**Jira Type**: Story
**Priority**: High
**Complexity**: Medium
**Phase**: Phase 2
**Labels**: `backend`, `api`, `upload`, `validation`

### Description
As a user, I want my PDF upload to be validated before expensive processing starts so that I get immediate feedback if the file is too large, too long, or lacks images.

### Acceptance Criteria
- [ ] Given a PDF with 12 pages, when I upload it, then the API returns `400` with message "Max allowed is 10 pages"
- [ ] Given a PDF with zero images, when I upload it, then the API returns `400` with message "does not contain any images"
- [ ] Given a 150MB file, when I upload it, then the API returns `413` before consuming the full stream
- [ ] Given a valid 5-page PDF with images, when I upload it, then the API accepts it and returns a `task_id`

### Technical Notes
- `POST /upload` endpoint in `backend/app/routers/upload.py`
- Use PyMuPDF (`fitz`) to inspect page count and `page.get_images()` for image detection
- Check file size via `UploadFile.size` before streaming
- Return structured error responses matching PRD API spec

### Dependencies
- Blocked by: STORY-01, STORY-06
- Blocks: STORY-10

---

### [STORY-10] Build Upload Endpoint with Quota and Rate Limit Checks

**Type**: Feature
**Jira Type**: Story
**Priority**: High
**Complexity**: Medium
**Phase**: Phase 2
**Labels**: `backend`, `api`, `upload`, `rate-limiting`

### Description
As a user, I want upload quotas and rate limits enforced so that the system remains fair and my VPS resources are protected.

### Acceptance Criteria
- [ ] Given I already have 3 documents, when I try to upload a 4th, then the API returns `403` with quota exceeded message
- [ ] Given I have uploaded 5 times in the last hour, when I try again, then the API returns `429` with retry time
- [ ] Given a valid upload passes all checks, when accepted, then the file is saved to MinIO temp and a Celery task is queued
- [ ] Given the upload succeeds, when the response is returned, then it contains `task_id`, `status: "queued"`, and a success message

### Technical Notes
- Use Redis rate limiter from STORY-03: `upload_count:{user_id}` with TTL 3600s
- Use PostgreSQL query: `SELECT COUNT(*) FROM documents WHERE user_id = ?` for quota
- Save file to MinIO `manual-temp` bucket before enqueuing Celery task
- Return `task_id` to frontend for polling

### Dependencies
- Blocked by: STORY-02, STORY-03, STORY-06, STORY-08, STORY-09
- Blocks: STORY-11, STORY-12, STORY-13

---

### [STORY-11] Implement Celery Worker Bootstrap and Redis Broker

**Type**: Technical
**Jira Type**: Task
**Priority**: High
**Complexity**: Medium
**Phase**: Phase 2
**Labels**: `backend`, `celery`, `async`, `infrastructure`

### Description
As a developer, I want a Celery worker configured with Redis as broker and result backend so that CPU-intensive PDF processing runs asynchronously without blocking the API.

### Acceptance Criteria
- [ ] Given `docker compose up`, when services start, then the Celery worker container boots and connects to Redis
- [ ] Given a task is enqueued, when the worker picks it up, then it executes and returns a result
- [ ] Given the worker is running, when I check Redis, then I can see the worker heartbeat and task queue
- [ ] Given a task fails, when it errors, then the exception is logged and the task status is updated to `failed`

### Technical Notes
- Create `backend/celery_worker.py` with Celery app configuration
- Broker: Redis (`redis://redis:6379/0`)
- Result backend: Redis (`redis://redis:6379/1`)
- Worker concurrency: 1 (due to VPS CPU constraints)
- Include task discovery: `app.autodiscover_tasks(['app.workers'])`
- Configure task timeouts and retry policies

### Dependencies
- Blocked by: STORY-01, STORY-03
- Blocks: STORY-12, STORY-13

---

### [STORY-12] Integrate Docling for PDF Parsing and Image Extraction

**Type**: Technical
**Jira Type**: Task
**Priority**: High
**Complexity**: Large
**Phase**: Phase 2
**Labels**: `backend`, `docling`, `pdf`, `nlp`, `celery`

### Description
As a backend service, I want to parse uploaded PDFs with Docling so that text, layout, and images are extracted for downstream processing.

### Acceptance Criteria
- [ ] Given a valid PDF in MinIO temp, when the Celery task runs, then Docling extracts markdown text with headings and structure
- [ ] Given the PDF contains embedded images, when parsed, then images are exported to a temp directory with page numbers preserved
- [ ] Given a 10-page manual, when parsed, then the output contains all pages in correct reading order
- [ ] Given Docling fails on a corrupted PDF, when it errors, then the task is marked `failed` and the error is logged

### Technical Notes
- Create `backend/app/services/docling_parser.py`
- Use `docling.document_converter.DocumentConverter` with `PipelineOptions`
- Export images via `docling.datamodel.document.Document.export_to_images()` or iterate over `picture_items`
- Store extracted images temporarily before uploading to MinIO
- Handle `docling.exceptions` gracefully

### Dependencies
- Blocked by: STORY-10, STORY-11
- Blocks: STORY-13, STORY-14

---

### [STORY-13] Build Image Captioning Service with OpenRouter

**Type**: Feature
**Jira Type**: Story
**Priority**: High
**Complexity**: Medium
**Phase**: Phase 2
**Labels**: `backend`, `openrouter`, `vision-llm`, `captioning`, `celery`

### Description
As a backend service, I want to generate descriptive captions for extracted images so that they can be embedded as text and retrieved via semantic search.

### Acceptance Criteria
- [ ] Given an extracted image file, when the captioning service runs, then it calls OpenRouter and returns a descriptive caption (10-50 words)
- [ ] Given a caption is generated, when stored, then it is saved to the PostgreSQL `images` table with the `caption` field
- [ ] Given OpenRouter returns an error, when captioning fails, then the task retries up to 3 times before marking failed
- [ ] Given 5 images in a document, when processed, then all 5 have unique captions generated in sequence

### Technical Notes
- Create `backend/app/services/image_captioner.py`
- Use OpenRouter API with model `qwen/qwen2.5-vl-72b-instruct` (or cheapest available vision model)
- Prompt: "Describe this technical diagram in one sentence, focusing on what it shows and how it relates to the manual."
- Use `httpx` for async HTTP calls
- Implement retry with exponential backoff

### Dependencies
- Blocked by: STORY-10, STORY-11, STORY-12
- Blocks: STORY-14

---

### [STORY-14] Implement Text Embedding and Qdrant Upsert

**Type**: Technical
**Jira Type**: Task
**Priority**: High
**Complexity**: Medium
**Phase**: Phase 2
**Labels**: `backend`, `embeddings`, `qdrant`, `vector-db`, `celery`

### Description
As a backend service, I want to embed text chunks and image captions into Qdrant so that semantic retrieval can find relevant content during chat.

### Acceptance Criteria
- [ ] Given a text chunk, when embedded with `nomic-embed-text-v1.5`, then it produces a 768-dimensional vector
- [ ] Given an image caption, when embedded, then it uses the same model and produces a vector in the same space
- [ ] Given a batch of chunks, when upserted to Qdrant, then each point has the correct payload: `user_id`, `doc_id`, `type`, `content`, `page_number`
- [ ] Given a document with images, when processed, then image-caption points include `image_url` referencing MinIO

### Technical Notes
- Create `backend/app/services/embedder.py`
- Use `sentence-transformers` with model `nomic-ai/nomic-embed-text-v1.5`
- Run locally on CPU (no GPU required)
- Batch embedding for efficiency (batch size 32)
- Upsert to Qdrant collection `manual_chunks` using `qdrant_client`
- Include `image_url` as MinIO presigned URL or direct path for image-caption points

### Dependencies
- Blocked by: STORY-04, STORY-12, STORY-13
- Blocks: STORY-20

---

## Phase 3: Chat & Retrieval (Week 3)

---

### [STORY-15] Implement Qdrant Retrieval with User Filtering

**Type**: Technical
**Jira Type**: Task
**Priority**: High
**Complexity**: Medium
**Phase**: Phase 3
**Labels**: `backend`, `qdrant`, `retrieval`, `rag`

### Description
As a backend service, I want to query Qdrant with user-filtered semantic search so that only the current user's documents are retrieved.

### Acceptance Criteria
- [ ] Given a user query, when embedded and searched, then Qdrant returns only points where `user_id` matches the current user
- [ ] Given a query like "How do I reset the device?", when searched with `top_k=8`, then results include both text chunks and image captions ranked by cosine similarity
- [ ] Given search results, when returned, then they include the full payload: content, page_number, type, and image_url
- [ ] Given no documents exist for the user, when searched, then an empty list is returned (not an error)

### Technical Notes
- Create `backend/app/services/retriever.py`
- Use `qdrant_client.search()` with `query_filter` on `user_id`
- `top_k=8` default, configurable via env var
- Return typed `RetrievalResult` Pydantic models
- Consider hybrid search (dense + sparse) if Qdrant version supports it

### Dependencies
- Blocked by: STORY-04, STORY-14
- Blocks: STORY-20

---

### [STORY-16] Build SSE Chat Endpoint with Context Assembly

**Type**: Feature
**Jira Type**: Story
**Priority**: High
**Complexity**: Large
**Phase**: Phase 3
**Labels**: `backend`, `api`, `chat`, `sse`, `streaming`

### Description
As a user, I want to ask questions and receive streaming answers so that I can have a natural conversation about my uploaded manuals.

### Acceptance Criteria
- [ ] Given I have processed documents, when I send a message to `POST /chat`, then the API returns an SSE stream with text chunks
- [ ] Given the stream starts, when the first token arrives, then latency is under 3 seconds
- [ ] Given the chat request, when the backend assembles context, then it includes retrieved text chunks and image presigned URLs in the LLM prompt
- [ ] Given I have no documents, when I try to chat, then the API returns `403` with "Upload and wait for processing"

### Technical Notes
- `POST /chat` in `backend/app/routers/chat.py`
- Use FastAPI `StreamingResponse` with `media_type="text/event-stream"`
- Redis guard: check `chat_enabled:{user_id}` exists
- Context assembly: format retrieved chunks into OpenAI-compatible message blocks
- Embed user query with same `nomic-embed-text-v1.5` model
- Stream OpenRouter response chunk by chunk to client

### Dependencies
- Blocked by: STORY-03, STORY-06, STORY-14, STORY-15
- Blocks: STORY-17, STORY-20

---

### [STORY-17] Integrate OpenRouter Streaming with Vision LLM

**Type**: Feature
**Jira Type**: Story
**Priority**: High
**Complexity**: Large
**Phase**: Phase 3
**Labels**: `backend`, `openrouter`, `llm`, `streaming`, `vision`

### Description
As a user, I want the chat to use a vision-capable LLM so that it can reason over both text and retrieved images from my manual.

### Acceptance Criteria
- [ ] Given a chat prompt with text and image URLs, when sent to OpenRouter, then the model returns a coherent answer referencing both modalities
- [ ] Given the model is Qwen 2.5 VL or GPT-4o, when streaming, then each chunk is yielded to the SSE stream in real-time
- [ ] Given an image URL in the prompt, when the model responds, then it can describe or reference the image content accurately
- [ ] Given OpenRouter returns an error mid-stream, when it happens, then the stream closes gracefully with an error event

### Technical Notes
- Use `httpx` with streaming for OpenRouter Chat Completions API
- Model: `openai/gpt-4o` (generation) or `qwen/qwen2.5-vl-72b-instruct`
- Message format: system prompt + context blocks (text + image_url) + user question
- Image blocks use `{"type": "image_url", "image_url": {"url": "..."}}`
- Handle `finish_reason`, `choices`, and `delta` parsing

### Dependencies
- Blocked by: STORY-16
- Blocks: STORY-20

---

### [STORY-18] Create CopilotKit Runtime Proxy to FastAPI

**Type**: Technical
**Jira Type**: Task
**Priority**: High
**Complexity**: Large
**Phase**: Phase 3
**Labels**: `frontend`, `copilotkit`, `api`, `nextjs`

### Description
As a developer, I want CopilotKit v2 to proxy chat requests to our FastAPI backend so that the frontend chat component streams responses from our RAG system.

### Acceptance Criteria
- [ ] Given the CopilotRuntime is configured, when a user sends a chat message, then the request is forwarded to FastAPI `POST /chat`
- [ ] Given the backend returns SSE events, when streamed, then CopilotKit renders them as chat bubbles in the UI
- [ ] Given the backend yields `TEXT_MESSAGE_CHUNK` events, when received, then they are appended to the assistant message in real-time
- [ ] Given the backend sends a `tool_call`, when received, then CopilotKit processes it and renders the appropriate component

### Technical Notes
- Create `frontend/app/api/copilotkit/route.ts`
- Use `CopilotRuntime` with `BuiltInAgent` factory (type: "custom")
- Inside factory: `fetch()` to `http://backend:8000/chat` with `input.messages`
- Read the SSE stream from backend and `yield` AG-UI events (`TEXT_MESSAGE_CHUNK`, `TOOL_CALL_*`)
- Map backend stream events to CopilotKit's expected event format

### Dependencies
- Blocked by: STORY-07, STORY-16
- Blocks: STORY-19, STORY-20

---

### [STORY-19] Build ImageRenderer Component with useRenderTool

**Type**: Feature
**Jira Type**: Story
**Priority**: High
**Complexity**: Medium
**Phase**: Phase 3
**Labels**: `frontend`, `copilotkit`, `react`, `ui`

### Description
As a user, I want retrieved images to appear inline in the chat so that I can see diagrams from my manual without opening the PDF.

### Acceptance Criteria
- [ ] Given the backend invokes `show_image` tool with `{url, caption, page}`, when rendered, then an `<img>` tag appears inline in the chat bubble
- [ ] Given the image loads, when displayed, then it is constrained to `max-w-md` with rounded corners and a border
- [ ] Given a caption is provided, when rendered, then it appears below the image in smaller gray text
- [ ] Given the image fails to load, when errored, then a fallback placeholder with the caption is shown

### Technical Notes
- Create `frontend/components/ImageRenderer.tsx`
- Use CopilotKit's `useRenderTool()` hook (v2 API)
- Register tool name: `"show_image"`
- Props from tool call args: `url`, `caption`, `page`
- Use Next.js `Image` component or standard `<img>` with `src={url}`
- Style with Tailwind: `rounded-lg max-w-md border my-2`

### Dependencies
- Blocked by: STORY-07, STORY-18
- Blocks: STORY-20

---

### [STORY-20] Implement Frontend Upload Panel with Progress Polling

**Type**: Feature
**Jira Type**: Story
**Priority**: High
**Complexity**: Medium
**Phase**: Phase 3
**Labels**: `frontend`, `upload`, `ui`, `polling`

### Description
As a user, I want to drag and drop my PDF and see real-time processing progress so that I know when my manual is ready for chatting.

### Acceptance Criteria
- [ ] Given I am logged in, when I drag a PDF into the upload zone, then it uploads via `POST /upload` and shows a progress indicator
- [ ] Given a `task_id` is returned, when polling `GET /upload/status/{task_id}`, then the UI shows current step (e.g., "Captioning images 2/4")
- [ ] Given processing completes, when status is `completed`, then the chat interface unlocks and shows "Ready to chat"
- [ ] Given processing fails, when status is `failed`, then an error message is shown with a retry option

### Technical Notes
- Create `frontend/components/UploadPanel.tsx` (drag-and-drop zone)
- Create `frontend/components/UploadProgress.tsx` (polling display)
- Use `fetch` with `FormData` for upload
- Poll every 2 seconds using `setInterval` or `useEffect`
- Update UI state: `uploading` → `processing` → `completed` | `failed`
- Chat lock/unlock controlled by `chat_enabled` flag (can derive from document status)

### Dependencies
- Blocked by: STORY-07, STORY-10, STORY-14, STORY-15, STORY-16, STORY-17, STORY-18, STORY-19
- Blocks: STORY-21, STORY-22

---

## Phase 4: Polish, Quotas & Deployment (Week 4)

---

### [STORY-21] Build Document Management Sidebar with Quota Indicators

**Type**: Feature
**Jira Type**: Story
**Priority**: Medium
**Complexity**: Medium
**Phase**: Phase 4
**Labels**: `frontend`, `ui`, `documents`, `quotas`

### Description
As a user, I want to see my uploaded documents, my quota usage, and be able to delete documents so that I can manage my workspace within limits.

### Acceptance Criteria
- [ ] Given I have 2 documents uploaded, when I view the sidebar, then it shows "2 of 3 documents used"
- [ ] Given I have uploaded 3 times this hour, when I view the upload area, then it shows "2 uploads remaining this hour"
- [ ] Given I click delete on a document, when confirmed, then the document and all associated data (Qdrant, MinIO, DB) are removed
- [ ] Given I delete my last document, when completed, then the chat interface locks again with "Upload a manual to start chatting"

### Technical Notes
- Create `frontend/components/DocumentList.tsx`
- Fetch from `GET /documents` endpoint
- Delete via `DELETE /documents/{id}`
- Display quota: `{used} of {max} documents`
- Display rate limit: calculate from Redis or backend response headers
- Show confirmation modal before delete

### Dependencies
- Blocked by: STORY-02, STORY-06, STORY-08, STORY-20
- Blocks: None

---

### [STORY-22] Add Graceful Error Handling and Edge Case Coverage

**Type**: Enhancement
**Jira Type**: Story
**Priority**: Medium
**Complexity**: Medium
**Phase**: Phase 4
**Labels**: `frontend`, `backend`, `error-handling`, `ux`

### Description
As a user, I want clear error messages for every failure scenario so that I know what went wrong and how to fix it.

### Acceptance Criteria
- [ ] Given a rate limit is hit, when the error appears, then it shows the exact retry time (e.g., "Retry in 42 minutes")
- [ ] Given a quota is exceeded, when the error appears, then it suggests deleting a document
- [ ] Given an invalid file type, when uploaded, then the error says "Only PDF files are supported"
- [ ] Given OpenRouter is down, when I try to chat, then the UI shows "AI service temporarily unavailable. Please try again later."

### Technical Notes
- Frontend: Create reusable `ErrorToast` or inline error components
- Backend: Standardize error response format `{ detail: string, code?: string, retry_after?: number }`
- Map all HTTP status codes to user-friendly messages
- Add global error boundary in Next.js
- Log all errors to Langfuse for monitoring

### Dependencies
- Blocked by: STORY-09, STORY-10, STORY-16, STORY-20
- Blocks: None

---

### [STORY-23] Integrate Langfuse Tracing for LLM and Retrieval Monitoring

**Type**: Technical
**Jira Type**: Task
**Priority**: Medium
**Complexity**: Small
**Phase**: Phase 4
**Labels**: `backend`, `langfuse`, `observability`, `monitoring`

### Description
As a developer, I want every LLM call, retrieval, and captioning job traced in Langfuse so that I can debug quality issues and measure costs.

### Acceptance Criteria
- [ ] Given a chat request, when processed, then a Langfuse trace is created with ID matching the chat session
- [ ] Given retrieval runs, when completed, then a span records the Qdrant query, result count, and latency
- [ ] Given the LLM generates a response, when streamed, then a generation event records model, tokens used, and cost
- [ ] Given Langfuse is unreachable, when the app tries to trace, then it logs a warning but does not block the request

### Technical Notes
- Create `backend/app/services/langfuse_monitor.py`
- Use `langfuse` Python SDK
- Decorator pattern: `@trace_retrieval`, `@trace_generation`
- Trace structure: Trace (chat session) → Spans (retrieval, context assembly) → Generation (LLM call)
- Add user feedback scores (thumbs up/down) if time permits

### Dependencies
- Blocked by: STORY-15, STORY-16, STORY-17
- Blocks: None

---

### [STORY-24] Configure Caddy Reverse Proxy and Resource Limits

**Type**: Technical
**Jira Type**: Task
**Priority**: Medium
**Complexity**: Small
**Phase**: Phase 4
**Labels**: `infrastructure`, `caddy`, `deployment`, `devops`

### Description
As an operator, I want Caddy configured as a reverse proxy so that the app is accessible via HTTPS with proper routing to frontend and backend.

### Acceptance Criteria
- [ ] Given Caddy is running, when I visit `https://mydomain.com`, then it serves the Next.js frontend
- [ ] Given API requests to `/api/*`, when made, then Caddy routes them to the FastAPI backend
- [ ] Given the Docker Compose, when Celery worker starts, then it has `mem_limit: 5g` and `cpus: '2.0'` enforced
- [ ] Given the VPS has 12GB RAM, when all services run, then total container usage stays under 8GB

### Technical Notes
- Create `Caddyfile` with reverse proxy rules
- Frontend: `reverse_proxy localhost:3000`
- Backend API: `reverse_proxy localhost:8000` for `/api/*` and `/docs`
- Enable automatic HTTPS (Caddy default)
- Add Docker Compose resource limits for all services
- Document port mappings in README

### Dependencies
- Blocked by: STORY-01
- Blocks: None

---

### [STORY-25] Write README and Perform End-to-End Validation

**Type**: Technical
**Jira Type**: Task
**Priority**: Medium
**Complexity**: Small
**Phase**: Phase 4
**Labels**: `documentation`, `testing`, `e2e`

### Description
As a developer or user, I want comprehensive documentation and a verified end-to-end test so that the app can be deployed and used confidently.

### Acceptance Criteria
- [ ] Given the README, when read, then it includes setup steps, environment variables, and Caddy configuration
- [ ] Given a fresh VPS, when following the README, then `docker compose up` succeeds without undocumented steps
- [ ] Given the full stack is running, when a test user performs login → upload → chat → delete, then all steps complete successfully
- [ ] Given the system runs for 24 hours, when checked, then no memory leaks or crashes are observed

### Technical Notes
- README sections: Quick Start, Environment Variables, Architecture, Deployment, Troubleshooting
- Include `.env.example` with all variables and descriptions
- E2E test script: manual checklist or automated Playwright test
- Document known issues (e.g., Docling memory usage, OpenRouter rate limits)
- Include screenshot or GIF of the chat interface

### Dependencies
- Blocked by: All previous stories
- Blocks: None

---

## Story Dependency Graph

```
STORY-01 (Docker)
├── STORY-02 (DB Schema)
│   └── STORY-10 (Upload Endpoint)
│       └── STORY-12 (Docling)
│           └── STORY-13 (Captioning)
│               └── STORY-14 (Embedding)
│                   └── STORY-20 (Upload UI)
│                       └── STORY-21 (Doc Mgmt)
├── STORY-03 (Redis)
│   ├── STORY-10 (Upload Endpoint)
│   ├── STORY-12 (Docling)
│   ├── STORY-16 (Chat SSE)
│   └── STORY-22 (Error Handling)
├── STORY-04 (Qdrant)
│   ├── STORY-14 (Embedding)
│   └── STORY-15 (Retrieval)
│       └── STORY-16 (Chat SSE)
├── STORY-05 (Auth.js)
│   └── STORY-06 (JWT Verify)
│       ├── STORY-10 (Upload Endpoint)
│       ├── STORY-16 (Chat SSE)
│       ├── STORY-18 (CopilotKit Proxy)
│       └── STORY-21 (Doc Mgmt)
├── STORY-07 (Next.js Scaffold)
│   ├── STORY-18 (CopilotKit Proxy)
│   │   └── STORY-19 (ImageRenderer)
│   │       └── STORY-20 (Upload UI)
│   └── STORY-22 (Error Handling)
├── STORY-08 (MinIO)
│   ├── STORY-10 (Upload Endpoint)
│   ├── STORY-13 (Captioning)
│   └── STORY-21 (Doc Mgmt)
├── STORY-09 (Pre-Validation)
│   └── STORY-10 (Upload Endpoint)
├── STORY-11 (Celery)
│   ├── STORY-12 (Docling)
│   └── STORY-13 (Captioning)
├── STORY-15 (Retrieval)
│   └── STORY-16 (Chat SSE)
│       └── STORY-17 (OpenRouter)
│           └── STORY-23 (Langfuse)
└── STORY-24 (Caddy)

STORY-25 (README/E2E) depends on ALL
```

---

## Jira Integration Note

> Atlassian MCP is **not configured**. To push these stories to Jira automatically:
> 1. Get an API token from https://id.atlassian.com/manage/api-tokens
> 2. Configure `.mcp.json` with Atlassian MCP server credentials
> 3. Re-run this command with `--project` and `--epic` flags
>
> Manual creation: Copy each story section above into Jira as a Story/Task.

---

*Generated: 2025-01-15*
*Source PRD: .agents/PRDs/PRD.md*
*Total Stories: 25*
