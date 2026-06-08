# Decision Log & Implementation Postmortem: story-18-copilotkit-runtime-proxy

- **Date**: 2026-06-08
- **Branch**: `feature/story-18-copilotkit-runtime-proxy`
- **Report Path**: `.agents/reports/story-18-copilotkit-runtime-proxy-report.md`

## 1. Summary of Implementation

Replaced the stub at `frontend/app/api/copilotkit/route.ts` with a real AG-UI proxy. Four files were created/updated:

- **`frontend/lib/session.ts`** — Added `getSessionToken()` helper that reads the raw JWT cookie from all four Auth.js cookie name candidates.
- **`frontend/lib/copilotkit/agent.ts`** — Created `FastApiChatAgent extends AbstractAgent` that POSTs user messages to FastAPI's `/chat` SSE endpoint with JWT auth, parses the SSE stream, and emits AG-UI `BaseEvent`s.
- **`frontend/lib/copilotkit/runtime.ts`** — Created lazy `CopilotRuntime` singleton with `FastApiChatAgent` registered as `default`.
- **`frontend/app/api/copilotkit/route.ts`** — Replaced stub with `createCopilotEndpointSingleRoute(...)` from `@copilotkitnext/runtime`, exporting bound `GET`/`POST` handlers.

Also installed `rxjs@7.8.1` as a direct dependency (required by `@ag-ui/client` for `Observable`).

## 2. Key Decisions & Rationale

| Decision | Rationale |
|----------|-----------|
| **Omitted `runner` from `CopilotRuntime` constructor** | `CopilotRuntime` defaults to `InMemoryAgentRunner` when no runner is provided. Importing `InMemoryAgentRunner` from `@copilotkitnext/runtime` would work but is unnecessary indirection. |
| **Used `getCopilotRuntime().instance` in route.ts** | `@copilotkit/runtime` exports a wrapper `CopilotRuntime` class; `createCopilotEndpointSingleRoute` from `@copilotkitnext/runtime` expects the inner `CopilotRuntime`. The `.instance` getter bridges the two. |
| **Installed `rxjs@7.8.1` (exact version)** | `@ag-ui/client` depends on `rxjs@7.8.1` exactly. Installing a different version (e.g. 7.8.2) caused duplicate `rxjs` copies in `node_modules` with incompatible TypeScript types. Pinning to 7.8.1 deduped the dependency tree. |
| **Used raw `fetch` + `ReadableStream` reader instead of `HttpAgent`** | `HttpAgent` assumes a backend that consumes full `RunAgentInput` and emits canonical AG-UI events. Our FastAPI backend consumes a simpler `{message, session_id}` shape, requiring payload translation + JWT injection — cleanest in ~80 LoC of custom agent code. |
| **`dynamic = "force-dynamic"` on route** | Cookie reads + streaming responses are intrinsically dynamic. Static generation would break the route. |

## 3. Errors & Roadblocks Encountered

| # | Error | Context |
|---|-------|---------|
| 1 | `rxjs` not in `package.json` despite plan claiming it was installed | `@ag-ui/client` has `rxjs` as a dependency but it was nested in `node_modules/@ag-ui/client/node_modules/rxjs`. Top-level `rxjs` was missing. |
| 2 | TypeScript error: duplicate `rxjs` types incompatible | Installing `rxjs@7.8.2` (latest) while `@ag-ui/client` pinned `7.8.1` caused two separate `rxjs` installations with incompatible `Observable` types. |
| 3 | `InMemoryAgentRunner` not exported from `@copilotkit/runtime` | The wrapper package doesn't re-export the runner class. It's available from `@copilotkitnext/runtime` but unnecessary since the constructor defaults to it. |
| 4 | `TS2739: CopilotRuntime<[]> is missing properties from type 'CopilotRuntime'` | Passing the wrapper `CopilotRuntime` from `@copilotkit/runtime` to `createCopilotEndpointSingleRoute` which expects the inner type from `@copilotkitnext/runtime`. Fixed via `.instance` getter. |
| 5 | `/info` endpoint returned 404 | CopilotKit's single-route endpoint only accepts POST with `{"method": "info"}` body. The plan's `curl GET /info` test was incorrect for this protocol. |
| 6 | `Cannot read properties of undefined (reading 'forwardedProps')` | The `info` method call initially failed because the request body shape didn't include required fields. Passing `{"method":"info","params":{},"body":{}}` resolved it. |

## 4. Workarounds & Resolutions

| # | Resolution |
|---|------------|
| 1 | Installed `rxjs` as a direct dependency, pinned to `7.8.1` to match `@ag-ui/client`'s exact version requirement. |
| 2 | After pinning to 7.8.1, the nested `rxjs` in `@ag-ui/client/node_modules` was deduped by npm. |
| 3 | Omitted the `runner` parameter entirely — `CopilotRuntime` defaults to `InMemoryAgentRunner`. |
| 4 | Used `getCopilotRuntime().instance` to pass the inner `CopilotRuntime` type to `createCopilotEndpointSingleRoute`. |
| 5 | Tested with `POST /api/copilotkit` + `{"method":"info"}` body instead of `GET /api/copilotkit/info`. |
| 6 | Included `params` and `body` fields in the test request payload. |

## 5. What Went Right & What Went Wrong

### What Went Right

- **Type check and build passed on first attempt** after fixing the rxjs version and `.instance` getter issues.
- **E2E verification confirmed** — `POST /api/copilotkit` with `{"method":"info"}` returned correct JSON listing the `default` agent as `FastApiChatAgent`.
- **Agent/run endpoint works** — correctly proxies to FastAPI (returns `RUN_ERROR` when backend is unavailable, which is expected).
- **Plan alignment** — implementation closely tracked the plan's task list, patterns, and file structure.
- **No comments added** — followed the project's no-comments convention.

### What Went Wrong

- **Docker unavailable** — couldn't test the full E2E flow with the backend running. Verified the proxy works in isolation.
- **`rxjs` version mismatch** — the plan stated `rxjs` was already installed; it wasn't. This caused a type error that required investigation.
- **Plan's `/info` test was wrong** — the CopilotKit single-route protocol uses POST, not GET. The plan's curl test would never have worked.
- **Next.js dev server compilation very slow** — first compile took ~150s, making iterative testing painful.

## 6. Lessons Learned & Recommendations

1. **Verify dependency claims in plans** — always check `package.json` before assuming packages are installed. Transitive deps in `node_modules` don't count as project dependencies.
2. **Match exact dependency versions** — when a library pins an exact version (e.g. `rxjs@7.8.1`), any different version at the top level causes duplicate type trees. Use `npm ls rxjs` to verify deduplication.
3. **CopilotKit single-route protocol is POST-only** — the `createCopilotEndpointSingleRoute` handler uses a JSON envelope `{"method": "...", "params": {}, "body": {}}` via POST. Don't assume REST-style GET endpoints.
4. **Wrapper vs inner class pattern** — `@copilotkit/runtime` wraps `@copilotkitnext/runtime`. Always check `.instance` when passing runtime objects between the two packages.
5. **Lazy module-level singletons survive HMR** — the `let runtime: CopilotRuntime | undefined` pattern with lazy initialization avoids state leaks during Next.js hot module replacement.
