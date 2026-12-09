import type { ReactNode } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { Shell } from "./components/Shell";
import { useSession } from "./state/session";
import { Login } from "./pages/Login";
import { Overview } from "./pages/Overview";
import { Queue } from "./pages/Queue";
import { ExceptionPage } from "./pages/ExceptionDetail";
import { Evaluation } from "./pages/Evaluation";
import { Audit } from "./pages/Audit";

function Protected({ children }: { children: ReactNode }) {
  const { me, loading } = useSession();
  if (loading) return <div className="h-full bg-ink-950" />;
  if (!me) return <Navigate to="/login" replace />;
  return <>{children}</>;
}

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route
        element={
          <Protected>
            <Shell />
          </Protected>
        }
      >
        <Route index element={<Overview />} />
        <Route path="/queue" element={<Queue />} />
        <Route path="/exceptions/:id" element={<ExceptionPage />} />
        <Route path="/evaluation" element={<Evaluation />} />
        <Route path="/audit" element={<Audit />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
