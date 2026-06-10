"use client";
import { createContext, useCallback, useContext, useState, ReactNode } from "react";

export interface ErrorState {
  message: string;
  code: string | null;
  retryAfter: number | null;
}

interface ErrorContextValue {
  error: ErrorState | null;
  showError: (message: string, code?: string | null, retryAfter?: number | null) => void;
  clearError: () => void;
}

const ErrorContext = createContext<ErrorContextValue | null>(null);

export function ErrorProvider({ children }: { children: ReactNode }) {
  const [error, setError] = useState<ErrorState | null>(null);

  const showError = useCallback(
    (message: string, code: string | null = null, retryAfter: number | null = null) => {
      setError({ message, code, retryAfter });
    },
    []
  );
  const clearError = useCallback(() => setError(null), []);

  return (
    <ErrorContext.Provider value={{ error, showError, clearError }}>
      {children}
    </ErrorContext.Provider>
  );
}

export function useError() {
  const ctx = useContext(ErrorContext);
  if (!ctx) throw new Error("useError must be used within an ErrorProvider");
  return ctx;
}
