import type { DefaultSession } from "next-auth";

declare module "next-auth" {
  interface Session {
    user: { id: string } & DefaultSession["user"];
  }
  interface User { github_id: string; }
  interface Profile {
    id: string | number;
    avatar_url?: string;
  }
}

declare module "next-auth/jwt" {
  interface JWT {
    github_id?: string;
    picture?: string;
  }
}

declare module "@auth/core/jwt" {
  interface JWT {
    github_id?: string;
    picture?: string;
  }
}
