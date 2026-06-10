"use client";

import { useEffect, useState } from "react";
import {
  DocumentItem,
  DocumentsResponse,
  fetchDocuments,
  deleteDocument,
  UploadError,
} from "@/lib/api-client";
import { useChatEnabled } from "./ChatEnabledContext";

const statusConfig: Record<string, { label: string; className: string }> = {
  completed: { label: "Completed", className: "bg-green-100 text-green-700" },
  parsing: { label: "Parsing", className: "bg-blue-100 text-blue-700" },
  captioning: { label: "Captioning", className: "bg-blue-100 text-blue-700" },
  embedding: { label: "Embedding", className: "bg-blue-100 text-blue-700" },
  queued: { label: "Queued", className: "bg-gray-100 text-gray-600" },
  failed: { label: "Failed", className: "bg-red-100 text-red-700" },
};

export function DocumentList() {
  const { setChatEnabled } = useChatEnabled();
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [quotaUsed, setQuotaUsed] = useState(0);
  const [quotaMax, setQuotaMax] = useState(3);
  const [uploadsThisHour, setUploadsThisHour] = useState(0);
  const [uploadsMax, setUploadsMax] = useState(5);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const loadDocuments = async () => {
    try {
      setError(null);
      const data: DocumentsResponse = await fetchDocuments();
      setDocuments(data.documents);
      setQuotaUsed(data.quota_used);
      setQuotaMax(data.quota_max);
      setUploadsThisHour(data.uploads_this_hour);
      setUploadsMax(data.uploads_max);
    } catch (e) {
      if (e instanceof UploadError) {
        setError(e.detail);
      } else {
        setError("Failed to load documents.");
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadDocuments();
  }, []);

  const handleDelete = async (docId: string) => {
    setDeletingId(docId);
    setError(null);
    try {
      await deleteDocument(docId);
      const remaining = documents.filter((d) => d.id !== docId);
      setDocuments(remaining);
      setQuotaUsed((prev) => Math.max(0, prev - 1));
      if (remaining.length === 0) {
        setChatEnabled(false);
      }
    } catch (e) {
      if (e instanceof UploadError) {
        setError(e.detail);
      } else {
        setError("Failed to delete document.");
      }
    } finally {
      setDeletingId(null);
      setConfirmDeleteId(null);
    }
  };

  if (loading) {
    return (
      <div className="px-4 py-3">
        <p className="text-sm text-gray-400">Loading documents...</p>
      </div>
    );
  }

  if (documents.length === 0 && !error) {
    return null;
  }

  return (
    <div className="px-4 py-3">
      <div className="mb-3">
        <div className="flex items-center justify-between text-sm">
          <span className="text-gray-400">
            {quotaUsed} of {quotaMax} documents used
          </span>
        </div>
        <div className="mt-1 h-1.5 w-full rounded-full bg-gray-700">
          <div
            className="h-1.5 rounded-full bg-blue-500 transition-all"
            style={{ width: `${(quotaUsed / quotaMax) * 100}%` }}
          />
        </div>
        <p className="mt-1 text-xs text-gray-500">
          {uploadsMax - uploadsThisHour} uploads remaining this hour
        </p>
      </div>

      {error && (
        <p className="mb-2 text-sm text-red-600">{error}</p>
      )}

      <div className="space-y-2">
        {documents.map((doc) => {
          const status = statusConfig[doc.status] || statusConfig.queued;
          const isConfirming = confirmDeleteId === doc.id;
          const isDeleting = deletingId === doc.id;

          return (
            <div
              key={doc.id}
              className="rounded-lg border border-gray-700 p-3"
            >
              <div className="flex items-start justify-between">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-gray-200">
                    {doc.filename}
                  </p>
                  <div className="mt-1 flex items-center gap-2 text-xs text-gray-400">
                    <span>{doc.page_count} pages</span>
                    <span>{doc.image_count} images</span>
                    <span
                      className={`rounded px-1.5 py-0.5 text-xs font-medium ${status.className}`}
                    >
                      {status.label}
                    </span>
                  </div>
                </div>
                <div className="ml-2 flex-shrink-0">
                  {isConfirming ? (
                    <div className="flex items-center gap-1">
                      <span className="text-xs text-gray-400">Delete?</span>
                      <button
                        onClick={() => handleDelete(doc.id)}
                        disabled={isDeleting}
                        className="rounded bg-red-600 px-2 py-1 text-xs text-white hover:bg-red-700 disabled:opacity-50"
                      >
                        {isDeleting ? "..." : "Yes"}
                      </button>
                      <button
                        onClick={() => setConfirmDeleteId(null)}
                        disabled={isDeleting}
                        className="rounded bg-gray-600 px-2 py-1 text-xs text-white hover:bg-gray-500 disabled:opacity-50"
                      >
                        No
                      </button>
                    </div>
                  ) : (
                    <button
                      onClick={() => setConfirmDeleteId(doc.id)}
                      disabled={isDeleting || doc.status !== "completed"}
                      className="rounded p-1 text-gray-400 hover:bg-gray-700 hover:text-red-400 disabled:opacity-30"
                      title={
                        doc.status !== "completed"
                          ? "Cannot delete while processing"
                          : "Delete document"
                      }
                    >
                      <svg
                        className="h-4 w-4"
                        fill="none"
                        stroke="currentColor"
                        viewBox="0 0 24 24"
                      >
                        <path
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          strokeWidth={2}
                          d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16"
                        />
                      </svg>
                    </button>
                  )}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
