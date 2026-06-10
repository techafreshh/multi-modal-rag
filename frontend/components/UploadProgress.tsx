"use client";

import { useEffect, useRef, useState } from "react";
import { getUploadStatus, UploadStatus, ApiError, getErrorMessage } from "@/lib/api-client";

interface Props {
  documentId: string;
  onCompleted: () => void;
  onFailed: (error: string) => void;
}

const STEPS = ["queued", "parsing", "captioning", "embedding", "completed"];

export function UploadProgress({ documentId, onCompleted, onFailed }: Props) {
  const [status, setStatus] = useState<UploadStatus | null>(null);
  const [polling, setPolling] = useState(true);
  const inFlightRef = useRef(false);

  useEffect(() => {
    if (!polling) return;
    const interval = setInterval(async () => {
      if (inFlightRef.current) return;
      inFlightRef.current = true;
      try {
        const result = await getUploadStatus(documentId);
        setStatus(result);
        if (result.status === "completed") {
          setPolling(false);
          onCompleted();
        } else if (result.status === "failed") {
          setPolling(false);
          onFailed(result.error || "Upload failed");
        }
      } catch (e) {
        setPolling(false);
        if (e instanceof ApiError) {
          onFailed(e.detail);
        } else {
          onFailed(getErrorMessage(e, "Failed to get upload status"));
        }
      } finally {
        inFlightRef.current = false;
      }
    }, 2000);
    return () => clearInterval(interval);
  }, [documentId, polling, onCompleted, onFailed]);

  if (!status) {
    return <div className="text-sm text-gray-500">Starting upload...</div>;
  }

  const currentStepIndex = STEPS.indexOf(status.status);
  const progressPercent =
    currentStepIndex >= 0 ? ((currentStepIndex + 1) / STEPS.length) * 100 : 0;

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between text-sm">
        <span className="font-medium text-gray-700">
          {status.filename}
        </span>
        <span className="text-gray-500">{status.status}</span>
      </div>
      <div className="h-2 w-full overflow-hidden rounded-full bg-gray-200">
        <div
          className="h-full rounded-full bg-blue-500 transition-all duration-300"
          style={{ width: `${progressPercent}%` }}
        />
      </div>
      {status.progress && (
        <div className="text-xs text-gray-500">
          Step {status.progress.current} of {status.progress.total}
          {status.progress.details && (
            <span>
              {" "}
              —{" "}
              {Object.entries(status.progress.details)
                .map(([k, v]) => `${k}: ${v}`)
                .join(", ")}
            </span>
          )}
        </div>
      )}
      {status.status === "completed" && (
        <div className="text-sm font-medium text-green-600">
          Ready to chat
        </div>
      )}
      {status.status === "failed" && (
        <div className="text-sm font-medium text-red-600">
          Upload failed — Try again
        </div>
      )}
    </div>
  );
}
