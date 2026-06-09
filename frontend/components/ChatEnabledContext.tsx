"use client";

import { createContext, useContext, useState, ReactNode } from "react";

interface ChatEnabledContextValue {
  chatEnabled: boolean;
  setChatEnabled: (enabled: boolean) => void;
}

const ChatEnabledContext = createContext<ChatEnabledContextValue | null>(null);

export function ChatEnabledProvider({
  initial,
  children,
}: {
  initial: boolean;
  children: ReactNode;
}) {
  const [chatEnabled, setChatEnabled] = useState(initial);
  return (
    <ChatEnabledContext.Provider value={{ chatEnabled, setChatEnabled }}>
      {children}
    </ChatEnabledContext.Provider>
  );
}

export function useChatEnabled() {
  const context = useContext(ChatEnabledContext);
  if (!context) {
    throw new Error("useChatEnabled must be used within a ChatEnabledProvider");
  }
  return context;
}