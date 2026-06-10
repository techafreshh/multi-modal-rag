export interface UploadStatus {
  document_id: string;
  task_id: string | null;
  filename: string;
  status: string;
  progress: {
    name: string;
    current: number;
    total: number;
    details: Record<string, unknown> | null;
  } | null;
  error: string | null;
  created_at: string;
}

export interface UploadResponse {
  task_id: string;
  document_id: string;
  status: string;
  message: string;
  page_count: number;
  image_count: number;
}

export interface UploadSummary {
  chat_enabled: boolean;
  latest_document_id: string | null;
  latest_status: string | null;
  latest_filename: string | null;
}

export class UploadError extends Error {
  constructor(
    public status: number,
    public detail: string,
  ) {
    super(detail);
    this.name = "UploadError";
  }
}

function getBackendBaseUrl(): string {
  return process.env.NEXT_PUBLIC_BACKEND_URL || "http://backend:8000";
}

function getClientSessionToken(): string | null {
  if (typeof document === "undefined") return null;
  const cookieNames = [
    "authjs.session-token",
    "__Secure-authjs.session-token",
    "next-auth.session-token",
    "__Secure-next-auth.session-token",
  ];
  const cookies = document.cookie.split(";").map((c) => c.trim());
  for (const name of cookieNames) {
    for (const cookie of cookies) {
      const [key, value] = cookie.split("=");
      if (key === name && value) return decodeURIComponent(value);
    }
  }
  return null;
}

export async function uploadPdf(file: File): Promise<UploadResponse> {
  const token = getClientSessionToken();
  const formData = new FormData();
  formData.append("file", file);
  const response = await fetch(`${getBackendBaseUrl()}/upload`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
    body: formData,
  });
  const data = await response.json();
  if (!response.ok) {
    throw new UploadError(response.status, data.detail || "Upload failed");
  }
  return data as UploadResponse;
}

export async function getUploadStatus(documentId: string): Promise<UploadStatus> {
  const token = getClientSessionToken();
  const response = await fetch(`${getBackendBaseUrl()}/upload/status/${documentId}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
  });
  const data = await response.json();
  if (!response.ok) {
    throw new UploadError(response.status, data.detail || "Failed to get status");
  }
  return data as UploadStatus;
}

export interface DocumentItem {
  id: string;
  filename: string;
  page_count: number;
  status: string;
  image_count: number;
  created_at: string;
}

export interface DocumentsResponse {
  documents: DocumentItem[];
  quota_used: number;
  quota_max: number;
  uploads_this_hour: number;
  uploads_max: number;
}

export async function fetchDocuments(): Promise<DocumentsResponse> {
  const token = getClientSessionToken();
  const response = await fetch(`${getBackendBaseUrl()}/documents`, {
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
  });
  const data = await response.json();
  if (!response.ok) throw new UploadError(response.status, data.detail || "Failed to fetch documents");
  return data as DocumentsResponse;
}

export async function deleteDocument(docId: string): Promise<void> {
  const token = getClientSessionToken();
  const response = await fetch(`${getBackendBaseUrl()}/documents/${docId}`, {
    method: "DELETE",
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
  });
  if (!response.ok) {
    const data = await response.json();
    throw new UploadError(response.status, data.detail || "Failed to delete document");
  }
}

export async function cleanupAll(): Promise<void> {
  const token = getClientSessionToken();
  const response = await fetch(`${getBackendBaseUrl()}/cleanup/all`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
  });
  if (!response.ok) {
    const data = await response.json();
    throw new UploadError(response.status, data.detail || "Failed to delete all data");
  }
}