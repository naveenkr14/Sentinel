import type { ReactNode } from "react";
import { useAuth } from "./AuthContext";
import LoginPage from "./LoginPage";

export default function ProtectedRoute({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  if (loading) return <main className="auth-shell"><div className="auth-loading">Checking secure session…</div></main>;
  if (!user) return <LoginPage />;
  return <>{children}</>;
}
