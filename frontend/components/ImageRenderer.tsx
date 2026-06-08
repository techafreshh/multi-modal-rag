"use client";

import { useState } from "react";
import { useRenderToolCall } from "@copilotkit/react-core";

function ImageCard({ url, caption, page, isStreaming }: {
  url: string;
  caption?: string;
  page?: number;
  isStreaming: boolean;
}) {
  const [hasError, setHasError] = useState(false);

  if (hasError) {
    return (
      <figure className="my-2 max-w-md rounded-lg border border-red-200 bg-red-50 p-3">
        <figcaption className="text-sm text-gray-700">
          {caption ?? "Image unavailable"}
        </figcaption>
        {page != null && (
          <p className="text-xs text-gray-500">Page {page}</p>
        )}
      </figure>
    );
  }

  return (
    <figure className={`my-2 max-w-md rounded-lg border ${isStreaming ? "opacity-60" : ""}`}>
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src={url}
        alt={caption ?? "Manual diagram"}
        className="rounded-t-lg w-full"
        onError={() => setHasError(true)}
      />
      <figcaption className="p-2">
        <p className="text-sm text-gray-700">{caption}</p>
        {page != null && (
          <p className="text-xs text-gray-500">Page {page}</p>
        )}
      </figcaption>
    </figure>
  );
}

export function ImageRenderer() {
  useRenderToolCall({
    name: "show_image",
    parameters: [
      { name: "url", type: "string", required: true },
      { name: "caption", type: "string" },
      { name: "page", type: "number" },
    ],
    render: ({ status, args }) => {
      if (!args.url) return <></>;
      return (
        <ImageCard
          url={args.url}
          caption={args.caption}
          page={args.page}
          isStreaming={status === "inProgress"}
        />
      );
    },
  });
  return null;
}
