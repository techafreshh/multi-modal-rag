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

## Deployment

### Services and Ports

| Service | Port | Description |
|---------|------|-------------|
| Caddy (host) | 80/443 | Reverse proxy, automatic HTTPS |
| Frontend (Docker) | 3000 | Next.js app |
| Backend (Docker) | 8000 | FastAPI API |
| Celery Worker | — | Background task processor |

### Resource Limits

| Service | RAM Limit | CPU Limit |
|---------|-----------|-----------|
| Frontend | 1 GB | 1.0 |
| Backend | 2 GB | 2.0 |
| Celery Worker | 5 GB | 2.0 |
| **Total** | **8 GB** | **5.0** |

### Caddy Reverse Proxy

Caddy runs on the **host** (not in Docker) and routes traffic to the containerized services.

1. Install Caddy on your VPS: https://caddyserver.com/docs/install
2. Copy the `Caddyfile` to `/etc/caddy/Caddyfile`
3. For production with a domain, edit the Caddyfile:
   ```
   mydomain.com {
       reverse_proxy /docs localhost:8000
       reverse_proxy /openapi.json localhost:8000
       reverse_proxy /api/* localhost:8000
       reverse_proxy localhost:3000
   }
   ```
4. Reload Caddy: `sudo systemctl reload caddy`

Caddy automatically provisions HTTPS via Let's Encrypt.

### Running

```bash
# Start all services
docker compose up -d

# View logs
docker compose logs -f

# Stop all services
docker compose down
```

## Development

```bash
# Frontend
cd frontend && npm install && npm run dev

# Backend
cd backend && pip install -r requirements.txt && uvicorn app.main:app --reload

# Celery
cd backend && celery -A celery_worker worker --loglevel=info
```
