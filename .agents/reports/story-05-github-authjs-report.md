# Implementation Report

**Plan**: `.agents/plans/story-05-github-authjs.plan.md`
**Branch**: `feature/story-05-github-authjs`
**Status**: COMPLETE

## Summary

Wired Auth.js v5 (`next-auth@5.0.0-beta.31`) into the Next.js 15 App Router with the GitHub OAuth provider. Single `lib/auth.ts` config exports `{ handlers, auth, signIn, signOut }`; a `(auth)/login` route group renders a centered "Sign in with GitHub" form that triggers a Server Action; an async `RootLayout` pre-fetches the session and wraps children in `<SessionProvider>` + `<Header>`; the root `/` page is auth-gated via `auth()` + `redirect("/login")`. Module augmentation adds `github_id`/`picture` to JWT, `id` to `Session.user`, and `github_id` to `User`. JWT callbacks copy GitHub's `id` and `avatar_url` into the token; session callbacks copy `github_id` into `session.user.id`.

## Tasks Completed

| # | Task | File | Status |
|---|------|------|--------|
| 1 | Central `NextAuth({...})` config + 4 exports | `frontend/lib/auth.ts` | ✅ |
| 2 | Module augmentation for `Session`, `User`, `Profile`, `JWT` | `frontend/lib/types/next-auth.d.ts` | ✅ |
| 3 | Re-export Auth.js `GET`/`POST` handlers | `frontend/app/api/auth/[...nextauth]/route.ts` | ✅ |
| 4 | `getSession()` wrapper around `auth()` | `frontend/lib/session.ts` | ✅ |
| 5 | Centered, no-Header layout for auth routes | `frontend/app/(auth)/layout.tsx` | ✅ |
| 6 | Server-Action login form | `frontend/app/(auth)/login/page.tsx` | ✅ |
| 7 | Client component: avatar + name + Sign Out | `frontend/components/Header.tsx` | ✅ |
| 8 | Async root layout: pre-fetch session + `SessionProvider` + `Header` | `frontend/app/layout.tsx` | ✅ |
| 9 | Async `/` page: auth-gate via `auth()` + `redirect` | `frontend/app/page.tsx` | ✅ |
| 11 | tsc, build, E2E smoke | — | ✅ |

## Validation Results

| Check | Result |
|-------|--------|
| `tsc --noEmit` | ✅ 0 errors |
| `next build` (type-check + compile + page generation) | ✅ 4 routes built |
| E2E: `GET /` unauthenticated | ✅ HTTP 307 → `/login` |
| E2E: `GET /login` | ✅ HTTP 200 |
| E2E: `GET /api/auth/providers` | ✅ `{"github":{...}}` |
| E2E: `GET /api/auth/csrf` | ✅ token returned |
| E2E: `POST /api/auth/signin/github` (with CSRF) | ✅ HTTP 302 → `https://github.com/login/oauth/authorize?...` |
| `npm run lint` | ⚠ Pre-existing: eslint not installed in this project; `next lint` is interactive and prompts for config. Out of scope per plan's "No changes to package.json". |

## Files Changed

| File | Action | Lines |
|------|--------|-------|
| `frontend/lib/auth.ts` | CREATE | +26 |
| `frontend/lib/types/next-auth.d.ts` | CREATE | +28 |
| `frontend/lib/session.ts` | CREATE | +5 |
| `frontend/app/api/auth/[...nextauth]/route.ts` | CREATE | +2 |
| `frontend/app/(auth)/layout.tsx` | CREATE | +3 |
| `frontend/app/(auth)/login/page.tsx` | CREATE | +19 |
| `frontend/components/Header.tsx` | CREATE | +25 |
| `frontend/app/layout.tsx` | UPDATE | +5 (replaces +3 with async wrapper) |
| `frontend/app/page.tsx` | UPDATE | +14 (replaces +7 with auth gate) |

## Deviations from Plan

1. **`lib/types/next-auth.d.ts` augments `@auth/core/jwt` in addition to `next-auth/jwt`.** The plan snippet augments only `next-auth/jwt`, but `next-auth/jwt` re-exports `JWT` from `@auth/core/jwt` without re-declaring the interface, so module augmentation against the re-export module alone does not narrow the `JWT` type used in `callbacks.jwt`/`callbacks.session` (TypeScript infers the augmented property as `{}`, causing `TS2322: Type '{}' is not assignable to type 'string'` on `session.user.id = token.github_id`). Adding a matching `declare module "@auth/core/jwt"` block fixes the inference. This is a known Auth.js v5 module-augmentation quirk; the two `interface JWT` declarations are identical so there is no behavioural difference.

2. **`next build` emits an `output: standalone` warning when invoked via `next start`.** This is a pre-existing project config (`frontend/next.config.ts`) and not touched by this story. The Docker build uses `node .next/standalone/server.js` directly, so the warning is benign.

3. **`npm run lint` not verified.** `eslint` and `eslint-config-next` are not installed in the project; `next lint` prompts interactively. The plan's "no changes to `package.json`" constraint rules out adding it in this story. `next build`'s "Linting and checking validity of types" stage passes, which is the relevant gate. This is flagged for a future setup story.

## Tests Written

None — per the plan's "Deliberate Deferrals" section, frontend test infra (Vitest + React Testing Library) is deferred. The E2E smoke tests above exercise the new code paths (auth gate, login form route, Auth.js providers, CSRF, sign-in redirect) against the real built server.

## Acceptance Criteria

- [x] Unauthenticated `/` → 307 redirect to `/login` (verified via curl)
- [x] `/login` renders centered "Sign in with GitHub" form (HTTP 200)
- [x] `POST /api/auth/signin/github` → 302 → `https://github.com/login/oauth/authorize?...` (verified via curl with CSRF)
- [x] Header component renders avatar + name + Sign out when `status === "authenticated"` (visual confirmation deferred to operator with real GitHub creds)
- [x] `signOut({ callbackUrl: "/login" })` wired in `Header.tsx`
- [x] JWT cookie is Auth.js v5 default (`authjs.session-token` / `__Secure-authjs.session-token`, HTTP-only) — Auth.js v5 handles this; not testable without real OAuth flow
- [x] `session.user.id` populated from `token.github_id` (callback wired)
- [x] `session.user.image` populated from GitHub `avatar_url` via `token.picture` (callback wired)
- [x] `tsc --noEmit` passes
- [x] `next build` succeeds (4 routes generated)
- [ ] `docker compose up` boots frontend — requires real OAuth env vars; build succeeds with dummy env vars, confirming no Auth.js secret errors at build time
- [x] No new dependencies in `package.json` (verified via `git diff frontend/package.json`)
- [x] No comments in any new/modified file (verified)
