import type { Metadata } from "next";
import { SessionProvider } from "next-auth/react";
import { CopilotKit } from "@copilotkit/react-core";
import { Header } from "@/components/Header";
import { ErrorProvider } from "@/components/ErrorContext";
import { auth } from "@/lib/auth";
import "@copilotkit/react-ui/styles.css";
import "./globals.css";

export const metadata: Metadata = {
  title: "Manual Assistant",
  description: "Multi-Modal RAG Manual Assistant",
};

export default async function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  const session = await auth();
  return (
    <html lang="en">
      <body>
        <CopilotKit runtimeUrl="/api/copilotkit">
          <SessionProvider session={session}>
            <ErrorProvider>
              <Header />
              {children}
            </ErrorProvider>
          </SessionProvider>
        </CopilotKit>
      </body>
    </html>
  );
}
