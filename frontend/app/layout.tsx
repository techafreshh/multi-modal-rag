import type { Metadata } from "next";
import { SessionProvider } from "next-auth/react";
import { Header } from "@/components/Header";
import { auth } from "@/lib/auth";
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
        <SessionProvider session={session}>
          <Header />
          {children}
        </SessionProvider>
      </body>
    </html>
  );
}
