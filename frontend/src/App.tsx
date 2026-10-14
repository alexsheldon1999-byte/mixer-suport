import { Suspense, lazy } from "react";
import { Navigate, Route, Routes } from "react-router-dom";

import { AppShell } from "@/components/AppShell";
import { RequireAuth } from "@/components/RequireAuth";
import { useAuth, homeFor } from "@/lib/auth";
import Login from "@/pages/Login";
import Broadcasts from "@/pages/Broadcasts";
import Invites from "@/pages/Invites";
import ShiftStats from "@/pages/ShiftStats";
import Tickets from "@/pages/Tickets";
import Dashboard from "@/pages/Dashboard";
import Cms from "@/pages/Cms";
import Ai from "@/pages/Ai";
import Overview from "@/pages/Overview";
import Comments from "@/pages/Comments";
import MyShifts from "@/pages/MyShifts";

// Recharts is heavy and only used here — split it out of the main bundle.
const CmDetail = lazy(() => import("@/pages/CmDetail"));
const Kyc = lazy(() => import("@/pages/Kyc"));
const Players = lazy(() => import("@/pages/Players"));
const SteamMismatch = lazy(() => import("@/pages/SteamMismatch"));
const Verify = lazy(() => import("@/pages/Verify"));
const History = lazy(() => import("@/pages/History"));
const Regulations = lazy(() => import("@/pages/Regulations"));
const JudgeRequests = lazy(() => import("@/pages/JudgeRequests"));

function Home() {
  const { user, loading } = useAuth();
  if (loading) return null;
  return <Navigate to={user ? homeFor(user.role) : "/login"} replace />;
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />

      <Route element={<RequireAuth role="cm" />}>
        <Route element={<AppShell />}>
          <Route path="/dashboard" element={<Dashboard />} />
          <Route path="/tickets" element={<Tickets />} />
          <Route path="/my-shifts" element={<MyShifts />} />
        </Route>
      </Route>

      {/* Маркетинг: своя единственная страница, и больше её никто не открывает. */}
      <Route element={<RequireAuth role="manager" />}>
        <Route element={<AppShell />}>
          <Route path="/invites" element={<Invites />} />
          <Route path="/broadcasts" element={<Broadcasts />} />
        </Route>
      </Route>

      {/* Судья: одна страница с поиском. Аналитик и супервайзер входят сюда же —
          то, что видит судья, подмножество их доступа. */}
      <Route element={<RequireAuth role={["judge", "analyst", "superuser"]} />}>
        <Route element={<AppShell />}>
          <Route
            path="/verify"
            element={
              <Suspense fallback={null}>
                <Verify />
              </Suspense>
            }
          />
        </Route>
      </Route>

      {/* Вопросы КМ судьям: судья отвечает, супервайзер следит за очередью.
          Аналитику не открываются. */}
      <Route element={<RequireAuth role={["judge", "superuser"]} />}>
        <Route element={<AppShell />}>
          <Route
            path="/judge-requests"
            element={
              <Suspense fallback={null}>
                <JudgeRequests />
              </Suspense>
            }
          />
        </Route>
      </Route>

      {/* Сверка игрока с верификацией: аналитик и супервайзер. Второй — ради
          журнала обращений, а не ради паспортов. */}
      <Route element={<RequireAuth role={["analyst", "superuser"]} />}>
        <Route element={<AppShell />}>
          <Route
            path="/kyc"
            element={
              <Suspense fallback={null}>
                <Kyc />
              </Suspense>
            }
          />
          <Route
            path="/players"
            element={
              <Suspense fallback={null}>
                <Players />
              </Suspense>
            }
          />
          <Route
            path="/steam-mismatch"
            element={
              <Suspense fallback={null}>
                <SteamMismatch />
              </Suspense>
            }
          />
        </Route>
      </Route>

      <Route element={<RequireAuth role="superuser" />}>
        <Route element={<AppShell />}>
          <Route path="/overview" element={<Overview />} />
          <Route path="/cms" element={<Cms />} />
          <Route path="/shift-stats" element={<ShiftStats />} />
          <Route path="/ai" element={<Ai />} />
          <Route
            path="/cms/:id"
            element={
              <Suspense fallback={null}>
                <CmDetail />
              </Suspense>
            }
          />
        </Route>
      </Route>

      {/* Shared by both roles */}
      <Route element={<RequireAuth />}>
        <Route element={<AppShell />}>
          <Route
            path="/history"
            element={
              <Suspense fallback={null}>
                <History />
              </Suspense>
            }
          />
          <Route path="/comments" element={<Comments />} />
          <Route
            path="/regulations"
            element={
              <Suspense fallback={null}>
                <Regulations />
              </Suspense>
            }
          />
          {/* Old bookmarks to the former "Скрипты" tab. */}
          <Route path="/scripts" element={<Navigate to="/regulations" replace />} />
        </Route>
      </Route>

      <Route path="/" element={<Home />} />
      <Route path="*" element={<Home />} />
    </Routes>
  );
}
