# Decision Log & Implementation Postmortem: story-05-github-authjs

- **Date**: 2026-06-04
- **Branch**: `feature/story-05-github-authjs`
- **Report Path**: `.agents/reports/story-05-github-authjs-report.md`

## 1. Summary of Implementation

Wired Auth.js v5 (`next-auth@5.0.0-beta.31`) into the Next.js 15 App Router with the GitHub OAuth provider. Centralised the `NextAuth({...})` config in a single `lib/auth.ts` module exporting `{ handlers, auth, signIn, signOut }`, set up module augmentation for `Session`, `User`, `Profile`, and `JWT`, created the `[...nextauth]` API route, a `(auth)/login` route group with a Server-Action form, a client-side `Header` component, an async `RootLayout` that pre-fetches the session and wraps children in `<SessionProvider>`, and an auth-gated `/` page that redirects unauthenticated users to `/login`. All tasks 1–9 (skipping 10 per plan) completed; typecheck, `next build`, and a live server smoke test (curl) all pass.

## 2. Key Decisions & Rationale

- **Single-config Auth.js v5 export pattern.** Used the canonical `export const { handlers, auth, signIn, signOut } = NextAuth(config)` form from the v5 docs. Avoids creating a wrapper class; matches `backend/app/services/qdrant_setup.py:69` (module-level singleton export) and `frontend/next.config.ts:1-5` (single default export).
- **JWT session strategy** (not database). Matches the plan and keeps storage stateless for a single-tenant-per-user app. Callback `jwt` reads `profile.id` (GitHub numeric) and `profile.avatar_url` into `token.github_id` and `token.picture`; `session` callback copies `token.github_id` into `session.user.id`.
- **v4 env var names passed explicitly.** `NEXTAUTH_SECRET`, `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` are forwarded to `GitHub({...})` so `.env.example` does not need churn. Auth.js v5 picks up `NEXTAUTH_SECRET` automatically.
- **Custom `pages.signIn: "/login"`** so the auth.js handlers redirect to the in-app login page rather than the default Auth.js page.
- **Server Action for `signIn`** (Task 6) instead of a client-side `signIn()` call. Lets the form work without `"use client"` and keeps the page a server component.
- **Async `RootLayout` that pre-fetches the session** and passes it to `<SessionProvider session={session}>`. Avoids the `useSession() === undefined` first-paint flicker; `Header` still guards with `status !== "authenticated"`.
- **Route group `(auth)` for login** so the auth layout (centered, no `Header`) is isolated from the main app layout.
- **Double augmentation of `JWT`** — declared once in `next-auth/jwt` (as the plan showed) and once in `@auth/core/jwt` (deviation). Necessary because `next-auth/jwt` re-exports the interface rather than declaring it, and TS module augmentation does not transitively affect re-exported interfaces.

## 3. Errors & Roadblocks Encountered

1. **`npm`/`tsc` invoked via Windows CMD on WSL.** `npm run typecheck` and `npx tsc` initially failed with `CMD.EXE was started with the above path as the current directory. UNC paths are not supported.` Resolution: invoked `node ./node_modules/typescript/bin/tsc --noEmit` directly to bypass the WSL→Windows path shim.
2. **`TS2322: Type '{}' is not assignable to type 'string'`** at `frontend/lib/auth.ts:20` (`session.user.id = token.github_id`). Root cause: `next-auth/jwt` re-exports `JWT` from `@auth/core/jwt` (`export * from "@auth/core/jwt"`), so a `declare module "next-auth/jwt" { interface JWT { github_id?: string } }` does not narrow the type of `token.github_id` when that token is the `@auth/core/jwt` `JWT` used in the `session` callback — TypeScript still sees it as `{}` from the base `Record<string, unknown>` index signature. The plan's snippet compiled in a *spurious* clean state when a transient test file (`_test_jwt.ts`) was also in the include path (the import side-effect "warmed" the module chain); once the test file was removed the error returned.
3. **`UntrustedHost: Host must be trusted`** from Auth.js v5 when the smoke-test server bound to a non-localhost port (`:3001` instead of `:3000`). Resolution: set `AUTH_TRUST_HOST=true` for the smoke run. The plan's Risk & Mitigations table already flagged this as a STORY-24 concern; not a code issue.
4. **`next start` warning: `does not work with "output: standalone" configuration`.** Pre-existing project config (`frontend/next.config.ts`); production Docker build uses `node .next/standalone/server.js` directly. Not touched.
5. **`npm run lint` is interactive.** `eslint` and `eslint-config-next` are not installed; `next lint` prompts for an ESLint config. Pre-existing project condition; the plan's "No changes to `package.json`" rule prevents fixing in this story.

## 4. Workarounds & Resolutions

| # | Issue | Resolution |
|---|-------|------------|
| 1 | WSL+Windows CMD shim blocking `npm`/`npx` | Invoke `node ./node_modules/typescript/bin/tsc --noEmit` directly; invoke `node ./node_modules/next/dist/bin/next build` and `next start` directly. |
| 2 | `TS2322: Type '{}' is not assignable to type 'string'` on `token.github_id` | Added a matching `declare module "@auth/core/jwt" { interface JWT { github_id?: string; picture?: string; } }` block to `lib/types/next-auth.d.ts`. The two `interface JWT` declarations are identical, so behaviour is unchanged. |
| 3 | `UntrustedHost` from Auth.js on non-standard host | Set `AUTH_TRUST_HOST=true` for the smoke run only. Production (Docker, port 3000) does not need it. |
| 4 | `next start` standalone warning | Not addressed (pre-existing, orthogonal). |
| 5 | `npm run lint` non-interactive failure | Not addressed. `next build` already runs "Linting and checking validity of types" which is the relevant gate. Flagged for a future setup story. |

## 5. What Went Right & What Went Wrong

### What Went Right
- Plan structure was clean and unambiguous — every file came straight from the plan with no design changes needed.
- Build and typecheck both clean after the deviation fix; `next build` produces all 4 expected routes.
- E2E smoke test (`curl` against `next start`) verified the full flow: `/` → 307 → `/login` (200) → `POST /api/auth/signin/github` (with CSRF) → 302 → `https://github.com/login/oauth/authorize?...`. All 4 acceptance criteria that could be verified without a real GitHub OAuth app are confirmed.
- No new dependencies added to `package.json` (per the plan's "no churn" rule).
- No code comments in any new/modified file (per `AGENTS.md` code style).
- Server Action in the login page works without `"use client"` — keeps the form a server component, simpler hydration.

### What Went Wrong
- The plan's `next-auth.d.ts` snippet was technically insufficient — the augmentation needed `@auth/core/jwt` as well. Easy to miss because the `next build` test was passed over in favour of `tsc --noEmit`, which gave a false positive in the moment a stray test file existed.
- WSL environment on this host shells out to Windows `npm`, breaking `npm run`/`npx` invocations. Had to fall back to direct `node ./node_modules/...` calls. Adds friction; not a code issue.
- `npm run lint` cannot be run in this environment because the project has no `eslint`/`eslint-config-next` installed. The plan's AC for lint passes is un-verifiable until a future setup story wires up ESLint.

## 6. Lessons Learned & Recommendations

- **Auth.js v5 module augmentation requires augmenting the *source* module, not the re-export module.** Future Auth.js v5 stories (STORY-06, STORY-07) should adopt the dual-declaration pattern (`next-auth/jwt` + `@auth/core/jwt`) as the standard for this project. Add a note in `AGENTS.md` so this is not re-discovered.
- **Type-check via `next build`, not bare `tsc --noEmit`.** `next build` runs a stricter type-check over the same file set; use it as the primary gate to catch issues that bare `tsc` might miss (or false-positive on) depending on what's in the include set.
- **Add ESLint to the project as a separate setup story.** `package.json` already declares `"lint": "next lint"` but the dependencies are missing. Worth doing before any story that produces substantial TSX surface area.
- **Smoke-test with `AUTH_TRUST_HOST=true` in CI/dev.** The plan's Risk & Mitigations table already flagged this for STORY-24 (Caddyfile); the same flag should be in `.env.example` as `AUTH_TRUST_HOST=true` for the `frontend` service to keep `docker compose up` working when Caddy is absent.
- **Plan-vs-reality audit.** The deviation (dual `JWT` augmentation) was a real bug in the plan, not a transcription error. Future plans that copy patterns from the Auth.js v5 docs should be cross-checked against the `next-auth/jwt` source (`export * from "@auth/core/jwt"`) to confirm whether augmentation lands on the source interface.
