"use client";

import { CopilotSidebar } from "@copilotkit/react-core/v2";
import { DocumentList } from "./DocumentList";
import { ErrorBanner } from "./ErrorBanner";
import { ImageRenderer } from "./ImageRenderer";
import { UploadPanel } from "./UploadPanel";
import { useChatEnabled } from "./ChatEnabledContext";

export function ChatShell() {
  const { chatEnabled } = useChatEnabled();
  return (
    <CopilotSidebar
      labels={{
        modalHeaderTitle: "Manual Assistant",
        chatInputPlaceholder: chatEnabled
          ? "Ask a question about your manual..."
          : "Upload a PDF manual to start chatting about it.",
      }}
      defaultOpen
    >
      {() => (
        <>
          <ErrorBanner />
          <DocumentList />
          <UploadPanel />
          <ImageRenderer />
        </>
      )}
    </CopilotSidebar>
  );
}
