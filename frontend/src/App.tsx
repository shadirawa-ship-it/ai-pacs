import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { Navigate, NavLink, Route, Routes, useNavigate } from "react-router-dom";
import { api, canUpload, canUseAI, isRestricted, post, type User } from "./api";
import AlertsBanner from "./components/AlertsBanner";
import Login from "./pages/Login";
import Worklist from "./pages/Worklist";
import StudyPage from "./pages/Study";
import Upload from "./pages/Upload";
import Admin from "./pages/Admin";
import Orders from "./pages/Orders";
import Account, { AccountSetup } from "./pages/Account";

interface AuthCtx {
  user: User | null;
  setUser: (u: User | null) => void;
}
const Ctx = createContext<AuthCtx>({ user: null, setUser: () => {} });
export const useAuth = () => useContext(Ctx);

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api<User>("/api/auth/me")
      .then(setUser)
      .catch(() => setUser(null))
      .finally(() => setLoading(false));
    const onUnauth = () => setUser(null);
    const onSetup = () => api<User>("/api/auth/me").then(setUser).catch(() => setUser(null));
    window.addEventListener("pacs:unauthorized", onUnauth);
    window.addEventListener("pacs:account-setup", onSetup);
    return () => {
      window.removeEventListener("pacs:unauthorized", onUnauth);
      window.removeEventListener("pacs:account-setup", onSetup);
    };
  }, []);

  const clearUser = useCallback(() => setUser(null), []);
  useIdleLogout(user, clearUser);

  if (loading) return <div className="center muted">Loading…</div>;

  return (
    <Ctx.Provider value={{ user, setUser }}>
      {user && isRestricted(user) ? (
        <AccountSetup />
      ) : user ? (
        <Shell>
          <Routes>
            <Route path="/" element={<Worklist />} />
            <Route path="/studies/:id" element={<StudyPage />} />
            <Route path="/orders" element={<Orders />} />
            {canUpload(user) && <Route path="/upload" element={<Upload />} />}
            {user.role === "admin" && <Route path="/admin" element={<Admin />} />}
            <Route path="/account" element={<Account />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </Shell>
      ) : (
        <Routes>
          <Route path="*" element={<Login />} />
        </Routes>
      )}
    </Ctx.Provider>
  );
}

function Shell({ children }: { children: React.ReactNode }) {
  const { user, setUser } = useAuth();
  const nav = useNavigate();
  const logout = useCallback(async () => {
    await post("/api/auth/logout").catch(() => {});
    setUser(null);
    nav("/");
  }, [nav, setUser]);

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <span className="logo" aria-hidden />
          AI PACS
        </div>
        <nav>
          <NavLink to="/" end>Worklist</NavLink>
          <NavLink to="/orders">Schedule</NavLink>
          {canUpload(user) && <NavLink to="/upload">Upload</NavLink>}
          {user?.role === "admin" && <NavLink to="/admin">Admin</NavLink>}
        </nav>
        <div className="userbox">
          <NavLink to="/account" className="username" title="Account and security">{user?.name}</NavLink>
          <span className="role">{user?.role}</span>
          <button className="ghost" onClick={logout}>Sign out</button>
        </div>
      </header>
      {canUseAI(user) && <AlertsBanner />}
      <main>{children}</main>
    </div>
  );
}

/** Automatic logoff (HIPAA 164.312(a)(2)(iii)): sign out after the configured
 * minutes without keyboard, mouse or touch input. The server enforces the same
 * idle limit; this makes the screen clear itself on an unattended workstation. */
function useIdleLogout(user: User | null, onLogout: () => void) {
  const last = useRef(Date.now());
  useEffect(() => {
    if (!user) return;
    const limit = (user.session_idle_minutes || 15) * 60_000;
    const mark = () => { last.current = Date.now(); };
    const events = ["mousedown", "keydown", "wheel", "touchstart", "pointermove"] as const;
    events.forEach((e) => window.addEventListener(e, mark, { passive: true }));
    mark();
    let lastPing = Date.now();
    const t = setInterval(() => {
      const now = Date.now();
      if (now - last.current > limit) {
        post("/api/auth/logout").catch(() => {});
        onLogout();
      } else if (now - last.current < 60_000 && now - lastPing > 120_000) {
        // Reading images makes no API calls; tell the server the user is still here
        lastPing = now;
        api("/api/auth/me").catch(() => {});
      }
    }, 15_000);
    return () => {
      clearInterval(t);
      events.forEach((e) => window.removeEventListener(e, mark));
    };
  }, [user, onLogout]);
}
