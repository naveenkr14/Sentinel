import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { getCurrentUser, login as apiLogin, logout as apiLogout, setAuthFailureHandler, setForbiddenHandler, type PublicUser } from "../lib/api";

export type AuthContextValue = {
  user: PublicUser | null;
  loading: boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  forbiddenMessage: string;
};

export const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<PublicUser | null>(null);
  const [loading, setLoading] = useState(true);
  const [forbiddenMessage, setForbiddenMessage] = useState("");

  useEffect(() => {
    const removeAuthHandler = setAuthFailureHandler(() => setUser(null));
    const removeForbiddenHandler = setForbiddenHandler((message) => setForbiddenMessage(message));
    getCurrentUser()
      .then((currentUser) => setUser(currentUser))
      .catch(() => setUser(null))
      .finally(() => setLoading(false));
    return () => {
      removeAuthHandler();
      removeForbiddenHandler();
    };
  }, []);

  const login = async (username: string, password: string) => {
    const nextUser = await apiLogin(username, password);
    setForbiddenMessage("");
    setUser(nextUser);
  };

  const logout = async () => {
    await apiLogout();
    setUser(null);
    setForbiddenMessage("");
  };

  return <AuthContext.Provider value={{ user, loading, login, logout, forbiddenMessage }}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside AuthProvider");
  return value;
}
