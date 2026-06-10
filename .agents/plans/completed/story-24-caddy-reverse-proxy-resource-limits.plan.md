# Plan: Configure Caddy Reverse Proxy and Resource Limits

## Summary

Upgrade the existing bare-bones Caddyfile from HTTP-only `:80` to a production-ready reverse proxy with optional domain/HTTPS support. Add Docker Compose resource limits (`mem_limit`, `cpus`) to the `frontend` and `backend` services, which currently have none — only `celery-worker` has limits. Update README with Caddy setup documentation and port mapping reference.

## User Story

As an operator
I want Caddy configured as a reverse proxy with proper resource limits
So that the app is accessible via HTTPS with correct routing and the VPS stays within its 12GB RAM budget

## Metadata

| Field | Value |
|-------|-------|
| Type | ENHANCEMENT |
| Complexity | LOW |
| Systems Affected | Infrastructure (Caddy, Docker Compose), Documentation |
| Jira Issue | STORY-24 |

---

## Patterns to Follow

### Docker Compose Resource Limits (existing pattern)
```yaml
# SOURCE: docker-compose.yml:76-80 (celery-worker)
deploy:
  resources:
    limits:
      memory: 5g
      cpus: '2.0'
```

### Caddyfile Reverse Proxy (existing pattern)
```
# SOURCE: Caddyfile:1-6
:80 {
    reverse_proxy /api/* localhost:8000
    reverse_proxy /docs localhost:8000
    reverse_proxy /openapi.json localhost:8000
    reverse_proxy localhost:3000
}
```

### Story Plan Format
```markdown
# SOURCE: .agents/plans/completed/story-01-docker-scaffold.plan.md
# Plan: {Feature Name}
## Summary, User Story, Metadata, Patterns, Files, Tasks, Validation, Acceptance Criteria
```

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `Caddyfile` | UPDATE | Add domain placeholder, HTTPS comment, and production routing |
| `docker-compose.yml` | UPDATE | Add `mem_limit` and `cpus` to `frontend` and `backend` services |
| `README.md` | UPDATE | Add Caddy/Deployment section with setup instructions and port mapping |

---

## Tasks

Execute in order. Each task is atomic and verifiable.

### Task 1: Update Caddyfile with Production Configuration

- **File**: `Caddyfile`
- **Action**: UPDATE
- **Implement**:
  - Keep the existing `:80` block as the development fallback (no domain configured)
  - Add a commented-out production block showing how to use a real domain with automatic HTTPS
  - Add `/api/copilotkit` to the backend proxy routes (CopilotKit runtime proxy is served by Next.js but forwards to backend — this route is handled by Next.js, so it stays on frontend. Only `/api/auth/*` needs consideration, but Auth.js is handled by Next.js too)
  - Ensure `/docs`, `/openapi.json`, and `/api/*` all route to backend on port 8000
  - All other traffic routes to frontend on port 3000

  **Updated `Caddyfile`:**
  ```
  # Development: no domain, HTTP only
  :80 {
      reverse_proxy /api/auth/* localhost:3000
      reverse_proxy /api/copilotkit/* localhost:3000
      reverse_proxy /docs localhost:8000
      reverse_proxy /openapi.json localhost:8000
      reverse_proxy /api/* localhost:8000
      reverse_proxy localhost:3000
  }

  # Production: uncomment and set your domain
  # mydomain.com {
  #     reverse_proxy /docs localhost:8000
  #     reverse_proxy /openapi.json localhost:8000
  #     reverse_proxy /api/* localhost:8000
  #     reverse_proxy localhost:3000
  # }
  ```

  **Note:** `/api/auth/*` and `/api/copilotkit/*` are Next.js API routes (Auth.js and CopilotKit runtime). They must be proxied to port 3000 (Next.js), not port 8000 (FastAPI). The existing Caddyfile incorrectly proxies ALL `/api/*` to port 8000, which would break Auth.js login and CopilotKit. This is a **bug fix** as part of this story.

- **Mirror**: `Caddyfile:1-6` — follow existing reverse_proxy syntax
- **Validate**: `caddy validate --config Caddyfile` (if caddy is installed), or manual review

---

### Task 2: Add Resource Limits to Frontend and Backend Services

- **File**: `docker-compose.yml`
- **Action**: UPDATE
- **Implement**:
  - Add `mem_limit` and `cpus` to `frontend` service (Node.js is lightweight: 1GB RAM, 1 CPU)
  - Add `mem_limit` and `cpus` to `backend` service (FastAPI + Uvicorn: 2GB RAM, 2 CPUs)
  - Keep existing `celery-worker` limits unchanged (5GB RAM, 2 CPUs)
  - Use the top-level `mem_limit`/`cpus` keys (simpler, equivalent to `deploy.resources.limits` for non-swarm)

  **Updated `docker-compose.yml` (relevant sections):**

  ```yaml
  services:
    frontend:
      # ... existing config ...
      mem_limit: 1g
      cpus: '1.0'
      restart: unless-stopped

    backend:
      # ... existing config ...
      mem_limit: 2g
      cpus: '2.0'
      restart: unless-stopped

    celery-worker:
      # ... existing config unchanged ...
      deploy:
        resources:
          limits:
            memory: 5g
            cpus: '2.0'
      restart: unless-stopped
  ```

  **Rationale for limits:**
  - Total VPS: 12GB RAM, 6 vCPU
  - Frontend (Next.js standalone): ~512MB typical, cap at 1GB
  - Backend (FastAPI + Uvicorn): ~1GB typical, cap at 2GB
  - Celery worker (Docling + embeddings): already capped at 5GB
  - Total container cap: 1 + 2 + 5 = 8GB (leaves 4GB for OS + existing VPS services)

- **Mirror**: `docker-compose.yml:76-80` — follow existing deploy.resources.limits pattern for celery-worker; use simpler `mem_limit`/`cpus` for frontend/backend (non-swarm Docker Compose)
- **Validate**: `docker compose config` — validates YAML and shows resolved config

---

### Task 3: Update README with Caddy and Deployment Documentation

- **File**: `README.md`
- **Action**: UPDATE
- **Implement**:
  - Add a `## Deployment` section after `## Architecture`
  - Document Caddy reverse proxy setup (host-level, not in Docker)
  - Add port mapping table (Frontend: 3000, Backend: 8000, Caddy: 80/443)
  - Document resource limits per service
  - Add Caddy production configuration instructions
  - Mention that Caddy runs on the host, not in Docker Compose

  **Added content:**
  ```markdown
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
  ```

- **Mirror**: `README.md:1-49` — follow existing markdown structure and heading style
- **Validate**: Manual review — README is documentation, no build step

---

## Validation

```bash
# Validate Docker Compose YAML
docker compose config

# Validate Caddyfile syntax (if caddy installed)
caddy validate --config Caddyfile

# Verify resource limits appear in resolved config
docker compose config | grep -A2 "mem_limit"

# Build images (ensures Dockerfile + compose are consistent)
docker compose build

# Start services and verify
docker compose up -d
curl http://localhost:8000/health
curl http://localhost:3000

# Verify Caddy routing (if caddy running on host)
curl http://localhost/health
curl http://localhost/api/health
```

---

## Acceptance Criteria

- [ ] Caddyfile routes `/api/*` to backend (port 8000) and all other traffic to frontend (port 3000)
- [ ] Caddyfile preserves `/api/auth/*` and `/api/copilotkit/*` routing to frontend (port 3000) — fixes existing bug
- [ ] `frontend` service has `mem_limit: 1g` and `cpus: '1.0'`
- [ ] `backend` service has `mem_limit: 2g` and `cpus: '2.0'`
- [ ] `celery-worker` limits remain unchanged (5g RAM, 2.0 CPUs)
- [ ] Total container resource cap is 8GB RAM (under 12GB VPS limit)
- [ ] README includes deployment section with port mapping, resource limits, and Caddy setup instructions
- [ ] `docker compose config` validates without errors
