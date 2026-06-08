# Decision Log & Implementation Postmortem: story-19-imagerenderer-userendertoolcall

- **Date**: 2026-06-08
- **Branch**: `feature/story-19-imagerenderer`
- **Report Path**: `.agents/reports/story-19-imagerenderer-userendertoolcall-report.md`

## 1. Summary of Implementation

Created `ImageRenderer.tsx` component that registers a `show_image` tool renderer via `useRenderToolCall` from `@copilotkit/react-core`, rendering inline `<img>` cards for retrieved manual diagrams in chat. Mounted it inside `CopilotSidebar` in `ChatShell.tsx` using CopilotKit v2's slot-based render function pattern. The component handles streaming (opacity-60 during `inProgress`), error states (onError fallback to `[Image unavailable]`), and displays caption + page number.

## 2. Key Decisions & Rationale

| Decision | Rationale |
|----------|-----------|
| **Imported `useRenderToolCall` from `@copilotkit/react-core` (not `/v2`)** | The plan explicitly referenced the non-v2 hook signature; verified via `.d.ts` that the correct signature (`name`, `parameters`, `render` callback) exists in `@copilotkit/react-core`. The `/v2` re-export has a different `useRenderToolCall` signature (no-arg, returns a renderer function). |
| **Used render function `{() => <ImageRenderer />}` as CopilotSidebar child** | CopilotKit v2's `CopilotSidebar` uses `WithSlots` types where `children` is `(props: SlotElements) => ReactNode` — a render function, not direct JSX nodes. The plan's direct-child approach failed TypeScript validation. |
| **Used `return <></>` instead of `return null` in render callback** | The `useRenderToolCall` hook's `render` prop is typed to return `ReactElement`, not `ReactNode` or `null`. TypeScript rejected `return null` with a type mismatch error. |
| **Used `<img>` with `eslint-disable-next-line` instead of `next/image`** | MinIO presigned URLs aren't whitelistable in `next/image` domains config; raw `<img>` is required for dynamic presigned URLs. |
| **Inner `ImageCard` sub-component pattern** | Kept stateful image error handling (`useState` for `hasError`) isolated in a child component so the parent `ImageRenderer` hook registration stays clean and the error state doesn't cause re-renders of the hook registration. |

## 3. Errors & Roadblocks Encountered

1. **TypeScript error TS2322 — `null` not assignable to `ReactElement`** in `ImageRenderer.tsx:54`:
   ```
   Type 'Element | null' is not assignable to type 'ReactElement<...>'.
   Type 'null' is not assignable to type 'ReactElement<unknown, string | JSXElementConstructor<any>>'.
   ```
   The `useRenderToolCall` `render` callback expects `ReactElement`, but the `if (!args.url) return null` guard returned `null`.

2. **TypeScript error TS2322 — `Element` not assignable to render function** in `ChatShell.tsx:15`:
   ```
   Type 'Element' is not assignable to type '(props: SlotElements<{ messageView: ... }> & { ... }) => ReactNode'.
   ```
   Passing `<ImageRenderer />` directly as a child of `CopilotSidebar` didn't match the slot-based children type.

3. **Node.js/npm execution environment issues**: `pnpm exec` failed with EACCES, `node ./node_modules/.bin/tsc` attempted to run shell scripts as JS. Required using `node node_modules/typescript/lib/tsc.js` directly.

4. **WSL/Windows path interference**: Some commands resolved through WSL's UNC path (`\\wsl.localhost\...`) triggering `CMD.EXE` failures. Required staying within Linux-native paths.

## 4. Workarounds & Resolutions

| Error | Resolution |
|-------|------------|
| `null` not assignable to `ReactElement` | Changed `return null` to `return <></>` (empty Fragment) to satisfy the `ReactElement` return type. |
| `Element` not assignable to slot render function | Wrapped `<ImageRenderer />` in a render function: `{() => <ImageRenderer />}`. This satisfies the `(props) => ReactNode` signature since the arrow function ignores props and returns a valid React element. |
| `pnpm exec` / `node ./node_modules/.bin/tsc` failures | Used `node node_modules/typescript/lib/tsc.js` directly for type checking, and `bash node_modules/.bin/next build` for building. |
| WSL path interference | Ensured all commands ran within the native Linux filesystem; used explicit paths and `workdir` parameter. |

## 5. What Went Right & What Went Wrong

- **What Went Right**:
  - The plan was detailed and structurally accurate — the parameters, hook name, render pattern, Tailwind classes, and error handling were all well-specified.
  - The `useRenderToolCall` type definition matched the plan's documentation exactly, making the API integration straightforward.
  - TypeScript strict mode caught both type mismatches (null vs ReactElement, direct JSX vs render function) before runtime.
  - Branch workflow was clean: `main` was clean, branch creation was trivial.

- **What Went Wrong**:
  - The plan assumed `CopilotSidebar` accepted direct JSX children, but CopilotKit v2 uses a slot-based render function pattern. This required deviation from the plan's exact code example.
  - The plan's type reference path (`node_modules/@copilotkit/react-core/dist/hooks/use-render-tool-call.d.ts`) was correct, but the plan didn't account for the `/v2` entry point's different `CopilotSidebar` children types.
  - The `useRenderToolCall` render callback's strict `ReactElement` return type required a workaround (Fragment instead of null) not mentioned in the plan.
  - Docker services unavailable for E2E smoke test (infrastructure limitation, not a code issue).

## 6. Lessons Learned & Recommendations

1. **Always verify CopilotKit v2 slot patterns**: The `/v2` entry point uses `WithSlots` types where `children` is a render function `(props: SlotElements) => ReactNode`. Any future child components inside `CopilotSidebar` or `CopilotChat` must follow this pattern.

2. **`useRenderToolCall` from `@copilotkit/react-core` (non-v2) still works** inside the v2 provider tree. The provider is shared — only the UI components differ between v1 and v2 APIs.

3. **TypeScript strictness is a safety net**: Both deviations from the plan were caught by TypeScript at compile time. Always run `tsc --noEmit` before `next build`.

4. **For future E2E testing**: Set up a test script that starts the minimal required Docker services (or mocks them) so static validation doesn't need to be supplemented by a full infrastructure stack.
