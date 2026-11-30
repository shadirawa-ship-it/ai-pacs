import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { Navigate, NavLink, Route, Routes, useNavigate } from "react-router-dom";
import { api, canUpload, canUseAI, post, type User } from "./api";
import AlertsBanner from "./components/AlertsBanner";
import Login from "./pages/Login";
import Worklist from "./pages/Worklist";
import StudyPage from "./pages/Study";
import Upload from "./pages/Upload";
import Admin from "./pages/Admin";
import Orders from "./pages/Orders";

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
    window.addEventListener("pacs:unauthorized", onUnauth);
    return () => window.removeEventListener("pacs:unauthorized", onUnauth);
  }, []);

  if (loading) return <div className="center muted">Loading…</div>;

  return (
    <Ctx.Provider value={{ user, setUser }}>
      {user ? (
        <Shell>
          <Routes>
            <Route path="/" element={<Worklist />} />
            <Route path="/studies/:id" element={<StudyPage />} />
            <Route path="/orders" element={<Orders />} />
            {canUpload(user) && <Route path="/upload" element={<Upload />} />}
            {user.role === "admin" && <Route path="/admin" element={<Admin />} />}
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
          <span>{user?.name}</span>
          <span className="role">{user?.role}</span>
          <button className="ghost" onClick={logout}>Sign out</button>
        </div>
      </header>
      {canUseAI(user) && <AlertsBanner />}
      <main>{children}</main>
    </div>
  );
}
