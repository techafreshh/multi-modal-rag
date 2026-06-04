# Product Requirements Document (PRD)

## Multi-Modal RAG Manual Assistant

---

## 1. Executive Summary

The Multi-Modal RAG Manual Assistant is a web application that enables users to upload instruction manuals and technical documents (as PDFs) and ask questions about them via a conversational chat interface. Unlike traditional RAG systems that only retrieve text, this product retrieves **both relevant text passages and visual diagrams/images** from the document, leveraging vision-capable language models to provide grounded, accurate answers.

The product targets individuals and small teams who need to quickly extract information from dense technical manuals, setup guides, or documentation that relies heavily on visual diagrams (e.g., assembly instructions, wiring diagrams, configuration screenshots). The core value proposition is **reducing the time and friction of finding specific procedural or visual information** inside long, image-rich documents.

The MVP will support persistent multi-user accounts via GitHub OAuth, per-user document quotas, rate-limited uploads, and a CopilotKit-powered chat interface with real-time upload status and inline image rendering. Deployment is intended for a self-managed VPS using Docker Compose, integrating with the user's existing Redis, PostgreSQL, MinIO, Qdrant, and Langfuse infrastructure.

---

## 2. Mission

**Mission Statement:**
Empower users to instantly understand and act on complex visual documentation by bridging the gap between static PDF manuals and intelligent, multi-modal conversational search.

**Core Principles:**
1. **Visual-First Understanding:** Text and images are equally important; neither should be lost in retrieval.
2. **Resource Respect:** The system must operate within tight CPU/RAM constraints and never degrade existing VPS services.
3. **Privacy & Control:** User documents and data remain on the user's own infrastructure; no persistent cloud dependency for core functions.
4. **Feedback-Rich UX:** Users always know the status of their uploads, the limits they have, and why an action may be blocked.
5. **Measurable Quality:** Every chat interaction is monitored and traceable to continuously improve retrieval and generation quality.

---

## 3. Target Users

### Primary User Personas

| Persona | Role | Pain Point |
|---|---|---|
| **DIY Enthusiast** | Individual setting up hardware (3D printers, home servers, electronics) | Manuals are 50+ pages with tiny diagrams; hard to locate specific steps quickly. |
| **IT/System Admin** | Professional configuring enterprise hardware/software | Needs to cross-reference text instructions with screenshots/diagrams during setup. |
| **Technical Writer** | Reviews and validates product documentation | Wants to query drafts to verify consistency between text descriptions and visual figures. |

### Technical Comfort Level
- **Moderate to high.** Users are comfortable with web apps and chat interfaces but are not expected to understand vector databases or embedding models.
- Primary interaction is drag-and-drop PDF upload followed by natural language questions.

### Key User Needs
1. **Rapid Visual Lookup:** "Show me the diagram for the filter replacement."
2. **Procedure Clarification:** "What do I do after step 4 in the assembly guide?"
3. **Cross-Reference:** "Does the warning on page 3 apply to the diagram on page 7?"
4. **Progress Awareness:** Know exactly when a document is ready for querying and how many uploads remain.

---

## 4. MVP Scope

### In Scope

#### Core Functionality
- [ ] GitHub OAuth login via Auth.js (Next.js)
- [ ] Persistent user accounts and document ownership
- [ ] PDF upload with pre-validation (page count ≤ 10, image presence check, size ≤ 100MB)
- [ ] Asynchronous document processing pipeline (Docling → image extraction → captioning → embedding)
- [ ] Per-user upload rate limiting (5 uploads/hour via Redis)
- [ ] Per-user document quotas (max 3 documents, 10 pages each)
- [ ] Chat interface locked until at least one document is fully processed
- [ ] Multi-modal RAG retrieval (text chunks + image captions from Qdrant)
- [ ] Vision-capable LLM answer generation with streaming (OpenRouter)
- [ ] Inline image rendering in chat via CopilotKit Generative UI
- [ ] Manual document deletion (cleanup Qdrant, MinIO, PostgreSQL)
- [ ] Upload progress/status indicator in UI

#### Technical
- [ ] FastAPI backend with structured routers and services
- [ ] Celery worker for async PDF processing (concurrency = 1 due to VPS constraints)
- [ ] Docker Compose orchestration (frontend, backend, celery worker)
- [ ] Local text embeddings (nomic-embed-text-v1.5, CPU-only)
- [ ] Qdrant vector database with metadata filtering by `user_id`
- [ ] MinIO for image and temporary PDF storage with presigned URL serving
- [ ] PostgreSQL for relational data (users, documents, chat messages)
- [ ] Redis for rate limiting, Celery broker, and feature flags
- [ ] Langfuse tracing for all LLM calls and retrievals
- [ ] Caddy reverse proxy configuration

#### Integration
- [ ] OpenRouter API integration for vision LLM (captioning + generation)
- [ ] CopilotKit v2 frontend components (`CopilotSidebar`, `CopilotChat`)
- [ ] CopilotRuntime `BuiltInAgent` factory proxying to FastAPI backend
- [ ] MinIO presigned URL generation in backend
- [ ] Auth.js session propagation to backend via JWT

#### Deployment
- [ ] Single VPS Docker Compose setup
- [ ] Environment variable configuration (.env)
- [ ] Health check endpoints
- [ ] Resource-constrained container limits (Celery worker capped at 5GB RAM)

### Out of Scope

#### Core Functionality
- [ ] Real-time collaborative editing or shared documents
- [ ] Support for non-PDF document types (Word, PowerPoint, HTML)
- [ ] OCR for scanned/image-only PDFs (Docling handles this if possible, but not a dedicated focus)
- [ ] Advanced image-to-image search (CLIP embeddings deferred)
- [ ] Automatic page refresh / real-time sync across tabs
- [ ] Mobile-native application (web responsive only)
- [ ] In-document highlighting or annotation tools

#### Technical
- [ ] GPU acceleration for embeddings or inference
- [ ] Horizontal scaling or Kubernetes deployment
- [ ] Automated database migrations beyond Alembic setup
- [ ] CDN for image serving (MinIO presigned URLs sufficient for MVP)
- [ ] Backup/restore automation for user data

#### Integration
- [ ] Additional OAuth providers (Google, GitLab, etc.)
- [ ] CopilotKit Cloud or premium CopilotKit features
- [ ] Slack/Teams/Discord bot integrations
- [ ] Email notifications for processing completion

#### Deployment
- [ ] CI/CD pipeline
- [ ] Staging environment separate from production
- [ ] Automated SSL certificate renewal beyond Caddy's built-in automation

---

## 5. User Stories

### Primary User Stories

**US-1: Login & Onboarding**
> As a **new user**, I want to **log in with my GitHub account**, so that **I can securely access my uploaded documents across sessions without creating a new password**.
> *Example: Alex clicks "Sign in with GitHub", authorizes the app, and is immediately dropped into the chat interface.*

**US-2: Upload a Manual**
> As a **logged-in user**, I want to **drag and drop my PDF manual into the chat sidebar**, so that **the system begins processing it and I can see real-time progress**.
> *Example: Alex drops a 10-page router setup guide. A progress bar shows "Extracting images (3/5)..." and then "Embedding content..." before changing to "Ready to chat."*

**US-3: Ask a Text Question**
> As a **user with a processed document**, I want to **ask "How do I reset the device to factory defaults?"**, so that **I receive a concise, accurate answer grounded in the manual text**.
> *Example: The assistant replies: "Hold the reset button for 10 seconds until the LED blinks orange. See the diagram below."*

**US-4: Receive Visual Answers**
> As a **user asking about a diagram**, I want to **see the actual image from the manual inline with the text response**, so that **I don't have to open the original PDF to understand the answer**.
> *Example: After asking about "the wiring diagram for the fan connector", the chat displays the exact figure from page 7 of the manual, captioned and zoomable.*

**US-5: Manage My Documents**
> As a **user with multiple uploaded manuals**, I want to **view a list of my documents and delete ones I no longer need**, so that **I stay within my 3-document quota and keep my workspace organized**.
> *Example: Alex sees "Router Manual v2.pdf", "3D Printer Assembly.pdf", and "Server Rack Guide.pdf" in a sidebar panel. He deletes the server guide to free a slot.*

**US-6: Understand Upload Limits**
> As a **user approaching my quota**, I want to **see clear warnings like "2 of 3 documents used" and "3 uploads remaining this hour"**, so that **I'm not surprised by rate limit or quota rejections**.
> *Example: The upload button is disabled with a tooltip: "Upload limit reached (3/3 docs). Delete a document to upload more."*

**US-7: Chat History Persistence**
> As a **returning user**, I want to **see my previous chat messages with a document**, so that **I can pick up where I left off without re-asking questions**.
> *Example: Alex logs in the next day and sees his entire conversation about the router manual, including the images that were retrieved.*

### Technical User Stories

**US-8: Resource Protection**
> As a **system operator**, I want to **enforce strict memory and CPU limits on the Celery worker**, so that **Docling processing does not crash other services on the VPS**.

**US-9: Observability**
> As a **developer/maintainer**, I want to **trace every LLM call, retrieval, and captioning job in Langfuse**, so that **I can debug quality issues and measure token costs**.

---

## 6. Core Architecture & Patterns

### High-Level Architecture

The application follows a **decoupled three-tier architecture**:

1. **Frontend Tier:** Next.js 15 (App Router) + CopilotKit v2 handles UI, auth, and chat streaming.
2. **API Tier:** FastAPI serves as the orchestration layer, handling uploads, auth validation, retrieval, and proxying to LLMs.
3. **Worker Tier:** Celery workers handle CPU-intensive, asynchronous tasks (Docling parsing, image captioning, embedding).

**Data Flow Pattern:**
- **Ingestion:** Upload → FastAPI validation → MinIO temp → Celery queue → Docling parse → MinIO images → OpenRouter captioning → nomic embedding → Qdrant upsert → PostgreSQL metadata
- **Retrieval:** Chat query → FastAPI auth check → Query embedding → Qdrant search (filtered by `user_id`) → Context assembly (text + image presigned URLs) → OpenRouter streaming → CopilotKit SSE → Frontend rendering

### Directory Structure

```
multimodal-rag-manual/
├── docker-compose.yml          # Orchestration: frontend, backend, celery
├── .env                        # All environment variables
├── Caddyfile                   # Reverse proxy rules
├── frontend/                   # Next.js 15 + CopilotKit v2
│   ├── app/
│   │   ├── layout.tsx          # Root layout with CopilotKitProvider + AuthProvider
│   │   ├── page.tsx            # Main chat page
│   │   ├── globals.css         # Tailwind + CopilotKit styles
│   │   ├── api/
│   │   │   ├── auth/[...nextauth]/route.ts   # Auth.js GitHub OAuth
│   │   │   ├── copilotkit/route.ts           # CopilotRuntime proxy
│   │   │   └── (other API routes as needed)
│   │   └── (auth)/login/page.tsx
│   ├── components/
│   │   ├── CopilotChatWrapper.tsx   # Chat + upload panel integration
│   │   ├── ImageRenderer.tsx        # useRenderTool for inline images
│   │   ├── UploadPanel.tsx          # Drag-and-drop + status
│   │   ├── UploadProgress.tsx       # Real-time progress bar/polling
│   │   ├── DocumentList.tsx         # Sidebar document management
│   │   ├── DeleteDocumentButton.tsx # Cleanup trigger
│   │   └── Header.tsx               # User info + logout
│   ├── lib/
│   │   ├── auth.ts                  # Auth.js config (GitHub provider)
│   │   ├── session.ts               # JWT helper for API calls
│   │   └── api-client.ts            # Typed fetch helpers
│   └── package.json
├── backend/                    # FastAPI + Celery
│   ├── app/
│   │   ├── main.py             # FastAPI app factory, lifespan events
│   │   ├── config.py           # Pydantic Settings (env var validation)
│   │   ├── dependencies.py     # Auth deps (JWT verify), DB session, MinIO client
│   │   ├── routers/
│   │   │   ├── upload.py       # POST /upload, GET /upload/status/{task_id}
│   │   │   ├── chat.py         # POST /chat (SSE streaming)
│   │   │   ├── documents.py    # GET /documents, DELETE /documents/{id}
│   │   │   ├── cleanup.py      # POST /cleanup/{doc_id} or /cleanup/all
│   │   │   └── health.py       # GET /health, GET /health/db, /health/qdrant
│   │   ├── services/
│   │   │   ├── docling_parser.py      # Docling PDF → markdown + images
│   │   │   ├── image_captioner.py     # OpenRouter Qwen 2.5 VL captioning
│   │   │   ├── embedder.py            # nomic-embed-text-v1.5 (sentence-transformers)
│   │   │   ├── retriever.py           # Qdrant search + context assembly
│   │   │   ├── minio_service.py       # Upload, get, presigned URL helpers
│   │   │   ├── rate_limiter.py        # Redis-based upload limits
│   │   │   ├── langfuse_monitor.py    # Trace/span decorators
│   │   │   └── auth.py                # GitHub user info sync, JWT validation
│   │   ├── db/
│   │   │   ├── models.py       # SQLAlchemy: User, Document, Image, ChatMessage
│   │   │   ├── engine.py       # Async engine + session factory
│   │   │   └── migrations/     # Alembic migration scripts
│   │   └── workers/
│   │       └── tasks.py        # Celery tasks: process_pdf
│   ├── celery_worker.py        # Celery app bootstrap
│   ├── requirements.txt
│   ├── Dockerfile
│   └── alembic.ini
└── README.md                   # Setup, env vars, deployment guide
```

### Key Design Patterns

1. **Repository Pattern:** All database interactions go through service modules; routers are thin.
2. **CQRS (lightweight):** Reads (chat, document list) are synchronous; writes (upload processing) are async via Celery.
3. **Dependency Injection:** FastAPI `Depends()` for auth, DB sessions, and service clients.
4. **Event Streaming:** Backend-to-frontend chat uses SSE (Server-Sent Events) via CopilotKit's AG-UI protocol.
5. **Polling for Async Jobs:** Frontend polls `GET /upload/status/{task_id}` for ingestion progress.
6. **Multi-Tenant Isolation:** All Qdrant payloads include `user_id`; all queries filter by it.

---

## 7. Tools/Features

### Feature 1: PDF Upload & Pre-Validation

**Purpose:** Accept user PDFs, enforce quotas, and reject invalid documents before expensive processing.

**Operations:**
- `POST /upload` — Receives multipart file + JWT session header.
- `GET /upload/status/{task_id}` — Pollable status endpoint.

**Key Features:**
- PyMuPDF lightweight inspection: page count, image detection, file size.
- Redis atomic increment for rate limiting (`upload_count:{user_id}`, TTL 3600s).
- PostgreSQL quota check: `COUNT(documents WHERE user_id = ?) < 3`.
- On validation pass: save to MinIO temp bucket, enqueue Celery task, return `task_id`.
- On failure: return structured error (`413` for page count, `400` for no images, `429` for rate limit, `403` for quota).

**Upload Status States:**
- `queued` → `parsing` → `captioning` → `embedding` → `completed` | `failed`

### Feature 2: Document Processing Pipeline (Celery Worker)

**Purpose:** Transform raw PDFs into searchable, multi-modal chunks.

**Operations:**
- Celery task `process_pdf(document_id: UUID)`

**Pipeline Steps:**
1. Download PDF from MinIO temp bucket.
2. **Docling parse** (`hi_res` strategy if available, else default):
   - Extract markdown with layout.
   - Export images to temporary directory.
3. **Image handling**:
   - For each extracted image: upload to MinIO `images/{user_id}/{doc_id}/page_{p}_img_{i}.png`.
   - Call OpenRouter `qwen/qwen2.5-vl-72b-instruct` (or equivalent) to generate a descriptive caption.
   - Save image record to PostgreSQL with caption.
4. **Text chunking**:
   - Split markdown into semantic chunks (by headings, max ~500 tokens).
   - For each chunk referencing a figure, embed the caption text alongside.
5. **Embedding**:
   - Embed each text chunk + image caption using `sentence-transformers/nomic-embed-text-v1.5`.
   - Upsert to Qdrant collection `manual_chunks` with payload: `{user_id, doc_id, type: "text"|"image_caption", content, image_url?, page_number}`.
6. Update PostgreSQL `Document.status = "completed"`.
7. Set Redis `chat_enabled:{user_id}`.

### Feature 3: Multi-Modal RAG Chat

**Purpose:** Answer user questions using retrieved text and images.

**Operations:**
- `POST /chat` — SSE streaming endpoint.

**Key Features:**
- Redis guard: deny with `403` if `chat_enabled:{user_id}` is absent.
- Embed user query with nomic model.
- Qdrant search: `top_k=8`, filtered by `user_id`, hybrid search (dense + sparse if Qdrant supports it).
- **Context assembly:**
  - Text chunks included verbatim.
  - Image-caption results: generate MinIO presigned URL (15-min expiry), include caption as context.
- **LLM prompt construction:**
  - System prompt: "You are a helpful assistant answering questions based on the user's uploaded manual. Use the provided text and images. Cite page numbers when possible."
  - User content blocks: `[text chunk 1]`, `[image: <presigned_url> caption: ...]`, `Question: ...`
- Stream response from OpenRouter `qwen/qwen2.5-vl-72b-instruct` (or `openai/gpt-4o`) via SSE.
- **Langfuse trace:** Trace ID = chat session ID. Spans for retrieval, context assembly, generation.

**CopilotKit Integration:**
- Backend yields `TEXT_MESSAGE_CHUNK` events for prose.
- When the LLM references an image, the backend invokes a tool call `show_image` with `{url, caption, page}`.
- CopilotKit frontend renders `show_image` via `useRenderTool` into an `<img>` element.

### Feature 4: Document Management

**Purpose:** Allow users to view and delete their uploaded documents.

**Operations:**
- `GET /documents` — List user's documents with metadata (filename, page count, status, created_at).
- `DELETE /documents/{doc_id}` — Remove document and all associated data.

**Cleanup Actions (per document):**
- Delete Qdrant points where `doc_id == x`.
- Delete MinIO objects under `images/{user_id}/{doc_id}/` and `temp/{user_id}/{doc_id}`.
- Delete PostgreSQL `Image` and `Document` rows.
- If this was the last document, clear Redis `chat_enabled:{user_id}`.

### Feature 5: Rate Limiting & Quotas

**Purpose:** Prevent abuse and protect VPS resources.

**Operations:**
- Redis `INCR upload_count:{user_id}` with `EXPIRE 3600` on first increment.
- Check current count before accepting upload.
- PostgreSQL `SELECT COUNT(*) FROM documents WHERE user_id = ?` before accepting upload.

---

## 8. Technology Stack

### Frontend

| Technology | Version | Purpose |
|---|---|---|
| Next.js | 15.x | React framework (App Router) |
| React | 19.x | UI library |
| TypeScript | 5.6+ | Type safety |
| Tailwind CSS | 3.4+ | Styling |
| CopilotKit | ^2.0 | Chat components, runtime, Generative UI |
| Auth.js (Next-Auth v5) | ^5.0 | GitHub OAuth, JWT sessions |

### Backend

| Technology | Version | Purpose |
|---|---|---|
| Python | 3.11 | Runtime |
| FastAPI | ^0.115 | API framework |
| Uvicorn | ^0.32 | ASGI server |
| SQLAlchemy | ^2.0 | ORM |
| Alembic | ^1.14 | DB migrations |
| Celery | ^5.4 | Async task queue |
| Pydantic | ^2.9 | Settings & validation |
| PyMuPDF (fitz) | ^1.24 | PDF pre-validation |
| Docling | ^2.0 | PDF parsing (text + images) |
| sentence-transformers | ^3.2 | nomic-embed-text-v1.5 inference |
| Qdrant Client | ^1.12 | Vector DB client |
| MinIO Python SDK | ^7.2 | Object storage client |
| Redis (py-redis) | ^5.2 | Rate limiting, Celery broker |
| Langfuse | ^2.0 | Observability SDK |
| httpx | ^0.27 | OpenRouter API calls |

### Infrastructure (Existing on VPS)

| Service | Version | Purpose |
|---|---|---|
| Redis | 7.x | Celery broker, rate limit store, feature flags |
| PostgreSQL | 15.x | Relational data |
| MinIO | latest | Image & temp PDF storage |
| Qdrant | 1.12+ | Vector database |
| Langfuse | latest | Tracing & monitoring |
| Caddy | 2.x | Reverse proxy & SSL (host-level) |

### External APIs

| Service | Purpose |
|---|---|
| OpenRouter | Vision LLM (Qwen 2.5 VL / GPT-4o) for captioning and generation |
| GitHub OAuth | User authentication |

---

## 9. Security & Configuration

### Authentication & Authorization

- **Auth.js (Next-Auth v5)** with GitHub provider.
- **JWT sessions:** Encrypted in cookies, passed to FastAPI via `Authorization: Bearer <token>` header.
- **FastAPI validation:** Custom `get_current_user()` dependency verifies JWT signature against Auth.js secret, syncs/creates user in PostgreSQL.
- **Scope:** Users can only access their own documents and chat history. All DB queries and Qdrant filters enforce `user_id` isolation.

### Configuration Management

**Environment Variables (.env):**

```bash
# Auth
NEXTAUTH_URL=http://localhost:3000
NEXTAUTH_SECRET=<random_secret>
GITHUB_CLIENT_ID=<github_app_id>
GITHUB_CLIENT_SECRET=<github_app_secret>

# Frontend → Backend
COPILOT_RUNTIME_URL=http://backend:8000

# Backend
APP_ENV=development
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
OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
OPENROUTER_MODEL_CAPTIONING=qwen/qwen2.5-vl-72b-instruct
OPENROUTER_MODEL_GENERATION=openai/gpt-4o

# Quotas & Limits
MAX_DOCUMENTS_PER_USER=3
MAX_PAGES_PER_DOCUMENT=10
MAX_FILE_SIZE_MB=100
MAX_UPLOADS_PER_HOUR=5

# Langfuse
LANGFUSE_PUBLIC_KEY=<key>
LANGFUSE_SECRET_KEY=<secret>
LANGFUSE_HOST=http://langfuse:3000
```

### Security Scope

**In Scope:**
- [ ] JWT-based API authentication
- [ ] Per-user data isolation (row-level + Qdrant payload filtering)
- [ ] File type validation (PDF only via MIME type and magic bytes)
- [ ] File size limits enforced before stream consumption
- [ ] MinIO presigned URLs (time-limited, not publicly listable)
- [ ] Rate limiting on uploads (Redis)
- [ ] Docker network isolation (services only accessible via internal Docker network except Caddy)
- [ ] Caddy automatic HTTPS in production

**Out of Scope (MVP):**
- [ ] Content Security Policy (CSP) headers
- [ ] Input sanitization beyond basic validation (XSS is mitigated by React escaping)
- [ ] DDoS protection (relies on VPS provider / Caddy rate limiting)
- [ ] Data encryption at rest (relies on VPS disk encryption if enabled)
- [ ] Audit logs for compliance

### Deployment Considerations

- Docker Compose network: `bridge` or custom named network.
- Caddy runs on the **host** (not in Docker) and reverse-proxies to Next.js (`localhost:3000`) and FastAPI (`localhost:8000`).
- All internal services (Redis, Postgres, MinIO, Qdrant, Langfuse) are already running on the host and accessible via Docker `host.docker.internal` or direct host IP.
- Celery worker container must have `mem_limit: 5g` and `cpus: '2.0'` to protect host resources.

---

## 10. API Specification

### Authentication

All endpoints except `/health` require `Authorization: Bearer <jwt_token>` header.

### Endpoints

#### `POST /upload`

**Description:** Upload and validate a PDF document.

**Request:**
```http
POST /upload HTTP/1.1
Content-Type: multipart/form-data
Authorization: Bearer <jwt>

file: <binary_pdf>
```

**Response (200 OK):**
```json
{
  "task_id": "uuid",
  "status": "queued",
  "message": "Document accepted for processing."
}
```

**Response (429 Too Many Requests):**
```json
{
  "detail": "Upload limit reached: 5 uploads per hour exceeded. Retry in 42 minutes."
}
```

**Response (403 Forbidden - Quota):**
```json
{
  "detail": "Document quota exceeded. Max 3 documents allowed. Delete an existing document first."
}
```

**Response (413 Payload Too Large):**
```json
{
  "detail": "File too large. Max size is 100MB."
}
```

**Response (400 Bad Request - No Images):**
```json
{
  "detail": "PDF does not contain any images. This app is designed for visual manuals."
}
```

**Response (400 Bad Request - Page Count):**
```json
{
  "detail": "Document has 24 pages. Max allowed is 10 pages."
}
```

---

#### `GET /upload/status/{task_id}`

**Description:** Poll the status of an upload job.

**Response (200 OK):**
```json
{
  "task_id": "uuid",
  "status": "captioning",
  "progress": {
    "current_step": 3,
    "total_steps": 5,
    "step_name": "Captioning images (2/4)"
  },
  "document_id": "uuid_or_null",
  "error": null
}
```

---

#### `POST /chat`

**Description:** Send a message and receive a streaming SSE response.

**Request:**
```json
{
  "message": "How do I replace the air filter?",
  "session_id": "uuid"
}
```

**Response:** `text/event-stream`

```
event: text_message_chunk
data: {"type": "TEXT_MESSAGE_CHUNK", "role": "assistant", "messageId": "msg-1", "delta": "To replace the air filter, first..."}

event: tool_call_start
data: {"type": "TOOL_CALL_START", "name": "show_image", "id": "call-1"}

event: tool_call_args
data: {"type": "TOOL_CALL_ARGS", "id": "call-1", "args": {"url": "https://minio...", "caption": "Filter location diagram", "page": 7}}

event: text_message_chunk
data: {"type": "TEXT_MESSAGE_CHUNK", "role": "assistant", "messageId": "msg-1", "delta": "...located behind the front panel."}
```

**Response (403 Forbidden):**
```json
{
  "detail": "No processed documents found. Upload and wait for processing to complete before chatting."
}
```

---

#### `GET /documents`

**Response (200 OK):**
```json
{
  "documents": [
    {
      "id": "uuid",
      "filename": "Router_Setup_Guide.pdf",
      "page_count": 8,
      "status": "completed",
      "created_at": "2025-01-15T10:00:00Z",
      "image_count": 12
    }
  ],
  "quota": {
    "used": 1,
    "max": 3
  }
}
```

---

#### `DELETE /documents/{doc_id}`

**Response (204 No Content)** — Document and all associated data removed.

---

#### `POST /cleanup/all`

**Description:** Delete all user documents and chat history.

**Response (204 No Content)**

---

#### `GET /health`

**Response (200 OK):**
```json
{
  "status": "ok",
  "version": "0.1.0"
}
```

---

## 11. Success Criteria

### MVP Success Definition
A user can log in with GitHub, upload a 10-page PDF manual containing images, wait for processing to complete, ask questions in a chat interface, and receive answers that include both relevant text and inline images from the manual. The system operates reliably on a 6 vCPU / 12GB RAM VPS without degrading existing services.

### Functional Requirements

- [ ] User can authenticate via GitHub OAuth.
- [ ] User can upload a PDF up to 100MB.
- [ ] System rejects PDFs with >10 pages.
- [ ] System rejects PDFs with zero images.
- [ ] System enforces max 3 documents per user.
- [ ] System enforces max 5 uploads per hour per user.
- [ ] Upload progress is visible and accurate in the UI.
- [ ] Chat interface is disabled until at least one document is processed.
- [ ] Chat answers cite retrieved text chunks.
- [ ] Chat answers display relevant images inline.
- [ ] Images are served via secure presigned URLs.
- [ ] User can view a list of uploaded documents.
- [ ] User can delete individual documents.
- [ ] User can delete all documents and chat history.
- [ ] Chat history persists across sessions for the same user.

### Quality Indicators

| Metric | Target |
|---|---|
| Upload processing success rate | ≥ 95% |
| Average processing time (10 pages) | < 5 minutes |
| Chat response latency (time to first token) | < 3 seconds |
| Retrieval relevance (manual spot-check) | Top-3 results contain answer ≥ 80% of queries |
| System uptime | ≥ 99% (excluding planned restarts) |
| VPS memory usage spike during processing | < 5GB (Celery worker limit) |

### User Experience Goals

- Time from upload drop to "Ready to chat" is transparently communicated.
- No user action results in silent failure; all errors are surfaced in UI.
- Mobile viewport is functional (responsive layout), though desktop is primary.
- Inline images load within 2 seconds of text arrival.

---

## 12. Implementation Phases

### Phase 1: Foundation & Infrastructure (Week 1)

**Goal:** Scaffold the entire project, Docker Compose setup, database schema, and basic auth flow.

**Deliverables:**
- [ ] `docker-compose.yml` with frontend, backend, and Celery worker services.
- [ ] Backend FastAPI skeleton with health endpoints.
- [ ] PostgreSQL schema (User, Document, Image, ChatMessage) via Alembic.
- [ ] MinIO service wrapper (upload, presigned URL).
- [ ] Redis connection and basic rate limiter utility.
- [ ] Qdrant collection creation script (`manual_chunks` with payload schema).
- [ ] Next.js scaffold with Tailwind and CopilotKit v2 installation.
- [ ] Auth.js GitHub OAuth configuration and login/logout UI.
- [ ] FastAPI JWT verification dependency.
- [ ] Caddyfile for reverse proxy.

**Validation Criteria:**
- `docker compose up` brings up all services without errors.
- User can log in via GitHub and see their email in the UI header.
- `GET /health/db` and `GET /health/qdrant` return `ok`.

---

### Phase 2: Ingestion Pipeline (Week 2)

**Goal:** Build the complete upload → process → embed flow.

**Deliverables:**
- [ ] `POST /upload` with PyMuPDF pre-validation (pages, images, size, quotas, rate limits).
- [ ] Celery worker bootstrapped with Redis broker.
- [ ] Docling integration: parse PDF, extract markdown, export images.
- [ ] Image captioning service calling OpenRouter Qwen 2.5 VL.
- [ ] nomic-embed-text-v1.5 embedding service (local inference).
- [ ] Qdrant upsert logic with `user_id`, `doc_id`, `type`, `page_number` metadata.
- [ ] PostgreSQL document status tracking.
- [ ] `GET /upload/status/{task_id}` endpoint.
- [ ] Frontend `UploadPanel` with drag-and-drop and `UploadProgress` polling component.
- [ ] Chat lock/unlock UI based on `chat_enabled` Redis flag.

**Validation Criteria:**
- Upload a 5-page PDF with images; within 5 minutes, status reaches `completed`.
- Qdrant collection contains vectors with correct metadata.
- MinIO `images/` bucket contains extracted images.
- PostgreSQL `documents` row shows `status = completed`.

---

### Phase 3: Chat & Retrieval (Week 3)

**Goal:** Implement the full RAG chat experience with streaming and inline images.

**Deliverables:**
- [ ] `POST /chat` SSE endpoint with query embedding and Qdrant retrieval.
- [ ] Context assembly: text chunks + image presigned URLs + captions.
- [ ] OpenRouter streaming integration (GPT-4o or Qwen 2.5 VL).
- [ ] Langfuse tracing for retrieval and generation spans.
- [ ] CopilotKit `BuiltInAgent` factory in Next.js API route proxying to FastAPI.
- [ ] `ImageRenderer` component using `useRenderTool` or `useComponent`.
- [ ] Chat message persistence in PostgreSQL.
- [ ] Global chat scope: retrieve from all user documents.
- [ ] Frontend document list sidebar with delete buttons.
- [ ] `DELETE /documents/{id}` and `POST /cleanup/all` endpoints.

**Validation Criteria:**
- User asks a question; receives streaming text response.
- If answer references an image, `show_image` tool renders inline within 2 seconds.
- Langfuse dashboard shows traces with retrieval + generation spans.
- Deleting a document removes all Qdrant points, MinIO objects, and DB rows.

---

### Phase 4: Polish, Quotas & Deployment (Week 4)

**Goal:** Harden the application, enforce all limits, optimize for VPS constraints, and document deployment.

**Deliverables:**
- [ ] Frontend quota indicators ("2 of 3 documents", "3 uploads remaining this hour").
- [ ] Graceful error handling for all edge cases (rate limits, quota, invalid files, processing failures).
- [ ] Celery worker resource limits in Docker Compose (5GB RAM, 2 CPUs).
- [ ] Backend error logging and basic alerting (Langfuse error tracking).
- [ ] Responsive design pass for mobile viewports.
- [ ] README with setup instructions, environment variable reference, and Caddy configuration.
- [ ] `.env.example` file.
- [ ] Final end-to-end test: full user journey from login → upload → chat → delete.

**Validation Criteria:**
- Attempting a 4th document shows clear UI block with explanation.
- Attempting 6th upload in one hour shows rate limit message with retry time.
- System runs for 24 hours without memory leaks or crashes.
- All functional requirements from Section 11 are satisfied.

---

## 13. Future Considerations

### Post-MVP Enhancements
- **Image-to-Image Search:** Add CLIP embeddings for direct visual similarity queries ("find diagrams similar to this").
- **Multi-Document Selection:** Allow users to scope chat to specific documents rather than global search.
- **Chat Threads:** Multiple concurrent chat sessions per user with separate histories.
- **Feedback Loop:** Thumbs up/down on answers to fine-tune retrieval with user preferences.
- **Page-Level Vision RAG (ColPali):** Switch to page-screenshot + ColQwen2 for layout-heavy documents if VPS gets GPU upgrade.

### Integration Opportunities
- **Webhook Support:** Notify external systems when document processing completes.
- **API Keys:** Allow service-to-service usage without browser login.
- **Slack Bot:** Deploy as a Slack app for team manual lookups.

### Advanced Features
- **OCR Fallback:** Dedicated Tesseract or EasyOCR pipeline for scanned/image-only PDFs.
- **Table Extraction:** Retrieve and render structured tables as formatted Markdown or HTML.
- **Citation Highlighting:** Show which chunks/images were used to generate the answer.

---

## 14. Risks & Mitigations

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| **Docling OOM on large/complex PDFs** | Medium | High | Strict 10-page limit; 5GB container memory cap; PyMuPDF pre-validation rejects oversized files before Docling sees them. |
| **OpenRouter API downtime or rate limits** | Medium | High | Implement circuit breaker pattern; fallback to cached captions if generation fails; display user-friendly retry message. |
| **VPS resource exhaustion during peak usage** | Medium | High | Celery concurrency = 1; memory limits on all containers; monitor with Langfuse + basic alerting. |
| **Retrieval quality is poor for image-heavy answers** | Medium | Medium | Image captions are critical fallback; if quality is low, allow user to manually browse document images in sidebar. |
| **CopilotKit v2 breaking changes or limitations** | Low | Medium | Pin exact version in `package.json`; abstract chat rendering so a custom UI could be swapped in if needed. |

---

## 15. Appendix

### Related Documents
- This PRD is the primary planning artifact for the Multi-Modal RAG Manual Assistant.
- Implementation tracking and task breakdown will be managed via the project's task tracker after plan approval.

### Key Dependencies & Links

| Dependency | URL | Notes |
|---|---|---|
| CopilotKit | https://docs.copilotkit.ai | Frontend chat framework v2 |
| Docling | https://github.com/DS4SD/docling | IBM's PDF parsing library |
| Qdrant | https://qdrant.tech | Vector database |
| MinIO | https://min.io | S3-compatible object storage |
| Langfuse | https://langfuse.com | LLM observability |
| Auth.js | https://authjs.dev | Next.js authentication |
| OpenRouter | https://openrouter.ai | Unified LLM API |
| nomic-embed-text-v1.5 | https://huggingface.co/nomic-ai/nomic-embed-text-v1.5 | Local text embedding model |

### Project Structure Summary

```
multimodal-rag-manual/
├── docker-compose.yml
├── .env
├── Caddyfile
├── frontend/          (Next.js 15 + CopilotKit v2 + Auth.js)
└── backend/           (FastAPI + Celery + Docling + Qdrant + MinIO + Langfuse)
```

### Environment Quick Reference

| Variable | Example | Purpose |
|---|---|---|
| `MAX_DOCUMENTS_PER_USER` | `3` | Document quota |
| `MAX_PAGES_PER_DOCUMENT` | `10` | Page limit per PDF |
| `MAX_FILE_SIZE_MB` | `100` | Upload size limit |
| `MAX_UPLOADS_PER_HOUR` | `5` | Rate limit window |
| `OPENROUTER_MODEL_CAPTIONING` | `qwen/qwen2.5-vl-72b-instruct` | Image captioning model |
| `OPENROUTER_MODEL_GENERATION` | `openai/gpt-4o` | Answer generation model |

---

*PRD Version: 1.0*
*Last Updated: 2025-01-15*
*Status: Ready for Implementation*