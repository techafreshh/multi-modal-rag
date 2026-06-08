"use client";

import { CopilotSidebar } from "@copilotkit/react-core/v2";
import { ImageRenderer } from "./ImageRenderer";

export function ChatShell() {
  return (
    <CopilotSidebar
      labels={{
        modalHeaderTitle: "Manual Assistant",
        chatInputPlaceholder: "Upload a PDF manual to start chatting about it.",
      }}
      defaultOpen
    >
      {() => <ImageRenderer />}
    </CopilotSidebar>
  );
}
