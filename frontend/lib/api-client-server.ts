import { getSessionToken } from "@/lib/session";
import { ApiError, UploadSummary } from "./api-client";

function getBackendBaseUrl(): string {
  return process.env.NEXT_PUBLIC_BACKEND_URL || "http://backend:8000";
}

export async function getUploadSummary(): Promise<UploadSummary> {
  const token = await getSessionToken();
  const response = await fetch(`${getBackendBaseUrl()}/upload/summary`, {
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
    cache: "no-store",
  });
  const data = await response.json();
  if (!response.ok) {
    throw new ApiError(
      response.status,
      data.detail || "Failed to get summary",
      data.code || "UNKNOWN",
      data.retry_after ?? null,
    );
  }
  return data as UploadSummary;
}
