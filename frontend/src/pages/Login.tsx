import { useState } from "react";
import { post, type MfaChallenge, type User } from "../api";
import { useAuth } from "../App";

export default function Login() {
  const { setUser } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [mfaToken, setMfaToken] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      if (mfaToken) {
        setUser(await post<User>("/api/auth/mfa/verify", { mfa_token: mfaToken, code: code.trim() }));
        return;
      }
      const res = await post<User | MfaChallenge>("/api/auth/login", { email, password });
      if ("mfa_required" in res) {
        setMfaToken(res.mfa_token);
        setPassword("");
      } else {
        setUser(res);
      }
    } catch (err) {
      const msg = (err as Error).message;
      if (mfaToken && msg.startsWith("Sign-in expired")) {
        setMfaToken(null);
        setCode("");
      }
      setError(msg);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-wrap">
      <form className="card login" onSubmit={submit}>
        <div className="brand big">
          <span className="logo" aria-hidden />
          AI PACS
        </div>
        <p className="muted">Picture archiving with AI decision support</p>
        {mfaToken ? (
          <>
            <label>
              Verification code
              <input
                inputMode="numeric"
                autoComplete="one-time-code"
                autoFocus
                value={code}
                onChange={(e) => setCode(e.target.value)}
                placeholder="6-digit code or recovery code"
                required
                minLength={6}
                maxLength={32}
              />
            </label>
            <p className="tiny muted">Open your authenticator app, or use one of your recovery codes.</p>
          </>
        ) : (
          <>
            <label>
              Email
              <input type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required />
            </label>
            <label>
              Password
              <input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
            </label>
          </>
        )}
        {error && <div className="error" role="alert">{error}</div>}
        <button disabled={busy}>{busy ? "Checking…" : mfaToken ? "Verify" : "Sign in"}</button>
        {mfaToken && (
          <button type="button" className="ghost" onClick={() => { setMfaToken(null); setCode(""); setError(""); }}>
            Back
          </button>
        )}
        <p className="tiny muted">Access is logged. Authorized users only.</p>
      </form>
    </div>
  );
}
