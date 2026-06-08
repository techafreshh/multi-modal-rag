# Implementation Report

**Plan**: `.agents/plans/story-19-imagerenderer-userendertoolcall.plan.md`
**Branch**: `feature/story-19-imagerenderer`
**Status**: COMPLETE

## Summary

Created `frontend/components/ImageRenderer.tsx` that registers a `show_image` tool renderer via `useRenderToolCall` from `@copilotkit/react-core`, and mounted it inside `CopilotSidebar` in `ChatShell.tsx`. The component renders inline `<img>` cards with caption, page number, opacity-60 streaming state, and onError fallback.

## Tasks Completed

| # | Task | File | Status |
|---|------|------|--------|
| 1 | Create ImageRenderer component | `frontend/components/ImageRenderer.tsx` | ✅ |
| 2 | Mount ImageRenderer in ChatShell | `frontend/components/ChatShell.tsx` | ✅ |

## Validation Results

| Check | Result |
|-------|--------|
| TypeScript (`tsc --noEmit`) | ✅ |
| Build (`next build` compilation) | ✅ |
| Lint (part of build) | ✅ |
| Tests | N/A (testing framework deferred from STORY-05) |

## Files Changed

| File | Action | Lines |
|------|--------|-------|
| `frontend/components/ImageRenderer.tsx` | CREATE | +67 |
| `frontend/components/ChatShell.tsx` | UPDATE | +4/-1 |

## Deviations from Plan

1. **CopilotSidebar children pattern**: The plan showed `<ImageRenderer />` as a direct child of `CopilotSidebar`, but CopilotKit v2's `CopilotSidebar` uses a slot-based render function pattern (`children?: (props) => ReactNode`). Changed to `{() => <ImageRenderer />}` to match the v2 API.

2. **Render return type**: The `useRenderToolCall` render callback requires `ReactElement` (not `null`). Changed the `!args.url` guard from `return null` to `return <></>` (empty fragment) to satisfy TypeScript.

## Tests Written

No tests written. Testing framework (Vitest + React Testing Library) is deferred per plan's Deliberate Deferrals section (STORY-05).

## E2E Verification

Full end-to-end smoke test (upload PDF → ask for image → verify inline image card) requires Docker infrastructure (PostgreSQL, Qdrant, MinIO, Redis, etc.) not available in this shell. Static validations all pass.
