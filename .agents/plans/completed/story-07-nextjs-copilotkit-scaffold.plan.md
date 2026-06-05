# Plan: Next.js Scaffold with Tailwind and CopilotKit v2 (STORY-07)

## Summary

Upgrade CopilotKit from v1.59.0 to v2 (per PRD) and wire the v2 chat UI into the existing Next.js 15 App Router scaffold. This involves bumping the `@copilotkit/*` packages, wrapping the root layout in `<CopilotKit runtimeUrl="/api/copilotkit">`, rendering a `<CopilotSidebar>` from the v2 subpath on the home page (extracted into a client component so `page.tsx` remains a server component for the auth gate), and creating a stub `/api/copilotkit` route handler that returns a placeholder response. The real backend proxy (FastAPI SSE → AG-UI) lands in STORY-18. Tailwind config and PostCSS wiring are already in place from STORY-01 — no changes needed.

## User Story

As a developer
I want a Next.js 15 scaffold with Tailwind CSS and CopilotKit v2 installed
So that the chat UI can be built on top of a solid foundation

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | MEDIUM |
| Systems Affected | Frontend (Next.js, CopilotKit v2, Tailwind) |
| Jira Issue | STORY-07 |

---

## Patterns to Follow

### Functional component + hooks
```tsx
// SOURCE: frontend/app/page.tsx:1-7
export default async function Home() { ... }
// SOURCE: frontend/components/Header.tsx:1-7
"use client";
import { signOut, useSession } from "next-auth/react";
```
Default export **server component** unless `useSession` / `useState` / CopilotKit hooks are needed → mark `"use client"`. CopilotKit sidebar must live in a client component.

### Tailwind classes, no CSS modules
```ts
// SOURCE: frontend/tailwind.config.ts:3-8
content: ["./app/**/*.{js,ts,jsx,tsx,mdx}", "./components/**/*.{js,ts,jsx,tsx,mdx}", "./lib/**/*.{js,ts,jsx,tsx,mdx}"]
```
Content globs already include `app/`, `components/`, `lib/`. New `ChatShell.tsx` is auto-scanned.

### `@/*` path alias
```json
// SOURCE: frontend/tsconfig.json:17-19
"paths": { "@/*": ["./*"] }
```
Use `@/components/ChatShell`, not `../../components/ChatShell`.

### Strict TypeScript
```json
// SOURCE: frontend/tsconfig.json:7
"strict": true
```

### Server component → client component split
```tsx
// SOURCE: frontend/app/page.tsx:4-15 — async server component, pre-fetches session
// SOURCE: frontend/components/Header.tsx:5-6 — client component for hooks
```
Mirror: `app/page.tsx` (server) calls `auth()` and renders `<ChatShell />`; `components/ChatShell.tsx` (`"use client"`) wraps `<CopilotSidebar>`.

### Async root layout pattern
```tsx
// SOURCE: frontend/app/layout.tsx:12-23
export default async function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  const session = await auth();
  return (
    <html lang="en">
      <body>
        <SessionProvider session={session}>
          <Header />
          {children}
        </SessionProvider>
      </body>
    </html>
  );
}
```
Add `<CopilotKit runtimeUrl="/api/copilotkit">` wrapping `<SessionProvider>`. CopilotKit v2 provider is client-only — but it works inside a server layout because it renders a client subtree.

### No code comments
```ts
// SOURCE: AGENTS.md:Code style — DO NOT ADD ANY COMMENTS
```

### Standalone Next.js build (Docker)
```ts
// SOURCE: frontend/next.config.ts:3-5
const nextConfig: NextConfig = { output: "standalone" };
```
Dockerfile copies `.next/standalone` and `.next/static`. No change needed.

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `frontend/package.json` | UPDATE | Bump `@copilotkit/*` from `^1.59.0` to `^2.0` |
| `frontend/app/layout.tsx` | UPDATE | Wrap children in `<CopilotKit runtimeUrl="/api/copilotkit">`; import CopilotKit styles |
| `frontend/app/page.tsx` | UPDATE | Keep auth gate, delegate chat UI to `<ChatShell />` |
| `frontend/components/ChatShell.tsx` | CREATE | `"use client"` component rendering `<CopilotSidebar>` + welcome content |
| `frontend/app/api/copilotkit/route.ts` | CREATE | Stub POST handler returning placeholder SSE; real AG-UI proxy in STORY-18 |

No changes to: `tsconfig.json`, `tailwind.config.ts`, `postcss.config.mjs`, `next.config.ts`, `Dockerfile`, `docker-compose.yml`, `.env.example`, `frontend/lib/*`, `frontend/app/(auth)/**`, `frontend/app/globals.css`.

---

## Tasks

Execute in order. Each task is atomic and verifiable.

### Task 1: Bump CopilotKit to v2

- **File**: `frontend/package.json`
- **Action**: UPDATE
- **Implement**: Change all three deps from `^1.59.0` to `^2.0`:
  - `"@copilotkit/react-core": "^2.0"`
  - `"@copilotkit/react-ui": "^2.0"`
  - `"@copilotkit/runtime": "^2.0"`
  Keep all other deps untouched. `@copilotkit/runtime` is unused at runtime in this story but is a peer of `@copilotkit/react-core` v2 and listed in the original install.
- **Validate**: `cd frontend && npm install` succeeds; `node -e "console.log(require('@copilotkit/react-core/package.json').version)"` prints `2.x.x`.

### Task 2: Create `ChatShell` client component

- **File**: `frontend/components/ChatShell.tsx`
- **Action**: CREATE
- **Implement**:
  ```tsx
  "use client";

  import { CopilotSidebar } from "@copilotkit/react-core/v2";

  export function ChatShell() {
    return (
      <CopilotSidebar
        labels={{
          title: "Manual Assistant",
          initial: "Upload a PDF manual to start chatting about it.",
        }}
        defaultOpen
      />
    );
  }
  ```
  - **Mirror**: `frontend/components/Header.tsx:1-7` — `"use client"` + named export of a function component.
  - **Validate**: `cd frontend && npx tsc --noEmit` passes (fails until Task 1 install completes).

### Task 3: Update home page to render `ChatShell`

- **File**: `frontend/app/page.tsx`
- **Action**: UPDATE
- **Implement**: Replace the current welcome block (lines 1-16) with:
  ```tsx
  import { redirect } from "next/navigation";
  import { auth } from "@/lib/auth";
  import { ChatShell } from "@/components/ChatShell";

  export default async function Home() {
    const session = await auth();
    if (!session?.user) redirect("/login");

    return (
      <main className="flex min-h-screen items-center justify-center">
        <div className="text-center">
          <h1 className="text-2xl font-bold">Manual Assistant</h1>
          <p className="mt-2 text-sm text-gray-600">Welcome, {session.user.name ?? session.user.email}.</p>
          <ChatShell />
        </div>
      </main>
    );
  }
  ```
  Auth gate stays. Welcome block stays. `<ChatShell />` is the v2 sidebar mount point. Real welcome content (upload zone, doc list) lands in STORY-20/21.
  - **Mirror**: `frontend/app/page.tsx:1-7` existing auth gate pattern.
  - **Validate**: `npx tsc --noEmit` passes.

### Task 4: Wrap root layout in `CopilotKit` provider

- **File**: `frontend/app/layout.tsx`
- **Action**: UPDATE
- **Implement**: Replace contents with:
  ```tsx
  import type { Metadata } from "next";
  import { SessionProvider } from "next-auth/react";
  import { CopilotKit } from "@copilotkit/react-core";
  import { Header } from "@/components/Header";
  import { auth } from "@/lib/auth";
  import "@copilotkit/react-ui/styles.css";
  import "./globals.css";

  export const metadata: Metadata = {
    title: "Manual Assistant",
    description: "Multi-Modal RAG Manual Assistant",
  };

  export default async function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
    const session = await auth();
    return (
      <html lang="en">
        <body>
          <CopilotKit runtimeUrl="/api/copilotkit">
            <SessionProvider session={session}>
              <Header />
              {children}
            </SessionProvider>
          </CopilotKit>
        </body>
      </html>
    );
  }
  ```
  - `CopilotKit` is the v2 main provider (from `@copilotkit/react-core`, **not** `/v2`).
  - `runtimeUrl="/api/copilotkit"` matches the stub route created in Task 5.
  - Styles imported once at the layout level so every page gets them.
  - `<SessionProvider>` still wraps `<Header />` (its client subtree) — unchanged behavior.
  - **Mirror**: `frontend/app/layout.tsx:12-23` — async layout, pre-fetch session, single body wrapper.
  - **Validate**: `npx tsc --noEmit` passes; `npm run build` succeeds (CSS import resolves).

### Task 5: Stub the CopilotKit runtime route

- **File**: `frontend/app/api/copilotkit/route.ts`
- **Action**: CREATE
- **Implement**:
  ```ts
  import { NextRequest } from "next/server";

  export const runtime = "nodejs";

  export async function POST(req: NextRequest) {
    return new Response(
      JSON.stringify({
        status: "stub",
        message: "CopilotKit runtime proxy not yet implemented. Lands in STORY-18.",
      }),
      {
        status: 501,
        headers: { "content-type": "application/json" },
      }
    );
  }

  export async function GET() {
    return new Response(
      JSON.stringify({ status: "ok", endpoint: "copilotkit", version: "stub" }),
      { status: 200, headers: { "content-type": "application/json" } }
    );
  }
  ```
  Why a stub:
  - The v2 runtime requires an AG-UI-compatible agent endpoint to be useful. The real proxy is `CopilotRuntime` with a `BuiltInAgent` factory that `fetch`es FastAPI's `/chat` SSE and yields AG-UI events — that is the entirety of STORY-18.
  - Returning a `501` JSON lets the sidebar mount without crashing; messages sent by the user will surface a generic error in the chat bubble (acceptable for STORY-07).
  - `GET` exists so a manual `curl http://localhost:3000/api/copilotkit` returns a clear "not implemented yet" message rather than a Next.js 404.
  - **Mirror**: `frontend/app/api/auth/[...nextauth]/route.ts:1-2` — minimal re-export route shape; `runtime = "nodejs"` to keep the file out of the Edge bundle.
  - **Validate**: `curl -X POST http://localhost:3000/api/copilotkit` returns `501` with the stub JSON; `curl http://localhost:3000/api/copilotkit` returns `200` with the version JSON.

### Task 6: Validate end-to-end

- **File**: N/A
- **Action**: Validation only
- **Implement**: Run the full frontend gate:
  ```bash
  cd frontend
  npm run typecheck
  npm run lint
  npm run build
  ```
  Then start dev (`npm run dev`) and confirm:
  1. `/` redirects to `/login` when unauthenticated (existing behavior).
  2. After GitHub login, `/` renders the welcome text + the CopilotKit sidebar.
  3. Typing a message in the sidebar and pressing send shows a 501/error in the chat bubble (expected — backend not wired).
  4. Network tab shows `POST /api/copilotkit → 501` with the stub body.
- **Validate**: All four checks pass.

---

## Validation

```bash
cd frontend
npm install
npm run typecheck
npm run lint
npm run build
npm run dev
# Manual smoke:
#   1. http://localhost:3000 → /login (redirect)
#   2. After GitHub login, sidebar mounts
#   3. POST /api/copilotkit returns 501
```

No backend changes; no `pytest` run needed.

---

## Acceptance Criteria

- [ ] `@copilotkit/react-core`, `@copilotkit/react-ui`, `@copilotkit/runtime` all resolve to `^2.x.x`
- [ ] `npx tsc --noEmit` passes
- [ ] `npm run lint` passes
- [ ] `npm run build` succeeds (standalone output unchanged)
- [ ] `npm run dev` boots without runtime errors
- [ ] Unauthenticated `/` → 307 redirect to `/login` (unchanged from STORY-05)
- [ ] Authenticated `/` renders welcome text + `<CopilotSidebar>` from v2 subpath
- [ ] `GET /api/copilotkit` returns `200` with `{ status: "ok", endpoint: "copilotkit", version: "stub" }`
- [ ] `POST /api/copilotkit` returns `501` with stub JSON
- [ ] Sending a chat message surfaces an error in the chat bubble (no crash, no SSR error)
- [ ] No code comments in any new/modified file
- [ ] `frontend/tailwind.config.ts`, `frontend/postcss.config.mjs`, `frontend/next.config.ts`, `frontend/lib/*`, `frontend/app/(auth)/**` unchanged

---

## Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| CopilotKit v2 breaking changes between minor versions | Pin to `^2.0.0`; `tsc` + `next build` gate the build. Run `npm install` to resolve the latest 2.x. |
| v2 default export from `@copilotkit/react-core` vs named from `/v2` | Provider (`CopilotKit`) from root package; UI components (`CopilotSidebar`) from `/v2` subpath. Both documented in v2 reference. |
| Stub `POST` returning 501 crashes sidebar hydration | Tested pattern: v2 sidebar mounts independently of the runtime's health. The error surfaces only when the user sends a message. |
| `CopilotKit` provider is client-only — using it in a server layout | Works because the provider is rendered into a client subtree. The layout itself is `async` (server) but the JSX returned is serializable. The `runtimeUrl` prop is forwarded lazily after mount. |
| Styles not loaded → unstyled chat | Task 4 imports `@copilotkit/react-ui/styles.css` at the layout level, ensuring global availability. |
| `@copilotkit/runtime` not used yet — wasted dep | Keep it pinned; needed for STORY-18's `CopilotRuntime` factory. Removing now would force a re-add later. |
| `docker compose up` rebuilds frontend image with new deps | Dockerfile uses `npm ci`, which will re-resolve. Build time goes up ~30s on first run. Acceptable. |
| `next.config.ts` `output: "standalone"` interaction with CopilotKit SSR | CopilotKit v2 is a client provider; no SSR concerns. Existing `standalone` config unchanged. |

---

## Deliberate Deferrals

- **Real CopilotKit runtime proxy** (`CopilotRuntime` with `BuiltInAgent` factory → FastAPI `/chat` SSE → AG-UI events) → **STORY-18**.
- **`useRenderTool` + `ImageRenderer` component** for `show_image` tool → **STORY-19**.
- **Upload panel, document list, chat lock/unlock UI** → **STORY-20 / STORY-21**.
- **Vitest + React Testing Library** for frontend → separate story (still pending from STORY-05 deferral).
- **Middleware-based route protection** (`frontend/middleware.ts`) → separate story.
- **Caddy `AUTH_TRUST_HOST` flag** for production proxy → **STORY-24**.
