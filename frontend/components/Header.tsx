"use client";

import { signOut, useSession } from "next-auth/react";
import { useError } from "./ErrorContext";
import { getErrorMessage } from "@/lib/api-client";

export function Header() {
  const { data: session, status } = useSession();
  const { showError } = useError();
  if (status !== "authenticated" || !session?.user) return null;

  const handleSignOut = async () => {
    try {
      await signOut({ callbackUrl: "/login" });
    } catch (e) {
      showError(getErrorMessage(e, "Sign out failed. Please try again."));
    }
  };

  return (
    <header className="flex items-center justify-between border-b bg-white px-6 py-3">
      <div className="text-sm font-semibold">Manual Assistant</div>
      <div className="flex items-center gap-3">
        {session.user.image ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={session.user.image} alt={session.user.name ?? "User"} className="h-8 w-8 rounded-full" />
        ) : null}
        <span className="text-sm text-gray-700">{session.user.name ?? session.user.email}</span>
        <button onClick={handleSignOut} className="rounded-md border px-3 py-1 text-sm hover:bg-gray-50">
          Sign out
        </button>
      </div>
    </header>
  );
}
