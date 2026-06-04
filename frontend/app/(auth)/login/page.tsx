import { signIn } from "@/lib/auth";

export default function LoginPage() {
  async function login() {
    "use server";
    await signIn("github", { redirectTo: "/" });
  }

  return (
    <form action={login} className="flex flex-col items-center gap-4 rounded-lg border bg-white p-8 shadow-sm">
      <h1 className="text-2xl font-semibold">Manual Assistant</h1>
      <p className="text-sm text-gray-600">Sign in to access your uploaded manuals.</p>
      <button type="submit" className="rounded-md bg-gray-900 px-4 py-2 text-sm font-medium text-white hover:bg-gray-800">
        Sign in with GitHub
      </button>
    </form>
  );
}
