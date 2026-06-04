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
