# Multi-Modal RAG Manual Assistant

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

Upload PDF instruction manuals and ask questions via a conversational chat interface. Retrieves both text passages and visual diagrams using a multi-modal RAG pipeline with vision-capable LLMs.

## Overview

A web application designed for DIY enthusiasts, IT admins, and technical writers who work with image-rich technical documentation. The system ingests PDFs, extracts both text and images, generates embeddings, and provides a chat interface that returns grounded answers with inline diagrams.

**Key Features:**
- Multi-modal RAG (text + images)
- Inline image rendering in chat responses
- Vision-capable LLM (Qwen 2.5 VL / GPT-4o)
- Real-time streaming responses
- Document management with quotas
- GitHub OAuth authentication

## Quick Start

### Prerequisites
- Docker and Docker Compose
- Caddy (for reverse proxy)
- GitHub OAuth App (for authentication)
- OpenRouter API key (for LLM)

### Steps

1. **Clone the repository**
   ```bash
   git clone https://github.com/your-org/multi-modal-rag.git
   cd multi-modal-rag
   ```

2. **Set up environment variables**
   ```bash
   cp .env.example .env
   # Edit .env with your values (see Environment Variables section)
   ```

3. **Start services**
   ```bash
   docker compose up -d
   ```

4. **Set up Caddy reverse proxy**
   ```bash
   sudo cp Caddyfile /etc/caddy/Caddyfile
   sudo systemctl reload caddy
   ```

5. **Access the application**
   - Frontend: http://localhost:3000
   - Backend API: http://localhost:8000
   - API Docs: http://localhost:8000/docs

6. **Upload a PDF and start chatting!**

## Environment Variables

All environment variables are documented in `.env.example`. Here's a complete reference:

### Authentication
| Variable | Description | Default |
|----------|-------------|---------|
| `NEXTAUTH_URL` | NextAuth.js URL for callbacks | `http://localhost:3000` |
| `NEXTAUTH_SECRET` | Random secret for JWT signing | Required |
| `GITHUB_CLIENT_ID` | GitHub OAuth App client ID | Required |
| `GITHUB_CLIENT_SECRET` | GitHub OAuth App client secret | Required |

### Frontend to Backend
| Variable | Description | Default |
|----------|-------------|---------|
| `COPILOT_RUNTIME_URL` | Backend URL for CopilotKit runtime | `http://backend:8000` |

### Backend Services
| Variable | Description | Default |
|----------|-------------|---------|
| `APP_ENV` | Application environment | `development` |
| `DATABASE_URL` | PostgreSQL connection string | `postgresql+asyncpg://user:pass@host.docker.internal:5432/rag_manuals` |
| `REDIS_URL` | Redis connection string | `redis://host.docker.internal:6379/0` |
| `QDRANT_URL` | Qdrant vector database URL | `http://host.docker.internal:6333` |
| `QDRANT_COLLECTION` | Qdrant collection name | `manual_chunks` |
| `EMBEDDING_MODEL` | Sentence-transformers model | `nomic-ai/nomic-embed-text-v1.5` |
| `QDRANT_VECTOR_SIZE` | Embedding dimensions | `768` |

### MinIO Object Storage
| Variable | Description | Default |
|----------|-------------|---------|
| `MINIO_ENDPOINT` | MinIO server endpoint | `host.docker.internal:9000` |
| `MINIO_ACCESS_KEY` | MinIO access key | `minioadmin` |
| `MINIO_SECRET_KEY` | MinIO secret key | `minioadmin` |
| `MINIO_BUCKET_IMAGES` | Bucket for extracted images | `manual-images` |
| `MINIO_BUCKET_TEMP` | Bucket for temporary uploads | `manual-temp` |

### External APIs
| Variable | Description | Default |
|----------|-------------|---------|
| `OPENROUTER_API_KEY` | OpenRouter API key | Required |
| `OPENROUTER_BASE_URL` | OpenRouter API base URL | `https://openrouter.ai/api/v1` |
| `OPENROUTER_MODEL_CAPTIONING` | Model for image captioning | `qwen/qwen2.5-vl-72b-instruct` |
| `OPENROUTER_MODEL_GENERATION` | Model for chat generation | `openai/gpt-4o` |

### Quotas
| Variable | Description | Default |
|----------|-------------|---------|
| `MAX_DOCUMENTS_PER_USER` | Max documents per user | `3` |
| `MAX_PAGES_PER_DOCUMENT` | Max pages per document | `10` |
| `MAX_FILE_SIZE_MB` | Max file size in MB | `100` |
| `MAX_UPLOADS_PER_HOUR` | Max uploads per hour | `5` |
| `RETRIEVAL_TOP_K` | Top K results for retrieval | `8` |

### Langfuse Observability
| Variable | Description | Default |
|----------|-------------|---------|
| `LANGFUSE_PUBLIC_KEY` | Langfuse public key | Required |
| `LANGFUSE_SECRET_KEY` | Langfuse secret key | Required |
| `LANGFUSE_HOST` | Langfuse server URL | `http://host.docker.internal:3000` |
| `LANGFUSE_TASK_ERROR_ENABLED` | Log task errors to Langfuse | `true` |

### Celery Worker
| Variable | Description | Default |
|----------|-------------|---------|
| `CELERY_RESULT_DB` | Redis DB for Celery results | `1` |

## Architecture

### Three-Tier Decoupled Architecture

```
┌─────────────┐    ┌─────────────┐    ┌─────────────┐
│   Frontend  │───▶│    Backend  │───▶│   Worker    │
│  (Next.js)  │    │  (FastAPI)  │    │  (Celery)   │
└─────────────┘    └─────────────┘    └─────────────┘
       │                   │                   │
       ▼                   ▼                   ▼
   CopilotKit           REST API           Background
   SSE Chat             Endpoints          Tasks
```

### Data Flow

**Ingestion Pipeline:**
1. User uploads PDF via frontend
2. FastAPI validates and stores in MinIO temporary bucket
3. Celery task processes PDF:
   - Docling extracts text and images
   - Images stored in MinIO
   - OpenRouter captions images
   - nomic-embed-text generates embeddings
   - Qdrant stores vectors with metadata
   - PostgreSQL stores document metadata

**Retrieval Pipeline:**
1. User sends chat message
2. FastAPI embeds query using nomic-embed-text
3. Qdrant searches for relevant chunks (filtered by user_id)
4. Context assembled (text + image presigned URLs)
5. OpenRouter streams response via SSE
6. CopilotKit renders response with inline images

### Key Patterns
- **Repository Pattern**: Database interactions through service modules
- **Dependency Injection**: FastAPI `Depends()` for auth, DB sessions
- **Event Streaming**: SSE via CopilotKit's AG-UI protocol
- **Polling**: Frontend polls upload status endpoint
- **Multi-Tenant Isolation**: All data filtered by `user_id`
- **Presigned URLs**: MinIO images served via time-limited URLs

## Project Structure

```
multi-modal-rag/
├── docker-compose.yml          # Service orchestration
├── .env                        # Environment variables (gitignored)
├── .env.example                # Environment template
├── Caddyfile                   # Reverse proxy configuration
├── README.md                   # This file
│
├── frontend/                   # Next.js 15 + CopilotKit v2
│   ├── app/                    # App Router pages and API routes
│   ├── components/             # React components
│   ├── lib/                    # Utilities and API clients
│   └── package.json
│
├── backend/                    # FastAPI + Celery
│   ├── app/                    # Application code
│   │   ├── main.py             # App factory, lifespan events
│   │   ├── config.py           # Pydantic Settings
│   │   ├── dependencies.py     # Auth deps, DB session
│   │   ├── routers/            # API route handlers
│   │   ├── services/           # Business logic modules
│   │   ├── db/                 # SQLAlchemy models and migrations
│   │   └── workers/            # Celery tasks
│   ├── tests/                  # Test suite
│   ├── requirements.txt        # Python dependencies
│   └── Dockerfile
│
└── .agents/                    # Documentation and plans
    ├── PRDs/                   # Product requirements
    ├── stories/                # Implementation stories
    ├── plans/                  # Implementation plans
    └── reports/                # Implementation reports
```

## Deployment

### Services and Ports

| Service | Port | Description |
|---------|------|-------------|
| Caddy (host) | 80/443 | Reverse proxy, automatic HTTPS |
| Frontend (Docker) | 3000 | Next.js application |
| Backend (Docker) | 8000 | FastAPI API server |
| PostgreSQL (Docker) | 5432 | Metadata database |
| Redis (Docker) | 6379 | Cache and message broker |
| Qdrant (Docker) | 6333 | Vector database |
| MinIO (Docker) | 9000/9001 | Object storage |
| Langfuse (Docker) | 3000 | Observability platform |
| Celery Worker | — | Background task processor |

### Resource Limits

| Service | RAM Limit | CPU Limit |
|---------|-----------|-----------|
| Frontend | 1 GB | 1.0 |
| Backend | 2 GB | 2.0 |
| Celery Worker | 5 GB | 2.0 |
| **Total** | **8 GB** | **5.0** |

### Docker Compose Commands

```bash
# Start all services
docker compose up -d

# View logs
docker compose logs -f

# Stop all services
docker compose down

# Rebuild images
docker compose build

# Restart a specific service
docker compose restart backend
```

### Caddy Reverse Proxy

Caddy runs on the **host** (not in Docker) and routes traffic to containerized services.

#### Development Setup
```bash
# Copy Caddyfile
sudo cp Caddyfile /etc/caddy/Caddyfile

# Reload configuration
sudo systemctl reload caddy
```

#### Production Setup with Domain
Edit `/etc/caddy/Caddyfile`:
```
yourdomain.com {
    reverse_proxy /docs localhost:8000
    reverse_proxy /openapi.json localhost:8000
    reverse_proxy /api/* localhost:8000
    reverse_proxy localhost:3000
}
```

Caddy automatically provisions HTTPS via Let's Encrypt.

## Development

### Frontend Development
```bash
cd frontend
npm install
npm run dev      # Start dev server on port 3000
npm run build    # Production build
npm run lint     # Run ESLint
npm run typecheck # TypeScript check
```

### Backend Development
```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload  # Start dev server on port 8000
```

### Celery Worker
```bash
cd backend
celery -A celery_worker worker --loglevel=info --concurrency=1
```

### Database Migrations
```bash
cd backend
alembic upgrade head           # Run migrations
alembic revision --autogenerate -m "description"  # Create migration
```

### Running Tests
```bash
# Backend tests
cd backend
python -m pytest tests/ -v --tb=short

# Frontend tests (if configured)
cd frontend
npm test
```

## API Reference

### Endpoints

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

### Request/Response Examples

**Upload PDF:**
```bash
curl -X POST http://localhost:8000/upload \
  -H "Authorization: Bearer <token>" \
  -F "file=@manual.pdf"
```

**Chat Message:**
```bash
curl -X POST http://localhost:8000/chat \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"message": "How do I replace the filter?"}'
```

## Troubleshooting

### Common Issues

#### Docker Networking
**Problem**: Services can't communicate
**Solution**: Ensure all services are on the same Docker network. Use `host.docker.internal` for host machine access.

#### OAuth Callback URLs
**Problem**: GitHub login fails
**Solution**: Verify OAuth App callback URL matches `http://localhost:3000/api/auth/callback/github`

#### MinIO Connection
**Problem**: File uploads fail
**Solution**: Check MinIO endpoint and credentials. Ensure MinIO is running: `docker compose ps minio`

#### Qdrant Collection Not Found
**Problem**: Chat returns no results
**Solution**: Ensure Qdrant is running and collection exists. Check `QDRANT_URL` and `QDRANT_COLLECTION` in `.env`.

#### Celery Worker OOM
**Problem**: Worker crashes during processing
**Solution**: Increase memory limit in `docker-compose.yml` or reduce `MAX_PAGES_PER_DOCUMENT`.

#### Rate Limiting
**Problem**: Uploads rejected
**Solution**: Check `MAX_UPLOADS_PER_HOUR` quota. Wait or adjust limit.

### Logs
```bash
# View all logs
docker compose logs -f

# View specific service
docker compose logs -f backend
docker compose logs -f celery-worker
```

### Health Checks
```bash
# Backend health
curl http://localhost:8000/health

# Database connection
docker compose exec postgres psql -U user -d rag_manuals -c "SELECT 1"
```

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.