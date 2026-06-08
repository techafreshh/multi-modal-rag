import { CopilotRuntime } from "@copilotkit/runtime";
import { FastApiChatAgent } from "@/lib/copilotkit/agent";

let runtime: CopilotRuntime | undefined;

export function getCopilotRuntime(): CopilotRuntime {
  if (!runtime) {
    runtime = new CopilotRuntime({
      agents: { default: new FastApiChatAgent({ agentId: "default" }) },
    });
  }
  return runtime;
}
