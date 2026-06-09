import { redirect } from "next/navigation";
import { auth } from "@/lib/auth";
import { ChatShell } from "@/components/ChatShell";
import { ChatEnabledProvider } from "@/components/ChatEnabledContext";
import { getUploadSummary } from "@/lib/api-client-server";

export default async function Home() {
  const session = await auth();
  if (!session?.user) redirect("/login");

  const summary = await getUploadSummary();
  const initialChatEnabled = summary.chat_enabled;

  return (
    <main className="flex min-h-screen items-center justify-center">
      <div className="text-center">
        <h1 className="text-2xl font-bold">Manual Assistant</h1>
        <p className="mt-2 text-sm text-gray-600">Welcome, {session.user.name ?? session.user.email}.</p>
        <ChatEnabledProvider initial={initialChatEnabled}>
          <ChatShell />
        </ChatEnabledProvider>
      </div>
    </main>
  );
}