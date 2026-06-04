import NextAuth, { type NextAuthConfig } from "next-auth";
import GitHub from "next-auth/providers/github";
import { SignJWT, jwtVerify } from "jose";

async function encode(payload: Record<string, unknown>, secret: string): Promise<string> {
  const key = new TextEncoder().encode(secret);
  return new SignJWT(payload)
    .setProtectedHeader({ alg: "HS256" })
    .setIssuedAt()
    .setExpirationTime("30d")
    .sign(key);
}

async function decode(token: string, secret: string): Promise<Record<string, unknown> | null> {
  try {
    const key = new TextEncoder().encode(secret);
    const { payload } = await jwtVerify(token, key, { algorithms: ["HS256"] });
    return payload as Record<string, unknown>;
  } catch {
    return null;
  }
}

const config: NextAuthConfig = {
  providers: [
    GitHub({
      clientId: process.env.GITHUB_CLIENT_ID,
      clientSecret: process.env.GITHUB_CLIENT_SECRET,
    }),
  ],
  session: { strategy: "jwt" },
  pages: { signIn: "/login" },
  jwt: {
    encode: ({ token, secret }) => encode(token as Record<string, unknown>, secret as string),
    decode: ({ token, secret }) => decode(token as string, secret as string),
  },
  callbacks: {
    async jwt({ token, profile }) {
      if (profile?.id != null) token.github_id = String(profile.id);
      if (profile?.avatar_url) token.picture = profile.avatar_url;
      return token;
    },
    async session({ session, token }) {
      if (session.user && token.github_id) session.user.id = token.github_id;
      return session;
    },
  },
};

export const { handlers, auth, signIn, signOut } = NextAuth(config);
