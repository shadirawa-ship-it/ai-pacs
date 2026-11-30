import { useEffect, useState } from "react";
import QRCode from "qrcode";
import { post, type User } from "../api";
import { useAuth } from "../App";

/** Change your own password. */
export function PasswordForm({ forced = false }: { forced?: boolean }) {
  const { setUser } = useAuth();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setErr("");
    setMsg("");
    if (next !== confirm) {
      setErr("The new passwords do not match");
      return;
    }
    try {
      const u = await post<User>("/api/auth/password", { current_password: current, new_password: next });
      setCurrent("");
      setNext("");
      setConfirm("");
      setMsg("Password changed. Other sessions were signed out.");
      setUser(u);
    } catch (e) {
      setErr((e as Error).message);
    }
  }

  return (
    <form className="card pad stack" onSubmit={submit}>
      <h3>{forced ? "Choose your own password" : "Change password"}</h3>
      {forced && <p className="muted">Your password was set by an administrator. Pick a new one to continue.</p>}
      <label>
        Current password
        <input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} required />
      </label>
      <label>
        New password
        <input type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} required minLength={12} maxLength={256} />
      </label>
      <label>
        Confirm new password
        <input type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} required minLength={12} maxLength={256} />
      </label>
      <p className="tiny muted">At least 12 characters. A passphrase of several unrelated words works well. Common passwords are refused.</p>
      {err && <div className="error" role="alert">{err}</div>}
      {msg && <div className="ok">{msg}</div>}
      <button>Save password</button>
    </form>
  );
}

/** Enroll an authenticator app (TOTP) and show recovery codes once. */
export function MfaSetup({ forced = false }: { forced?: boolean }) {
  const { user, setUser } = useAuth();
  const [secret, setSecret] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [qr, setQr] = useState("");
  const [code, setCode] = useState("");
  const [recovery, setRecovery] = useState<string[] | null>(null);
  const [pending, setPending] = useState<User | null>(null);
  const [err, setErr] = useState("");
  const [disable, setDisable] = useState({ password: "", code: "" });

  useEffect(() => {
    if (secret) QRCode.toDataURL(secret.otpauth_uri, { margin: 1, width: 200 }).then(setQr).catch(() => setQr(""));
  }, [secret]);

  async function start() {
    setErr("");
    try {
      setSecret(await post("/api/auth/mfa/setup"));
    } catch (e) {
      setErr((e as Error).message);
    }
  }

  async function enable(e: React.FormEvent) {
    e.preventDefault();
    setErr("");
    try {
      const res = await post<{ user: User; recovery_codes: string[] }>("/api/auth/mfa/enable", { code: code.trim() });
      setRecovery(res.recovery_codes);
      setPending(res.user);
      setSecret(null);
    } catch (e) {
      setErr((e as Error).message);
    }
  }

  async function turnOff(e: React.FormEvent) {
    e.preventDefault();
    setErr("");
    try {
      setUser(await post<User>("/api/auth/mfa/disable", disable));
      setDisable({ password: "", code: "" });
    } catch (e) {
      setErr((e as Error).message);
    }
  }

  if (recovery) {
    return (
      <div className="card pad stack">
        <h3>Two-step verification is on</h3>
        <p>Save these recovery codes somewhere safe. Each works once if you lose your device. They will not be shown again.</p>
        <pre className="codes">{recovery.join("\n")}</pre>
        <button onClick={() => { setRecovery(null); if (pending) setUser(pending); }}>I have saved my codes</button>
      </div>
    );
  }

  if (user?.mfa_enabled) {
    return (
      <form className="card pad stack" onSubmit={turnOff}>
        <h3>Two-step verification</h3>
        <p className="ok">On. You are asked for a code from your authenticator app at each sign-in.</p>
        <details>
          <summary>Turn off</summary>
          <label>
            Password
            <input type="password" autoComplete="current-password" value={disable.password} onChange={(e) => setDisable({ ...disable, password: e.target.value })} required />
          </label>
          <label>
            Current code
            <input inputMode="numeric" autoComplete="one-time-code" value={disable.code} onChange={(e) => setDisable({ ...disable, code: e.target.value })} required minLength={6} />
          </label>
          {err && <div className="error" role="alert">{err}</div>}
          <button className="danger">Turn off two-step verification</button>
        </details>
      </form>
    );
  }

  return (
    <div className="card pad stack">
      <h3>Set up two-step verification</h3>
      {forced && <p className="muted">Your organization requires a second sign-in step for access to patient images.</p>}
      {!secret ? (
        <>
          <p>Use an authenticator app such as Microsoft Authenticator, Google Authenticator or 1Password.</p>
          {err && <div className="error" role="alert">{err}</div>}
          <button onClick={start}>Start setup</button>
        </>
      ) : (
        <form className="stack" onSubmit={enable}>
          <p>1. Scan this code with your authenticator app.</p>
          {qr && <img className="qr" src={qr} alt="QR code for your authenticator app" width={200} height={200} />}
          <p className="tiny muted">Can't scan? Enter this key manually: <code className="secret">{secret.secret}</code></p>
          <label>
            2. Enter the 6-digit code it shows
            <input inputMode="numeric" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} required minLength={6} maxLength={8} autoFocus />
          </label>
          {err && <div className="error" role="alert">{err}</div>}
          <button>Turn on</button>
        </form>
      )}
    </div>
  );
}

/** Shown instead of the app until a required password change / MFA enrollment is done. */
export function AccountSetup() {
  const { user, setUser } = useAuth();
  const logout = async () => {
    await post("/api/auth/logout").catch(() => {});
    setUser(null);
  };
  return (
    <div className="login-wrap">
      <div className="setup">
        <div className="brand big">
          <span className="logo" aria-hidden />
          AI PACS
        </div>
        {user?.must_change_password ? <PasswordForm forced /> : <MfaSetup forced />}
        <button className="ghost" onClick={logout}>Sign out</button>
      </div>
    </div>
  );
}

export default function Account() {
  const { user } = useAuth();
  return (
    <div className="page narrow stack">
      <h2>Account</h2>
      <p className="muted">
        Signed in as {user?.email}. Sessions end after {user?.session_idle_minutes} minutes without activity.
      </p>
      <MfaSetup />
      <PasswordForm />
    </div>
  );
}
