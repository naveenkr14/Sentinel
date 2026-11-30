import Icon from "../components/Icon";
import { useState, type FormEvent } from "react";
import { useAuth } from "./AuthContext";

export default function LoginPage() {
  const { login } = useAuth();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError("");
    setSubmitting(true);
    try {
      await login(username, password);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Invalid credentials");
    } finally {
      setSubmitting(false);
    }
  };

  return <main className="auth-shell"><section className="auth-card"><div className="brand auth-brand"><Icon name="shield" className="brand-mark" size={23} /><div><div className="brand-name">Sentinel</div><div className="brand-subtitle">Trust Console</div></div></div><h1>Sign in</h1><p className="subtitle">Use your Sentinel analyst account to access risk decisions and evidence drafts.</p><form className="auth-form" onSubmit={submit}><label>Username or email<input autoComplete="username" value={username} onChange={(event) => setUsername(event.target.value)} required /></label><label>Password<input type="password" autoComplete="current-password" value={password} onChange={(event) => setPassword(event.target.value)} required /></label>{error && <div className="error-panel" role="alert"><Icon name="alert" />{error}</div>}<button className="auth-submit" type="submit" disabled={submitting}>{submitting ? "Signing in…" : "Sign in"}</button></form><div className="auth-foot">Defense-only system · human review required</div></section></main>;
}
