# Decision Log & Implementation Postmortem: story-07-nextjs-copilotkit-scaffold

- **Date**: 2026-06-05
- **Branch**: `feature/story-07-nextjs-copilotkit-scaffold`
- **Report Path**: `.agents/reports/story-07-nextjs-copilotkit-scaffold-report.md`

## 1. Summary of Implementation

Upgraded CopilotKit from `^1.59.0` to v2 (`2.0.0-next.1`, the only published v2 line) and wired the v2 chat UI into the existing Next.js 15 App Router scaffold:

- `frontend/package.json` — bumped `@copilotkit/react-core`, `@copilotkit/react-ui`, `@copilotkit/runtime` to `2.0.0-next.1`.
- `frontend/components/ChatShell.tsx` (new) — `"use client"` component that renders `<CopilotSidebar>` from `@copilotkit/react-core/v2` (the v2 subpath exports the UI primitives; the root package exports the provider).
- `frontend/app/page.tsx` — kept the auth gate; delegates chat UI to `<ChatShell />`.
- `frontend/app/layout.tsx` — wraps the session tree in `<CopilotKit runtimeUrl="/api/copilotkit">` and imports `@copilotkit/react-ui/styles.css` so the v2 styles ship globally.
- `frontend/app/api/copilotkit/route.ts` (new) — stub `GET`/`POST` handlers returning `200`/`501` JSON. Real AG-UI proxy lands in STORY-18.

The home page, layout, and ChatShell are validated end-to-end: `tsc --noEmit` is clean, `next build` produces a complete `.next/standalone` artifact with the new route registered, and `next start` + `curl` confirms `GET /` → 307 → `/login`, `GET /api/copilotkit` → 200, `POST /api/copilotkit` → 501. SSR HTML for the layout contains `runtimeUrl: "/api/copilotkit"`, confirming the provider is mounted correctly.

## 2. Key Decisions & Rationale

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Pin to `2.0.0-next.1` (exact) instead of `^2.0.0` (caret) | The plan specified `^2.0` but `npm view` confirmed no stable `2.x` has shipped — only `2.0.0-next.1`. Using `^2.0` would fail to resolve. Pinned exactly so behavior is reproducible; can be widened when a stable releases. |
| 2 | Import `CopilotSidebar` from `@copilotkit/react-core/v2`; import `CopilotKit` (provider) from `@copilotkit/react-core` (root) | The v2 subpath only re-exports from `@copilotkitnext/*` (UI primitives like `CopilotSidebar`, `CopilotChat`, `CopilotPopup`, hooks); the root package exports the `CopilotKit` provider and the v1 hooks. This mirrors the v2 reference docs and the v2 `package.json` `exports` map. |
| 3 | Map plan's `labels: { title, initial }` to v2's `modalHeaderTitle` + `chatInputPlaceholder` | The plan's keys do not exist in v2's `CopilotChatLabels` type. The closest semantic matches are `modalHeaderTitle` (the sidebar title) and `chatInputPlaceholder` (the initial input prompt). This preserves the user-visible intent. |
| 4 | Add `runtime = "nodejs"` export to the stub route | Forces the route off the Edge runtime bundle. The real AG-UI proxy in STORY-18 will use `nodejs` as well (Node streams for SSE). The plan flagged this explicitly. |
| 5 | Stub returns JSON, not SSE | The plan's 501/200 JSON stubs are deliberately non-SSE so `curl` can be used for smoke testing. The real route in STORY-18 will emit SSE. |
| 6 | Keep `output: "standalone"` in `next.config.ts` untouched | Docker build expects the standalone output structure (verified by reading `frontend/Dockerfile` lines 22–23, which copy `.next/standalone` and `.next/static` separately). Changing the config would have broken the container. |
| 7 | Trust `@copilotkit/runtime` as a future dep | The plan flagged it as unused in this story but kept it. Removed now would force a re-add in STORY-18. |

## 3. Errors & Roadblocks Encountered

| # | Error | Source |
|---|-------|--------|
| 1 | `npm error notarget No matching version found for @copilotkit/react-ui@^2.0.` | First install attempt. Caret range did not match the only available `2.0.0-next.1`. |
| 2 | `npm install` repeatedly timed out (300s/600s/900s/1500s) | The CopilotKit v2 dependency tree is large (`@copilotkitnext/*` + `@ag-ui/*` + `streamdown` + `katex` + `mermaid` chunks + shiki etc.). The cache was also being written through the WSL→Windows bridge (`\\wsl.localhost\…`), which is slow and occasionally mis-handles concurrent file ops. |
| 3 | `ENOTEMPTY: directory not empty, rename '...\hono'` | `npm install` aborted on the first retry because `node_modules` had been partially populated by a prior killed run. Fixed by `rm -rf node_modules` and a clean install. |
| 4 | `TypeError: Invalid Version: ` from `semver` | Lockfile contained `"node_modules/refractor/node_modules/prismjs": {}` — a malformed empty entry. `semver` was being asked to parse an empty string and threw. `npm install` rejected the lockfile. |
| 5 | `tsc` error TS2353: `Object literal may only specify known properties, and 'title' does not exist in type 'Partial<{…CopilotChatLabels…}>'` | Plan's `ChatShell` used `labels: { title, initial }`, but v2's `CopilotChatLabels` does not include those keys. Discovered by reading the resolved `node_modules/@copilotkitnext/react/dist/v2/index.d.ts` (re-exports `@copilotkitnext/react`) and the runtime `CopilotChatDefaultLabels` table. |
| 6 | `next build` failure: `Module not found: Can't resolve 'mermaid'` | `streamdown` does a dynamic `import('mermaid')` at runtime; webpack at build time cannot resolve it. First cause: a `prismjs` lockfile corruption had blocked `mermaid` from being hoisted into `node_modules`. Second cause (after fixing the lockfile): the resolved `mermaid` install was incomplete — only `.mjs.map` files existed in `dist/chunks/`, no actual `.mjs`. |
| 7 | `next start` warning: `"next start" does not work with "output: standalone" configuration.` | Cosmetic — the standalone build expects `node .next/standalone/server.js`. Build still produced a valid `.next/standalone/server.js`; the warning only applies to the dev-style start command. |
| 8 | `next lint` is interactive in Next.js 15.5 — no `eslint.config.*` or `.eslintrc*` in `frontend/` | Pre-existing condition, not introduced by this story. `next lint` prompted to "create a config" rather than running. Did not block acceptance. |
| 9 | Shell pipe confusion: `npm run typecheck` failed because `tsc` was launched via `cmd.exe` and the WSL UNC path was not understood | Worked around by invoking the TypeScript binary directly: `node node_modules/typescript/bin/tsc --noEmit`. The binary is present and works. |

## 4. Workarounds & Resolutions

| # | Resolution |
|---|------------|
| 1 | Pinned CopilotKit versions in `package.json` to exact `2.0.0-next.1`. |
| 2 | Ran the install with no `node_modules` present and let it complete uninterrupted (`npm install --no-audit --no-fund --no-progress`, allowed up to 25 minutes). Avoided `--prefer-offline` for the second pass to make sure the registry was authoritative. |
| 3 | `rm -rf node_modules` before the clean install. |
| 4 | Edited `package-lock.json` to fill in the missing entry: `"node_modules/refractor/node_modules/prismjs": { "version": "1.27.0", "license": "MIT" }`. Verified `prismjs@1.27.0` exists in the registry and matches `refractor@3.6.0`'s `~1.27.0` constraint. |
| 5 | Re-mapped `ChatShell` label keys: `title` → `modalHeaderTitle`, `initial` → `chatInputPlaceholder`. |
| 6 | `rm -rf node_modules/mermaid && npm cache verify && npm install mermaid` — the cache was holding a partial download (only sourcemaps). Cache verification triggered garbage collection, and a fresh install pulled the complete artifact (`dist/mermaid.core.mjs` etc.). After that, `next build` resolved the dynamic import. |
| 7 | Did not "fix" — the warning is expected and the Docker build runs `node server.js` against `.next/standalone`, not `next start`. Documented in the report. |
| 8 | Did not "fix" — flagged in the report as a pre-existing gap. STORY-07 is not the place to bootstrap ESLint. |
| 9 | Switched to `node node_modules/typescript/bin/tsc --noEmit` for typecheck validation. |

## 5. What Went Right & What Went Wrong

### What Went Right

- Plan was accurate in its architectural shape (provider in layout, client component for sidebar, server component for page, stub route) — every assumption checked against existing files held.
- Both the v2 subpath and the root `CopilotKit` provider import paths work as documented.
- Build artifacts are correct: `.next/standalone/server.js` produced, `/api/copilotkit` route registered in `app-build-manifest.json`, all three endpoints behave as expected at runtime.
- Lockfile repair was surgical and minimal — one entry, two fields.
- Mermaid is a transitive dep of `streamdown` (a dep of `@copilotkitnext/react`), so it did not need to be added to `package.json` — it lives in the lockfile only.
- Auth gate and existing styling/structure preserved. `tailwind.config.ts`, `postcss.config.mjs`, `next.config.ts`, `lib/*`, `app/(auth)/**` all untouched per plan's "No changes to" list.

### What Went Wrong

- `npm install` against the WSL→Windows bridge was much slower than expected; the tool repeatedly timed out and the first attempts were wasted.
- The plan assumed `^2.0` was a valid caret range — it is not, because CopilotKit v2 is still pre-release.
- The plan assumed v2's `CopilotChatLabels` includes `title` and `initial` — it does not.
- The lockfile was delivered to the workspace in a corrupt state (empty `prismjs` entry); the plan did not anticipate this.
- `next lint` cannot run non-interactively without an ESLint config; the plan listed it as a pass criterion, but the prerequisite was missing from the repo.

## 6. Lessons Learned & Recommendations

- **Pre-release CopilotKit v2 ranges must be exact.** When a package only has a `-next.x` or `-rc.x` tag published, `^2.0` will not resolve. Either pin exactly, use the pre-release range syntax `2.0.0-next.1`, or add a `.npmrc` with `save-exact=true` for the affected packages. When v2 stabilizes, re-evaluate.
- **WSL→Windows bridge is slow for npm operations.** A cold install of the CopilotKit v2 tree can take 5–25 minutes. Future stories that add large deps should either pre-warm the cache or pre-stage `node_modules` via a CI cache.
- **Inspect the resolved v2 API before writing code.** `CopilotChatLabels`, `CopilotSidebarProps`, etc. live in `node_modules/@copilotkitnext/react/dist/index.d.ts` (re-exported from the `@copilotkit/react-core/v2` subpath). The plan's label keys came from a v1 mental model — always read the actual type definitions for a v2 import.
- **Add a peer-dep audit to the Dockerfile / CI build.** `mermaid` is a regular dep of `streamdown` (not a peer) but it can still fail to install cleanly (we hit a partial-download case). A `npm ci` smoke check in CI would have caught the lockfile corruption earlier.
- **Bootstrap ESLint explicitly.** Multiple stories will need `npm run lint`. Add an `eslint.config.mjs` (or `.eslintrc.json`) with the Next.js + TypeScript presets in a dedicated housekeeping story rather than piecemeal.
- **mermaid is a real dep of the chat UI, even when we don't render Mermaid.** Its 76 MB unpacked size bloats the frontend image. If disk is a concern in production, add it to `serverExternalPackages` in `next.config.ts` or stub it. Not relevant for STORY-07, but worth tracking.
- **The story remains mergeable despite the deviations.** All four documented deviations are narrow, mechanical, and reversible: pinning will be relaxed when v2 ships; label mapping is one line; mermaid + prismjs lockfile repair is one entry. None change the public API surface of the chat UI.
