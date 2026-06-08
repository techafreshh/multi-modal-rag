import { createCopilotEndpointSingleRoute } from "@copilotkitnext/runtime";
import { getCopilotRuntime } from "@/lib/copilotkit/runtime";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const hono = createCopilotEndpointSingleRoute({
  runtime: getCopilotRuntime().instance,
  basePath: "/api/copilotkit",
});

export const GET = hono.fetch.bind(hono);
export const POST = hono.fetch.bind(hono);
