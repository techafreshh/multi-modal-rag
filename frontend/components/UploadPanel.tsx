"use client";

import { useRef, useState } from "react";
import { uploadPdf, UploadError } from "@/lib/api-client";
import { UploadProgress } from "./UploadProgress";

interface InFlight {
  file: File;
  documentId: string;
}

export function UploadPanel() {
  const [inFlight, setInFlight] = useState<InFlight | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const validateFile = (file: File): string | null => {
    if (file.type !== "application/pdf") {
      return "Only PDF files are allowed.";
    }
    if (file.size > 100 * 1024 * 1024) {
      return "File size must be less than 100 MB.";
    }
    return null;
  };

  const handleFile = async (file: File) => {
    setError(null);
    const validationError = validateFile(file);
    if (validationError) {
      setError(validationError);
      return;
    }
    try {
      const response = await uploadPdf(file);
      setInFlight({ file, documentId: response.document_id });
    } catch (e) {
      if (e instanceof UploadError) {
        setError(e.detail);
      } else {
        setError("Upload failed. Please try again.");
      }
    }
  };

  const onDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(true);
  };

  const onDragLeave = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
  };

  const onDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
    const file = e.dataTransfer?.files?.[0];
    if (file) handleFile(file);
  };

  const onBrowse = () => {
    inputRef.current?.click();
  };

  const onFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) handleFile(file);
    e.target.value = "";
  };

  const onCompleted = () => {
    setInFlight(null);
  };

  const onFailed = (errorMsg: string) => {
    setInFlight(null);
    setError(errorMsg);
  };

  if (inFlight) {
    return (
      <div className="px-4 py-3">
        <UploadProgress
          documentId={inFlight.documentId}
          onCompleted={onCompleted}
          onFailed={onFailed}
        />
      </div>
    );
  }

  return (
    <div className="px-4 py-3">
      <div
        onDragOver={onDragOver}
        onDragLeave={onDragLeave}
        onDrop={onDrop}
        onClick={onBrowse}
        className={`flex cursor-pointer flex-col items-center justify-center rounded-lg border-2 border-dashed p-6 transition-colors ${
          isDragging
            ? "border-blue-400 bg-blue-50"
            : "border-gray-300 hover:border-gray-400 hover:bg-gray-50"
        }`}
      >
        <svg
          className="mb-2 h-8 w-8 text-gray-400"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={2}
            d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12"
          />
        </svg>
        <p className="text-sm text-gray-600">
          Drag & drop a PDF here, or{" "}
          <span className="text-blue-600 underline">browse files</span>
        </p>
        <p className="mt-1 text-xs text-gray-400">PDF up to 100 MB</p>
      </div>
      {error && (
        <p className="mt-2 text-sm text-red-600">{error}</p>
      )}
      <input
        ref={inputRef}
        type="file"
        accept="application/pdf"
        className="hidden"
        onChange={onFileChange}
      />
    </div>
  );
}