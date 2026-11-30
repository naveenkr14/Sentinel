import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import App, { ConsoleApp } from "./App";
import { AuthContext, type AuthContextValue } from "./auth/AuthContext";
import LoginPage from "./auth/LoginPage";
import ProtectedRoute from "./auth/ProtectedRoute";
import { ToastProvider } from "./components/Toast";

const guestAuth: AuthContextValue = { user: null, loading: false, login: async () => undefined, logout: async () => undefined, forbiddenMessage: "" };
const adminAuth: AuthContextValue = { user: { id: 1, username: "admin@example.com", role: "ADMIN", status: "ACTIVE" }, loading: false, login: async () => undefined, logout: async () => undefined, forbiddenMessage: "" };

describe("Sentinel application rendering", () => {
  it("renders the secure-session loading shell", () => {
    const markup = renderToStaticMarkup(<App />);
    expect(markup).toContain("Checking secure session");
  });

  it("renders the login page for an unauthenticated user", () => {
    const markup = renderToStaticMarkup(<AuthContext.Provider value={guestAuth}><LoginPage /></AuthContext.Provider>);
    expect(markup).toContain("Sign in");
    expect(markup).toContain("Username or email");
  });

  it("protects the console route for an unauthenticated user", () => {
    const markup = renderToStaticMarkup(<AuthContext.Provider value={guestAuth}><ProtectedRoute><div>console</div></ProtectedRoute></AuthContext.Provider>);
    expect(markup).toContain("Sign in");
    expect(markup).not.toContain(">console<");
  });

  it("renders the authenticated console and role", () => {
    const markup = renderToStaticMarkup(
      <AuthContext.Provider value={adminAuth}>
        <ToastProvider>
          <ProtectedRoute><ConsoleApp /></ProtectedRoute>
        </ToastProvider>
      </AuthContext.Provider>
    );
    expect(markup).toContain("Dashboard");
    expect(markup).toContain("admin@example.com");
    expect(markup).toContain("ADMIN");
  });
});
