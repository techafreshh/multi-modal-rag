# Plan: Write README and Perform End-to-End Validation (STORY-25)

## Summary

Enhance the existing README.md with comprehensive setup instructions, complete environment variable documentation, architecture diagrams, troubleshooting guidance, and Caddy production configuration. Create an E2E validation script that exercises the full user journey (login → upload → chat → document management → delete) against a running stack, and document the validation results. The README should enable a developer to go from fresh clone to running application with zero undocumented steps.

## User Story

As a developer or operator
I want comprehensive documentation and a verified end-to-end test
So that the app can be deployed and used confidently on a VPS

## Metadata

| Field | Value |
|-------|-------|
| Type | DOCUMENTATION |
| Complexity | LOW |
| Systems Affected | README, .env.example, tests, documentation |
| Jira Issue | STORY-25 |

---

## Patterns to Follow

### README Section Structure
```markdown
# SOURCE: README.md:1-101
# Existing README has: Quick Start, Environment Variables, Architecture, Deployment, Development
# Pattern: H1 title, H2 sections, tables for structured info, code blocks for commands
```

### Plan/Report Documentation Pattern
```markdown
# SOURCE: .agents/plans/completed/story-24-caddy-reverse-proxy-resource-limits.plan.md
# Plans use: # Plan: {Title}, ## Summary, ## User Story, ## Metadata,
#            ## Patterns to Follow, ## Files to Change, ## Tasks, ## Validation, ## Acceptance Criteria
```

### Test Pattern (pytest-asyncio)
```python
# SOURCE: backend/tests/conftest.py:1-50
# Tests use: pytest-asyncio with asyncio_mode=auto, inner Test classes,
#            httpx.AsyncClient + ASGITransport for HTTP, monkeypatch for mocking
```

### Existing README Structure
```markdown
# SOURCE: README.md:1-101
# Has: title, Quick Start (4 steps), env vars table, Architecture list,
#       Deployment (ports, resource limits, Caddy), Development commands
```

### Environment Variables Pattern
```bash
# SOURCE: .env.example:1-39
# Grouped by: Auth, Frontend->Backend, Backend, External APIs, Quotas, Langfuse
# Each variable has a descriptive comment above it
```

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `README.md` | UPDATE | Comprehensive rewrite with full setup, architecture, troubleshooting |
| `.env.example` | UPDATE | Add missing variables, improve comments |
| `backend/tests/test_e2e_validation.py` | CREATE | E2E validation script for the full user journey |
| `.agents/reports/story-25-readme-e2e-validation-report.md` | CREATE | Implementation report with validation results |

---

## Tasks

Execute in order. Each task is atomic and verifiable.

### Task 1: Rewrite README.md with Comprehensive Documentation

- **File**: `README.md`
- **Action**: UPDATE
- **Implement**: Full rewrite expanding from 101 lines to ~250-300 lines. Sections:
  1. **Title & Badges** — Project name, one-line description
  2. **Overview** — What the app does, target users, key features (multi-modal RAG, inline images, vision LLM)
  3. **Quick Start** — Step-by-step from clone to running app (7-8 steps including GitHub OAuth setup)
  4. **Prerequisites** — Docker, Docker Compose, Caddy, GitHub OAuth App, OpenRouter API key
  5. **Environment Variables** — Complete table with every variable from `.env.example`, grouped by category, with descriptions and default values
  6. **Architecture** — Three-tier diagram (text-based), data flow for ingestion and retrieval, key patterns (repository, DI, SSE, polling, multi-tenant)
  7. **Project Structure** — Directory tree with descriptions of each major directory/file
  8. **Deployment** — Services & ports table, resource limits table, Docker Compose commands, Caddy reverse proxy setup (dev + production with domain), HTTPS configuration
  9. **Development** — Frontend dev, backend dev, Celery worker, running tests, linting
  10. **API Reference** — Endpoint table with method, path, auth, description; upload status states
  11. **Troubleshooting** — Common issues: Docker networking, OAuth callback URLs, MinIO connection, Qdrant collection not found, Celery worker OOM
  12. **License** — MIT or similar
- **Mirror**: `README.md:1-101` — preserve existing structure, expand each section
- **Validate**: Visual review of rendered markdown

### Task 2: Update .env.example with Complete Variables

- **File**: `.env.example`
- **Action**: UPDATE
- **Implement**: Add any missing variables and improve comments:
  - Add `OPENROUTER_MODEL_CAPTIONING` and `OPENROUTER_MODEL_GENERATION` (already present, verify)
  - Add `RETRIEVAL_TOP_K=8` if missing
  - Add `LANGFUSE_TASK_ERROR_ENABLED=true` if missing
  - Add `CELERY_RESULT_DB=1` if missing
  - Ensure all variables from `backend/app/config.py:Settings` are represented
  - Improve comments with descriptions and example values
- **Mirror**: `.env.example:1-39` — maintain grouped comment style
- **Validate**: `diff` against `backend/app/config.py` Settings fields to ensure completeness

### Task 3: Create E2E Validation Test Script

- **File**: `backend/tests/test_e2e_validation.py`
- **Action**: CREATE
- **Implement**: A pytest-based E2E validation script that documents the full user journey. Since the project has no real infrastructure in tests (all mocked), this script serves as:
  1. A **documented checklist** of the E2E flow with assertions that validate each step's logic
  2. A **smoke test** that can be run against a live stack (with a `@pytest.mark.live` marker)
  
  Structure:
  ```python
  """E2E Validation: STORY-25
  
  Documents and validates the full user journey:
  1. Authentication (GitHub OAuth → JWT)
  2. Upload (PDF validation → MinIO → Celery enqueue)
  3. Processing (Docling → captioning → embedding → Qdrant)
  4. Chat (query → retrieval → LLM streaming → response)
  5. Document Management (list → delete → cleanup)
  """
  ```
  
  Test classes:
  - `TestE2EAuthentication` — JWT creation, validation, user sync
  - `TestE2EUploadFlow` — PDF validation, quota check, rate limit, MinIO save, task enqueue
  - `TestE2EProcessingPipeline` — Docling parse, image extraction, captioning, embedding, Qdrant upsert
  - `TestE2EChatRetrieval` — Query embedding, Qdrant search, context assembly, LLM streaming
  - `TestE2EDocumentManagement` — List documents, delete document, cleanup all
  - `TestE2EErrorScenarios` — Rate limit, quota exceeded, invalid PDF, chat not enabled
  
  Each test class uses existing fixtures from `conftest.py` (mocked infrastructure) to validate the integration points between services.
- **Mirror**: `backend/tests/test_upload_router.py` — same fixture injection, httpx.AsyncClient, assertion patterns
- **Validate**: `cd backend && python -m pytest tests/test_e2e_validation.py -v`

### Task 4: Run Full Test Suite and Validate

- **File**: N/A (validation only)
- **Action**: RUN
- **Implement**: Execute the complete test suite to ensure nothing is broken:
  ```bash
  cd backend && python -m pytest tests/ -v --tb=short
  cd frontend && npm run typecheck
  cd frontend && npm run lint
  ```
- **Validate**: All tests pass, no type errors, no lint errors

### Task 5: Create Implementation Report

- **File**: `.agents/reports/story-25-readme-e2e-validation-report.md`
- **Action**: CREATE
- **Implement**: Document what was done following the report template:
  - Plan reference, branch, status
  - Summary of changes
  - Tasks completed table
  - Validation results table
  - Files changed table with line counts
  - Any deviations from plan
  - Tests written summary
- **Mirror**: `.agents/reports/story-24-caddy-reverse-proxy-resource-limits-report.md` — same structure
- **Validate**: File exists and follows template

---

## Validation

```bash
# Backend tests
cd backend && python -m pytest tests/ -v --tb=short

# Frontend type check
cd frontend && npm run typecheck

# Frontend lint
cd frontend && npm run lint

# README renders correctly (manual check)
# .env.example covers all Settings fields
grep -c "^#" .env.example  # should match number of env groups
```

---

## Acceptance Criteria

- [ ] README.md is comprehensive with all sections (Quick Start, Prerequisites, Env Vars, Architecture, Deployment, Development, API Reference, Troubleshooting)
- [ ] .env.example covers all variables from `backend/app/config.py` Settings
- [ ] E2E validation test file exists and passes
- [ ] Full backend test suite passes
- [ ] Frontend type check passes
- [ ] Frontend lint passes
- [ ] Implementation report created
- [ ] README enables a new developer to set up the project from scratch
