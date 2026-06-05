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
