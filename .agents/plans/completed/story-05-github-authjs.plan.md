# Plan: GitHub OAuth with Auth.js v5 (Frontend)

## Summary

Wire Auth.js v5 (`next-auth@5.0.0-beta.31`, already pinned) into the Next.js 15 App Router with the GitHub OAuth provider. Single `lib/auth.ts` config, server-side `auth()` helper, `(auth)/login` route group, server-component `Header`, `SessionProvider` in the root layout, and a JWT carrying `github_id` + `image`. Env vars keep v4 names (`NEXTAUTH_SECRET`, `GITHUB_CLIENT_ID`); v5 reads them via explicit `GitHub({...})` config. No Vitest, no middleware in this story — both deferred.

## User Story

As a new user
I want to log in with my GitHub account
So that I can securely access my uploaded documents across sessions without creating a new password

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | MEDIUM |
| Systems Affected | Frontend (Next.js), Auth.js, GitHub OAuth |
| Jira Issue | STORY-05 |

---

## Patterns to Follow

### Auth.js v5 single-config pattern
```ts
// SOURCE: next-auth v5 docs
import NextAuth, { type NextAuthConfig } from "next-auth";
import GitHub from "next-auth/providers/github";

export const { handlers, auth, signIn, signOut } = NextAuth({
  providers: [GitHub({ clientId: ..., clientSecret: ... })],
  session: { strategy: "jwt" },
});
```

### Module-level singleton export
```ts
// SOURCE: frontend/next.config.ts:1-5
const nextConfig: NextConfig = { output: "standalone" };
export default nextConfig;
```
```python
# SOURCE: backend/app/services/qdrant_setup.py:69
qdrant_client = QdrantClientWrapper()
```
Single export, no wrapper class. Re-export the four primitives Auth.js v5 provides.

### Functional components + hooks
```tsx
// SOURCE: frontend/app/page.tsx:1-7
export default function Home() { ... }
```
Default export server component unless `useSession`/`signOut` is needed → mark `"use client"`.

### Tailwind classes, no CSS modules
```ts
// SOURCE: frontend/tailwind.config.ts:3-8 — content globs already include app/, components/, lib/
```

### `@/*` path alias
```json
// SOURCE: frontend/tsconfig.json:17-19
```
Use `@/lib/auth`, not `../../lib/auth`.

### Strict TypeScript
```json
// SOURCE: frontend/tsconfig.json:7 — "strict": true
```
Module augmentation via `lib/types/next-auth.d.ts` for `Session.user.id`, `User.github_id`, `JWT.github_id`, `JWT.picture`.

### No code comments
```ts
// SOURCE: AGENTS.md:Code style — DO NOT ADD ANY COMMENTS
```

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `frontend/lib/auth.ts` | CREATE | Central `NextAuth({...})` config + 4 exports |
| `frontend/lib/types/next-auth.d.ts` | CREATE | Module augmentation for `Session`, `User`, `JWT` |
| `frontend/lib/session.ts` | CREATE | `getSession()` wrapper around `auth()` |
| `frontend/app/api/auth/[...nextauth]/route.ts` | CREATE | Re-export `handlers.GET`/`POST` |
| `frontend/app/(auth)/layout.tsx` | CREATE | Minimal centered layout, no Header |
| `frontend/app/(auth)/login/page.tsx` | CREATE | Server Action `signIn("github", ...)` form |
| `frontend/components/Header.tsx` | CREATE | Client component: avatar + name + Sign Out |
| `frontend/app/layout.tsx` | UPDATE | Async layout; pre-fetch session; wrap in `<SessionProvider>`; render `<Header/>` |
| `frontend/app/page.tsx` | UPDATE | Async server component; redirect to `/login` if no session |

No changes to: `package.json`, `tsconfig.json`, `tailwind.config.ts`, `next.config.ts`, `docker-compose.yml`, `.env.example`, `Dockerfile`.

---

## Tasks

### Task 1: `frontend/lib/auth.ts` (CREATE)
```ts
import NextAuth, { type NextAuthConfig } from "next-auth";
import GitHub from "next-auth/providers/github";

const config: NextAuthConfig = {
  providers: [
    GitHub({
      clientId: process.env.GITHUB_CLIENT_ID,
      clientSecret: process.env.GITHUB_CLIENT_SECRET,
    }),
  ],
  session: { strategy: "jwt" },
  pages: { signIn: "/login" },
  callbacks: {
    async jwt({ token, profile }) {
      if (profile?.id != null) token.github_id = String(profile.id);
      if (profile?.avatar_url) token.picture = profile.avatar_url;
      return token;
    },
    async session({ session, token }) {
      if (session.user && token.github_id) session.user.id = token.github_id;
      return session;
    },
  },
};

export const { handlers, auth, signIn, signOut } = NextAuth(config);
```
- **Mirror**: Auth.js v5 single-config; v4 env var names passed explicitly.
- **Validate**: `cd frontend && npx tsc --noEmit` (fails until Task 2 lands).

### Task 2: `frontend/lib/types/next-auth.d.ts` (CREATE)
```ts
import type { DefaultSession } from "next-auth";

declare module "next-auth" {
  interface Session {
    user: { id: string } & DefaultSession["user"];
  }
  interface User { github_id: string; }
  interface Profile {
    id: string | number;
    avatar_url?: string;
  }
}

declare module "next-auth/jwt" {
  interface JWT {
    github_id?: string;
    picture?: string;
  }
}
```
- **Validate**: `npx tsc --noEmit` should now pass.

### Task 3: `frontend/app/api/auth/[...nextauth]/route.ts` (CREATE)
```ts
import { handlers } from "@/lib/auth";
export const { GET, POST } = handlers;
```
- **Validate**: `npx tsc --noEmit`.

### Task 4: `frontend/lib/session.ts` (CREATE)
```ts
import { auth } from "@/lib/auth";

export async function getSession() {
  return auth();
}
```
- **Mirror**: `backend/app/services/qdrant_setup.py:27-29` single-delegation helper.

### Task 5: `frontend/app/(auth)/layout.tsx` (CREATE)
```tsx
export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return <div className="flex min-h-screen items-center justify-center bg-gray-50">{children}</div>;
}
```

### Task 6: `frontend/app/(auth)/login/page.tsx` (CREATE)
```tsx
import { signIn } from "@/lib/auth";

export default function LoginPage() {
  async function login() {
    "use server";
    await signIn("github", { redirectTo: "/" });
  }

  return (
    <form action={login} className="flex flex-col items-center gap-4 rounded-lg border bg-white p-8 shadow-sm">
      <h1 className="text-2xl font-semibold">Manual Assistant</h1>
      <p className="text-sm text-gray-600">Sign in to access your uploaded manuals.</p>
      <button type="submit" className="rounded-md bg-gray-900 px-4 py-2 text-sm font-medium text-white hover:bg-gray-800">
        Sign in with GitHub
      </button>
    </form>
  );
}
```

### Task 7: `frontend/components/Header.tsx` (CREATE)
```tsx
"use client";

import { signOut, useSession } from "next-auth/react";

export function Header() {
  const { data: session, status } = useSession();
  if (status !== "authenticated" || !session?.user) return null;

  return (
    <header className="flex items-center justify-between border-b bg-white px-6 py-3">
      <div className="text-sm font-semibold">Manual Assistant</div>
      <div className="flex items-center gap-3">
        {session.user.image ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={session.user.image} alt={session.user.name ?? "User"} className="h-8 w-8 rounded-full" />
        ) : null}
        <span className="text-sm text-gray-700">{session.user.name ?? session.user.email}</span>
        <button onClick={() => signOut({ callbackUrl: "/login" })} className="rounded-md border px-3 py-1 text-sm hover:bg-gray-50">
          Sign out
        </button>
      </div>
    </header>
  );
}
```

### Task 8: `frontend/app/layout.tsx` (UPDATE)
```tsx
import type { Metadata } from "next";
import { SessionProvider } from "next-auth/react";
import { Header } from "@/components/Header";
import { auth } from "@/lib/auth";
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
        <SessionProvider session={session}>
          <Header />
          {children}
        </SessionProvider>
      </body>
    </html>
  );
}
```
- **Mirror**: `backend/app/main.py:21-25` async layout pattern.

### Task 9: `frontend/app/page.tsx` (UPDATE)
```tsx
import { redirect } from "next/navigation";
import { auth } from "@/lib/auth";

export default async function Home() {
  const session = await auth();
  if (!session?.user) redirect("/login");

  return (
    <main className="flex min-h-screen items-center justify-center">
      <div className="text-center">
        <h1 className="text-2xl font-bold">Manual Assistant</h1>
        <p className="mt-2 text-sm text-gray-600">Welcome, {session.user.name ?? session.user.email}.</p>
      </div>
    </main>
  );
}
```

### Task 10: (skipped — frontend test infra + middleware deferred per user decision)

### Task 11: Validation
```bash
cd frontend && npx tsc --noEmit
cd frontend && npm run lint
cd frontend && npm run build
# Manual smoke requires real GitHub OAuth app credentials in .env:
#   GITHUB_CLIENT_ID, GITHUB_CLIENT_SECRET, NEXTAUTH_URL, NEXTAUTH_SECRET
# Expected flow: / -> /login -> GitHub -> / (Header shows avatar+name) -> /login (Sign out)
```

---

## Acceptance Criteria

- [ ] Unauthenticated `/` → 307 redirect to `/login`
- [ ] `/login` renders centered "Sign in with GitHub" form
- [ ] Clicking button → `https://github.com/login/oauth/authorize?...` → back to `/`
- [ ] Header shows avatar + name + Sign out button on `/`
- [ ] Sign out → clears session, redirects to `/login`
- [ ] JWT cookie is `authjs.session-token` (dev) / `__Secure-authjs.session-token` (prod), HTTP-only
- [ ] `session.user.id` populated with stringified GitHub numeric ID
- [ ] `session.user.image` populated with GitHub avatar URL
- [ ] `npx tsc --noEmit` passes
- [ ] `npm run lint` passes
- [ ] `npm run build` succeeds
- [ ] `docker compose up` boots frontend without Auth.js secret errors
- [ ] No new dependencies in `package.json`
- [ ] No comments in any new/modified file

---

## Risk & Mitigations

| Risk | Mitigation |
|------|------------|
| next-auth v5 is beta; API may shift | Pinned to `5.0.0-beta.31`. `tsc` + `next build` gate the build. |
| GitHub OAuth callback URL must match `NEXTAUTH_URL` | Documented callback: `http://localhost:3000/api/auth/callback/github`. Will be added to README in STORY-25. |
| v4 env var names (`NEXTAUTH_SECRET`, `GITHUB_CLIENT_ID`) | Passed explicitly to `GitHub({...})` in Task 1; v5 falls back to `NEXTAUTH_SECRET` automatically. No `.env.example` churn. |
| `AUTH_TRUST_HOST` needed behind Caddy proxy | Not required for `localhost:3000`. Flag for STORY-24 (Caddyfile). |
| `signIn` Server Action requires Next 14+ | Confirmed in `frontend/package.json:16` (`^15.0.0`). |
| No frontend tests / no middleware | Both deferred per user decision. Flagged in Deliberate Deferrals below. |
| `useSession` undefined on first paint | Task 7 guards with `status !== "authenticated" → return null`; Task 8 pre-fetches via `await auth()`. |
| `<img>` tag triggers `next/image` lint warning | Single-line `eslint-disable-next-line @next/next/no-img-element` (a directive, not a comment). |
| CopilotKit version drift (`^1.59.0` vs PRD v2) | Out of scope for STORY-05. Flag for STORY-07. |

---

## Deliberate Deferrals

- **Vitest + React Testing Library** — separate story (likely before Phase 3 chat work)
- **Middleware-based route protection** (`frontend/middleware.ts` with `auth()` matcher) — separate story
- **Backend `Authorization: Bearer <jwt>` forwarding** — STORY-06
- **Real GitHub OAuth app credentials** — operator action; `.env.example` already documents required vars
