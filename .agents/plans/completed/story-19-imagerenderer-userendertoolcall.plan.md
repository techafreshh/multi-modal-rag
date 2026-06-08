# Plan: Build ImageRenderer Component with useRenderToolCall (STORY-19)

## Summary

Create `frontend/components/ImageRenderer.tsx` that registers a `show_image` tool renderer via `useRenderToolCall` (the real export name from `@copilotkit/react-core`; the story title's `useRenderTool` is a spec typo), wired into `ChatShell` so the backend's `TOOL_CALL_START` + `TOOL_CALL_ARGS` SSE events for retrieved manual images render as inline `<img>` cards with caption, page number, and load-error fallback.

## User Story

As a user with processed documents,
I want retrieved images to appear inline in the chat,
So that I can see diagrams from my manual without opening the PDF.

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | MEDIUM |
| Systems Affected | Frontend (Next.js, CopilotKit v2, React) |
| Jira Issue | STORY-19 |

---

## Patterns to Follow

### Client component registration pattern
```tsx
// SOURCE: frontend/components/Header.tsx:1-2
"use client";
import { signOut, useSession } from "next-auth/react";
```

### useRenderToolCall signature (real API)
```ts
// SOURCE: frontend/node_modules/@copilotkit/react-core/dist/hooks/use-render-tool-call.d.ts:10
declare function useRenderToolCall<const T extends Parameter[] | [] = []>(
  tool: UseRenderToolCallArgs<T>,
  dependencies?: any[]
): void;
// UseRenderToolCallArgs<T> = Pick<FrontendAction<T>, "name" | "description" | "parameters"> & {
//   available?: "disabled" | "enabled";
//   render: (props: ActionRenderProps<T>) => ReactElement;
// };
```

### ActionRenderProps state union
```ts
// SOURCE: frontend/node_modules/@copilotkit/react-core/dist/types/frontend-action.d.ts:82
type ActionRenderProps<T> = CompleteState<T> | ExecutingState<T> | InProgressState<T>;
// InProgressState: { status: "inProgress"; args: Partial<MappedParameterTypes<T>>; result: undefined }
// ExecutingState:  { status: "executing";  args: MappedParameterTypes<T>;         result: undefined }
// CompleteState:   { status: "complete";   args: MappedParameterTypes<T>;         result: any }
```

### No-img-element eslint override
```tsx
// SOURCE: frontend/components/Header.tsx:14-15
// eslint-disable-next-line @next/next/no-img-element
<img src={session.user.image} alt={session.user.name ?? "User"} className="h-8 w-8 rounded-full" />
```

### CopilotSidebar children slot (wiring point)
```tsx
// SOURCE: frontend/components/ChatShell.tsx:3-14
<CopilotSidebar labels={{ ... }} defaultOpen>
  {/* children render inside the CopilotKit provider tree — register renderers here */}
</CopilotSidebar>
```

### Backend tool call contract
```python
# SOURCE: backend/app/routers/chat.py:42-69
# Emits TOOL_CALL_START: { type, name: "show_image", id }
# Emits TOOL_CALL_ARGS:  { type, id, args: { url, caption, page } }
# Does NOT emit TOOL_CALL_END (AG-UI is permissive without it)
```

### No comments
```ts
// SOURCE: AGENTS.md — Code style: DO NOT ADD ANY COMMENTS unless asked
```

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `frontend/components/ImageRenderer.tsx` | CREATE | Register `show_image` tool renderer via `useRenderToolCall`; return `null` after registration |
| `frontend/components/ChatShell.tsx` | UPDATE | Mount `<ImageRenderer />` as child of `CopilotSidebar` to put it inside the CopilotKit provider tree |

No changes to: `package.json` (all deps already installed), `app/layout.tsx`, `app/page.tsx`, `backend/`, `lib/`.

---

## Tasks

### Task 1: Create ImageRenderer component

- **File**: `frontend/components/ImageRenderer.tsx`
- **Action**: CREATE
- **Implement**: Create a `"use client"` component that calls `useRenderToolCall` with `name: "show_image"`, declaring `parameters` as `url` (string, required), `caption` (string, optional), `page` (number, optional). The `render` callback receives `({ status, args })`, extracts `args.url/caption/page` (guarded with `Partial` since `status === "inProgress"` yields partial args), and returns an `<ImageCard>` sub-component. `ImageCard` renders a `<figure>` with Tailwind classes (`my-2 max-w-md rounded-lg border`), an `<img>` tag (`eslint-disable-next-line @next/next/no-img-element`), `<figcaption>` with caption and page number in `text-xs text-gray-500`, and `onError` state that swaps to a `[Image unavailable]` placeholder showing caption and page. Apply `opacity-60` to `<figure>` when `status === "inProgress"`. Return `null` from the parent `ImageRenderer` after `useRenderToolCall` call.
- **Mirror**: `frontend/components/Header.tsx:1-2` (client component pattern), `frontend/node_modules/@copilotkit/react-core/dist/hooks/use-render-tool-call.d.ts:10` (hook signature)
- **Validate**: `cd frontend && npx tsc --noEmit`

### Task 2: Mount ImageRenderer in ChatShell

- **File**: `frontend/components/ChatShell.tsx`
- **Action**: UPDATE
- **Implement**: Import `ImageRenderer` from `./ImageRenderer`. Add `<ImageRenderer />` as a child inside `CopilotSidebar`. This registers the tool renderer within the CopilotKit provider tree from `app/layout.tsx:19`.
- **Mirror**: `frontend/components/ChatShell.tsx:3-14` (existing CopilotSidebar children slot)
- **Validate**: `cd frontend && npx tsc --noEmit && npm run build`

---

## Validation

```bash
cd frontend
npx tsc --noEmit
npm run build
```

Manual smoke: upload a PDF, ask "show me the wiring diagram" → image card appears inline with `max-w-md`, caption below, page number; if MinIO URL 404s, placeholder with caption renders.

---

## Acceptance Criteria

- [ ] `useRenderToolCall` is called with `name: "show_image"` and correct `parameters` array
- [ ] `render` callback handles all three `ActionRenderProps` statuses (`inProgress`, `executing`, `complete`)
- [ ] `<img>` tag with `src={url}` renders inline when `show_image` tool call is received
- [ ] Tailwind: `max-w-md`, `rounded-lg`, `border`, `my-2` on the `<figure>` wrapper
- [ ] `<figcaption>` with caption text in `text-sm text-gray-700` and page in `text-xs text-gray-500`
- [ ] `onError` handler swaps to `[Image unavailable]` fallback with caption and page number
- [ ] `opacity-60` applied during `status === "inProgress"` for streaming feel
- [ ] `ImageRenderer` is a child of `CopilotSidebar` in `ChatShell.tsx`
- [ ] `npx tsc --noEmit` passes
- [ ] `npm run build` succeeds
- [ ] No code comments in new/modified files
- [ ] No new dependencies added to `package.json`
- [ ] No backend changes

---

## Risks

| Risk | Mitigation |
|------|-----------|
| Backend doesn't emit `TOOL_CALL_END` | AG-UI is permissive without it; `complete` status arrives when args stream ends, not from an explicit event |
| `args` is `Partial` during `inProgress` (url may be undefined) | Guard with `if (!a.url) return null` before rendering `<img>` |
| `eslint-disable-next-line @next/next/no-img-element` required | Presigned MinIO URLs are not whitelisted in `next/image` domains config; raw `<img>` is the correct choice here |
| Multiple images per response → multiple render calls | `useRenderToolCall` registers one renderer for the `show_image` name; CopilotKit invokes it for each `TOOL_CALL_START`→`TOOL_CALL_ARGS` sequence |
| `ImageRenderer` mounted outside CopilotKit context | It's rendered as a child of `CopilotSidebar`, which is inside `<CopilotKit>` from `app/layout.tsx:19` |

---

## Deliberate Deferrals

- **`ERROR` → `RUN_ERROR` event mapping** → still deferred from STORY-18
- **Vitest + React Testing Library** → still deferred from STORY-05
- **Image lightbox / zoom** → post-MVP
- **Backend `TOOL_CALL_END` event emission** → not required; AG-UI handles incomplete tool call sequences gracefully
