import { redirect } from "next/navigation";
import { auth } from "@/lib/auth";
import { ChatShell } from "@/components/ChatShell";

export default async function Home() {
  const session = await auth();
  if (!session?.user) redirect("/login");

  return (
    <main className="flex min-h-screen items-center justify-center">
      <div className="text-center">
        <h1 className="text-2xl font-bold">Manual Assistant</h1>
        <p className="mt-2 text-sm text-gray-600">Welcome, {session.user.name ?? session.user.email}.</p>
        <ChatShell />
      </div>
    </main>
  );
}
