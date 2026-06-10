import { AbstractAgent } from "@ag-ui/client";
import type { RunAgentInput, BaseEvent } from "@ag-ui/client";
import { Observable } from "rxjs";
import { getSessionToken } from "@/lib/session";
import { ApiError } from "@/lib/api-client";

const FASTAPI_CHAT_URL =
  process.env.COPILOTKIT_BACKEND_URL || "http://backend:8000/chat";

export class FastApiChatAgent extends AbstractAgent {
  run(input: RunAgentInput): Observable<BaseEvent> {
    return new Observable<BaseEvent>((subscriber) => {
      let aborted = false;
      let abortController: AbortController | undefined;

      const run = async () => {
        try {
          const jwt = await getSessionToken();
          if (aborted) return;

          const lastUser = [...input.messages]
            .reverse()
            .find((m) => m.role === "user");
          const message = lastUser?.content ?? "";
          const sessionId = input.threadId ?? "";

          abortController = new AbortController();

          const res = await fetch(FASTAPI_CHAT_URL, {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              ...(jwt ? { Authorization: `Bearer ${jwt}` } : {}),
            },
            body: JSON.stringify({ message, session_id: sessionId }),
            signal: abortController.signal,
          });

          if (!res.ok) {
            subscriber.error(
              new ApiError(res.status, `FastAPI returned ${res.status}: ${res.statusText}`, "UPSTREAM_FAILED", null)
            );
            return;
          }

          const reader = res.body?.getReader();
          if (!reader) {
            subscriber.error(new ApiError(0, "No response body", "NO_RESPONSE", null));
            return;
          }

          const decoder = new TextDecoder();
          let buffer = "";

          while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            if (aborted) break;

            buffer += decoder.decode(value, { stream: true });
            const parts = buffer.split("\n\n");
            buffer = parts.pop() ?? "";

            for (const part of parts) {
              if (aborted) break;
              const lines = part.split("\n");
              for (const line of lines) {
                if (line.startsWith("data: ")) {
                  const json = line.slice(6);
                  try {
                    const event = JSON.parse(json) as BaseEvent;
                    subscriber.next(event);
                  } catch {
                    // skip malformed lines
                  }
                }
              }
            }
          }

          if (!aborted) subscriber.complete();
        } catch (err) {
          if (!aborted) subscriber.error(err);
        }
      };

      run();

      return () => {
        aborted = true;
        abortController?.abort();
      };
    });
  }
}
