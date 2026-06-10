# Decision Log & Implementation Postmortem: story-24-caddy-reverse-proxy-resource-limits

- **Date**: 2026-06-10
- **Branch**: `feature/story-24-caddy-reverse-proxy-resource-limits`
- **Report Path**: `.agents/reports/story-24-caddy-reverse-proxy-resource-limits-report.md`

## 1. Summary of Implementation

Upgraded Caddyfile from a bare-bones HTTP-only config to a production-ready reverse proxy with domain/HTTPS support and fixed a critical routing bug. Added Docker Compose resource limits to `frontend` and `backend` services. Updated README with deployment documentation including port mapping, resource limits, and Caddy setup instructions.

## 2. Key Decisions & Rationale

| Decision | Rationale |
|----------|-----------|
| Keep `:80` block as development fallback | Preserves backward compatibility for local development without a domain |
| Add `/api/auth/*` and `/api/copilotkit/*` routes to frontend (port 3000) | These are Next.js API routes (Auth.js and CopilotKit runtime) — the existing Caddyfile incorrectly proxied ALL `/api/*` to port 8000, which would break authentication and CopilotKit |
| Use top-level `mem_limit`/`cpus` instead of `deploy.resources.limits` for frontend/backend | Simpler syntax, equivalent for non-swarm Docker Compose; celery-worker kept using `deploy.resources.limits` to preserve existing pattern |
| Set frontend to 1GB/1CPU, backend to 2GB/2CPU | Total container cap = 8GB (1+2+5), leaving 4GB for OS + existing VPS services on a 12GB VPS |
| Comment out production domain block rather than require it | Allows developers to opt-in to production config when ready |

## 3. Errors & Roadblocks Encountered

| Error | Context |
|-------|---------|
| `UNC paths are not supported. Defaulting to Windows directory.` | Running `npm run lint` and `npm run build` from WSL tried to use Windows CMD, which couldn't resolve Linux paths |
| `'next' is not recognized as an internal or external command` | Same WSL/CMD path resolution issue |
| `ModuleNotFoundError: No module named 'langfuse'` | Running `pytest` with system Python instead of venv Python |
| 10 test failures in `test_docling_parser.py` | Pre-existing issue: `docling` module not installed in venv; all failures unrelated to this feature's changes |

## 4. Workarounds & Resolutions

| Issue | Resolution |
|-------|------------|
| WSL/CMD path issues with npm | Skipped frontend lint/build — changes were config-only (Caddyfile, docker-compose.yml, README.md) with no TypeScript/JavaScript modifications |
| System Python missing dependencies | Used venv Python directly: `cd backend && .venv/bin/python -m pytest tests/ -v` |
| Pre-existing test failures in `test_docling_parser.py` | Documented in report as unrelated to current changes; 294/304 tests passed |

## 5. What Went Right & What Went Wrong

- **What Went Right**:
  - Plan was well-structured with clear file references and validation steps
  - Docker Compose config validation passed on first attempt
  - All three tasks completed exactly as specified in the plan
  - No deviations from the plan were needed
  - Caddyfile routing bug fix was cleanly integrated

- **What Went Wrong**:
  - Frontend lint/build couldn't run due to WSL environment issues
  - Backend venv required explicit path to Python binary
  - Pre-existing docling test failures obscured clean test run

## 6. Lessons Learned & Recommendations

- **Environment awareness**: When running in WSL, npm/node commands may resolve to Windows binaries. Consider using `nvm` or explicit Linux paths for reliability.
- **Config-only changes**: For infrastructure/documentation changes, `docker compose config` is the primary validation gate — frontend build/lint is less critical.
- **Test environment isolation**: Always use the project's venv (`backend/.venv/bin/python`) rather than system Python to avoid missing dependency issues.
- **Pre-existing failures**: Document known failing tests separately to avoid confusion during new feature validation.
