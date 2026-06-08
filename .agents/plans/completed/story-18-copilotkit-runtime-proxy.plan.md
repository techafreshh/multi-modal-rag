# Plan: CopilotKit Runtime Proxy to FastAPI (STORY-18)

## Summary

Replace the stub at `frontend/app/api/copilotkit/route.ts` with a real AG-UI proxy. The proxy mounts CopilotKit v2's Hono router (`createCopilotEndpointSingleRoute`) at `/api/copilotkit`, configured with a `CopilotRuntime` that registers a single custom `FastApiChatAgent extends AbstractAgent`. The agent POSTs AG-UI `RunAgentInput` to FastAPI's `/chat` SSE endpoint, forwarding the user's Auth.js JWT cookie as `Authorization: Bearer …`, then parses the backend's SSE stream back into `BaseEvent`s for CopilotKit's chat UI. The backend's existing event shapes (`TEXT_MESSAGE_CHUNK`, `TOOL_CALL_START`, `TOOL_CALL_ARGS`) are already valid AG-UI events, so bytes are forwarded verbatim with no JSON rewriting.

## User Story

As a **user with processed documents**,
I want to **send a chat message from the CopilotKit sidebar and watch the answer stream in real time**,
So that **I can converse with my uploaded manuals without leaving the browser tab**.

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | LARGE |
| Systems Affected | Frontend (Next.js, CopilotKit v2, @ag-ui/client, hono) |
| Jira Issue | STORY-18 |

---

## Patterns to Follow

### Route handler re-export
```ts
// SOURCE: frontend/app/api/auth/[...nextauth]/route.ts:1-2
import { handlers } from "@/lib/auth";
export const { GET, POST } = handlers;
```
The `copilotkit/route.ts` re-exports `GET`/`POST` from Hono's `.fetch.bind(hono)`.

### Node runtime + module-level singleton
```ts
// SOURCE: frontend/app/api/copilotkit/route.ts:3
export const runtime = "nodejs";
```
Required: AG-UI uses `fetch` streams; Edge runtime would break streaming.

```ts
// SOURCE: backend/app/services/chat_service.py:274
chat_service = ChatService()
```
Mirror as a lazy module-level `getCopilotRuntime()` to survive Next.js HMR without leaking agent state.

### AG-UI runtime wiring
```ts
// SOURCE: frontend/node_modules/@copilotkitnext/runtime/dist/index.d.ts:93-104
declare function createCopilotEndpointSingleRoute({
  runtime, basePath,
}: CopilotSingleEndpointParams): HonoBase<...>;
```
```ts
// SOURCE: frontend/node_modules/@copilotkitnext/runtime/dist/runtime-BEcxV64L.d.ts:88-95
declare class CopilotRuntime {
  agents: CopilotRuntimeOptions["agents"];
  runner: AgentRunner;
  constructor({ agents, runner, ... }: CopilotRuntimeOptions);
}
```
```ts
// SOURCE: frontend/node_modules/@ag-ui/client/dist/index.d.ts:237-254
declare abstract class AbstractAgent {
  abstract run(input: RunAgentInput): Observable<BaseEvent>;
  protected connect(input: RunAgentInput): Observable<BaseEvent>;
}
```

### SSE parsing (matches AG-UI `parseSSEStream` semantics)
```ts
// SOURCE: frontend/node_modules/@ag-ui/client/dist/index.d.ts:408-415
/**
 * Parses a stream of HTTP events into a stream of JSON objects using Server-Sent Events (SSE) format.
 * Strictly follows the SSE standard where:
 * - Events are separated by double newlines ('\n\n')
 * - Only 'data:' prefixed lines are processed
 * - Multi-line data events are supported and joined
 * - Non-data fields (event, id, retry) are ignored
 */
declare const parseSSEStream: (source$: Observable<HttpEvent>) => Observable<any>;
```
AG-UI ignores the `event:` line — matches our backend's output exactly.

### Auth.js v5 server-side cookie access
```ts
// SOURCE: frontend/lib/auth.ts:1-2
import NextAuth, { type NextAuthConfig } from "next-auth";
export const { handlers, auth, signIn, signOut } = NextAuth(config);
```
In a route handler: `const session = await auth();` returns the session.

### No comments
```ts
// SOURCE: AGENTS.md — Code style: DO NOT ADD ANY COMMENTS unless asked
```

### Backend SSE format is already AG-UI compatible
```python
# SOURCE: backend/app/routers/chat.py:26-39
def _format_text_chunk(delta: str, message_id: str) -> str:
    return (
        f"event: text_message_chunk\ndata: "
        + json.dumps(
            {
                "type": "TEXT_MESSAGE_CHUNK",
                "role": "assistant",
                "messageId": f"msg-{message_id}",
                "delta": delta,
            },
            ensure_ascii=False,
        )
        + "\n\n"
    )
```
`TEXT_MESSAGE_CHUNK` is a valid `EventType` value at `@ag-ui/core/dist/index.d.ts:1106` — no JSON rewriting needed.

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `frontend/lib/copilotkit/agent.ts` | CREATE | `FastApiChatAgent extends AbstractAgent` — POSTs `RunAgentInput` to FastAPI `/chat`, parses SSE, emits `BaseEvent`s. |
| `frontend/lib/copilotkit/runtime.ts` | CREATE | Lazy module-level `CopilotRuntime` singleton with `FastApiChatAgent` registered as `default`. |
| `frontend/app/api/copilotkit/route.ts` | UPDATE | Replace stub with re-export of `createCopilotEndpointSingleRoute(...).fetch`. |
| `frontend/lib/session.ts` | UPDATE | Add `getSessionToken()` helper that returns the raw JWT cookie value (Auth.js v5 + v4 names). |

No changes to: `package.json` (all required `@ag-ui/*`, `@copilotkitnext/*`, `hono`, `rxjs` are already installed), `tsconfig.json`, `next.config.ts`, `app/layout.tsx`, `app/page.tsx`, `components/ChatShell.tsx`, `lib/auth.ts`.

---

## Tasks

### Task 1: Add `getSessionToken()` helper

- **File**: `frontend/lib/session.ts`
- **Action**: UPDATE
- **Implement**: Add a server-side helper that returns the raw JWT cookie value (Auth.js v5 uses `authjs.session-token` / `__Secure-authjs.session-token`; v4-compat uses `next-auth.session-token` / `__Secure-next-auth.session-token`). Check all four names.
- **Mirror**: `frontend/lib/session.ts:1-5` (existing single-helper file — keep both `getSession()` and `getSessionToken()` together).
- **Validate**: `cd frontend && npx tsc --noEmit` passes.

### Task 2: Create `FastApiChatAgent`

- **File**: `frontend/lib/copilotkit/agent.ts`
- **Action**: CREATE
- **Implement**: Subclass `AbstractAgent`. `run(input)` returns `Observable<BaseEvent>`: (a) read JWT via `getSessionToken()`, (b) extract last `user` message from `input.messages` and `threadId` → build `{message, session_id}` body, (c) `fetch(FASTAPI_CHAT_URL, { method: "POST", headers: { Authorization: Bearer <jwt> } })`, (d) iterate `res.body.getReader()` with a `TextDecoder`, split on `\n\n`, parse each `data: …` line as `JSON.parse(...)` and `subscriber.next()` it, (e) complete on stream end, `subscriber.error()` on non-2xx or thrown errors. Return an abort function from the `Observable` constructor for cleanup.
- **Why not `HttpAgent`**: `HttpAgent` assumes a backend that consumes the full `RunAgentInput` and emits canonical AG-UI events (with `RUN_STARTED`/`RUN_FINISHED` wrappers). Our backend consumes a simpler `{message, session_id}` shape, so we need payload translation + JWT injection — cleanest in ~80 LoC of custom code.
- **Mirror**: `frontend/lib/session.ts` (cookie pattern); `backend/app/routers/chat.py:111-130` (SSE event format).
- **Validate**: `npx tsc --noEmit` passes.

### Task 3: Create the `CopilotRuntime` singleton

- **File**: `frontend/lib/copilotkit/runtime.ts`
- **Action**: CREATE
- **Implement**: Export `getCopilotRuntime(): CopilotRuntime`. Lazy-initialize once: `new CopilotRuntime({ agents: { default: new FastApiChatAgent({ agentId: "default" }) }, runner: new InMemoryAgentRunner() })`. Cache in a module-level `let`.
- **Why lazy-init**: Next.js dev-mode HMR re-evaluates modules; a module-level `const` would leak `InMemoryAgentRunner` state across reloads.
- **Mirror**: `backend/app/services/chat_service.py:274` — `chat_service = ChatService()` singleton.
- **Validate**: `npx tsc --noEmit` passes.

### Task 4: Wire `route.ts` to the Hono endpoint

- **File**: `frontend/app/api/copilotkit/route.ts`
- **Action**: UPDATE
- **Implement**: Replace the entire file with:
  - `import { createCopilotEndpointSingleRoute } from "@copilotkitnext/runtime"`
  - `import { getCopilotRuntime } from "@/lib/copilotkit/runtime"`
  - `export const runtime = "nodejs"`
  - `export const dynamic = "force-dynamic"` (route reads cookies + proxies streaming responses)
  - `const hono = createCopilotEndpointSingleRoute({ runtime: getCopilotRuntime(), basePath: "/api/copilotkit" })`
  - `export const GET = hono.fetch.bind(hono)`
  - `export const POST = hono.fetch.bind(hono)`
- **Why `dynamic = "force-dynamic"`**: cookie reads + streaming responses are intrinsically dynamic.
- **Why `bind(hono)`**: Hono's `.fetch` is a method that needs `this`; binding produces a `(Request) => Promise<Response>` adapter Next.js accepts.
- **Mirror**: `frontend/app/api/auth/[...nextauth]/route.ts:1-2` (re-export pattern).
- **Validate**: `npm run build` succeeds; `curl -sS http://localhost:3000/api/copilotkit/info` returns a JSON info payload (200).

### Task 5: End-to-end smoke test

- **File**: N/A
- **Action**: Validation
- **Implement**:
  1. `cd frontend && npx tsc --noEmit && npm run build`
  2. Start backend + worker (`docker compose up -d backend celery-worker`)
  3. `npm run start &; sleep 3`
  4. `curl -sS http://localhost:3000/api/copilotkit/info | jq` → expect 200 with agent info
  5. `curl -sS -X POST http://localhost:3000/api/copilotkit/agent/default/run -H "Content-Type: application/json" -d '{"threadId":"smoke","runId":"r1","messages":[{"id":"m1","role":"user","content":"Hello"}],"tools":[],"context":[],"forwardedProps":{}}'` → expect 401 (no JWT cookie — confirms proxy correctly forwards the auth check to FastAPI)
  6. Browser flow: log in with GitHub, open sidebar, type a message, confirm `POST /api/copilotkit/agent/default/run` returns 200 with `text/event-stream` and renders `TEXT_MESSAGE_CHUNK` events in the chat bubble.
- **Validate**: All checks pass.

### Task 6: Write the postmortem

- **File**: `.agents/decisions/story-18-copilotkit-runtime-proxy.md`
- **Action**: CREATE (after implementation)
- **Implement**: Follow the template used by `.agents/decisions/story-07-…`, `…-16-…`, `…-17-…`: Summary / Key Decisions / Errors / Workarounds / What Went Right & Wrong / Lessons Learned.
- **Why in `.agents/decisions/`**: project convention for retrospective records.

---

## SSE Event Mapping

| Backend emits | AG-UI sees | Status |
|---|---|---|
| `data: {"type":"TEXT_MESSAGE_CHUNK",…}` | `TEXT_MESSAGE_CHUNK` (valid `EventType` @ `core/index.d.ts:1106`) | ✅ Direct match |
| `data: {"type":"TOOL_CALL_START","name":"show_image",…}` | `TOOL_CALL_START` (valid `EventType` @ `core/index.d.ts:1012`) | ✅ Direct match |
| `data: {"type":"TOOL_CALL_ARGS","id":…,"args":{…}}` | `TOOL_CALL_ARGS` (valid `EventType` @ `core/index.d.ts:1013`) | ✅ Direct match |
| `data: {"type":"ERROR","detail":"…"}` | Non-standard (AG-UI uses `RUN_ERROR`) | ⚠️ Deferred to STORY-19 — 5-line mapper in proxy |
| (no `RUN_STARTED` / `RUN_FINISHED`) | AG-UI is permissive | ⚠️ Chat works without the "thinking" indicator; not blocking |

---

## Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| Auth.js v5 cookie name (`authjs.session-token`) differs from v4 (`next-auth.session-token`) | Check all four cookie-name candidates in `getSessionToken()` |
| FastAPI only reachable inside Docker network as `backend:8000` | Default `COPILOTKIT_BACKEND_URL` to `http://backend:8000/chat`; override via env for local dev |
| Backend `ERROR` event shape doesn't match AG-UI `RUN_ERROR` | Defer to STORY-19 (5-line mapper in proxy) |
| `Hono.fetch.bind(hono)` loses `this` in some bundlers | Fallback: `export const GET = (req: Request) => hono.fetch(req)` |
| No Vitest installed → no automated unit test for the agent | Verify by integration smoke test; SSE parser is ~30 LoC and matches AG-UI spec |
| `dynamic = "force-dynamic"` breaks ISR/SSG | Acceptable — chat endpoint is intrinsically dynamic |
| `mermaid` lockfile corruption / WSL install timeouts (pre-existing) | Reuse existing `node_modules`; defer `npm install` to CI if needed |

---

## Validation

```bash
cd frontend
npx tsc --noEmit
npm run build
docker compose up -d backend celery-worker
npm run start &
sleep 3
curl -sS http://localhost:3000/api/copilotkit/info
curl -sS -X POST http://localhost:3000/api/copilotkit/agent/default/run \
  -H "Content-Type: application/json" \
  -H "Accept: text/event-stream" \
  -d '{"threadId":"smoke","runId":"r1","messages":[{"id":"m1","role":"user","content":"Hello"}],"tools":[],"context":[],"forwardedProps":{}}'
```

---

## Acceptance Criteria

- [ ] `frontend/app/api/copilotkit/route.ts` no longer returns the 501 JSON stub
- [ ] `GET /api/copilotkit/info` returns 200 with JSON info payload listing the `default` agent
- [ ] `POST /api/copilotkit/agent/default/run` (no auth cookie) returns 401 (proxied from FastAPI)
- [ ] `POST /api/copilotkit/agent/default/run` (with valid session cookie) returns 200 with `text/event-stream`
- [ ] SSE stream contains valid `TEXT_MESSAGE_CHUNK` and (when images referenced) `TOOL_CALL_START` / `TOOL_CALL_ARGS` events
- [ ] Sending a message from the sidebar streams the answer into the chat bubble
- [ ] Backend is not modified
- [ ] No new top-level dependencies added to `package.json`
- [ ] `npx tsc --noEmit` passes
- [ ] `npm run build` succeeds with the standalone output intact
- [ ] No code comments in any new/modified file
- [ ] `app/layout.tsx`, `app/page.tsx`, `components/ChatShell.tsx`, `lib/auth.ts` unchanged

---

## Deliberate Deferrals

- **`ERROR` → `RUN_ERROR` event mapping** → STORY-19 alongside the `ImageRenderer` work
- **Vitest + React Testing Library** for the frontend → still deferred from STORY-05
- **Cookie refresh / JWT re-minting for long sessions** → not needed (30-day JWT lifetime)
- **Caddy reverse proxy path-prefix behavior** → STORY-24
- **Backend `chat_messages` history hydration into CopilotKit's `initialMessages`** → post-MVP per PRD §13
- **Emitting `RUN_STARTED` / `RUN_FINISHED` / `STEP_STARTED` / `STEP_FINISHED` in the proxy** → optional polish (AG-UI v2 is permissive; chat works without them)
