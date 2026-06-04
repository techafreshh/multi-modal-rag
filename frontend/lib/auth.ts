import NextAuth, { type NextAuthConfig } from "next-auth";
import GitHub from "next-auth/providers/github";

const config: NextAuthConfig = {
  providers: [
    GitHub({
      clientId: process.env.GITHUB_CLIENT_ID,
      clientSecret: process.env.GITHUB_CLIENT_SECRET,
    }),
  ],
  session: { strategy: "jwt" },
  pages: { signIn: "/login" },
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
