import { Navigate, Route, Routes } from "react-router-dom";
import { useEffect, useState } from "react";
import { getRole, homeFor, restoreRole, type Role } from "./lib/auth";
import RequireRole from "./components/RequireRole";
import Login from "./pages/Login";
import Tickets from "./pages/Tickets";
import Broadcast from "./pages/Broadcast";

function Home() {
  const [role, setRole] = useState<Role | null | undefined>(() => getRole() ?? undefined);

  useEffect(() => {
    if (role !== undefined) return;
    restoreRole().then(setRole);
  }, [role]);

  if (role === undefined) return null;
  return <Navigate to={role ? homeFor(role) : "/login"} replace />;
}

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Home />} />
      <Route path="/login" element={<Login />} />
      <Route
        path="/tickets"
        element={
          <RequireRole role="support">
            <Tickets />
          </RequireRole>
        }
      />
      <Route
        path="/broadcast"
        element={
          <RequireRole role="broadcast">
            <Broadcast />
          </RequireRole>
        }
      />
      <Route path="*" element={<Home />} />
    </Routes>
  );
}
