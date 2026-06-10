"use client";
import { useError } from "./ErrorContext";

export function ErrorBanner() {
  const { error, clearError } = useError();
  if (!error) return null;
  return (
    <div className="mx-4 mt-2 rounded-lg border border-red-200 bg-red-50 p-3">
      <div className="flex items-start justify-between gap-2">
        <div className="flex-1">
          <p className="text-sm font-semibold text-red-700">Something went wrong</p>
          <p className="mt-1 text-sm text-red-600">{error.message}</p>
          {error.retryAfter !== null && error.retryAfter > 0 && (
            <p className="mt-1 text-xs text-red-500">
              Retry in approximately {Math.ceil(error.retryAfter / 60)} minutes.
            </p>
          )}
        </div>
        <button
          onClick={clearError}
          className="rounded p-1 text-red-400 hover:bg-red-100"
          aria-label="Dismiss error"
        >
          <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>
      </div>
    </div>
  );
}
