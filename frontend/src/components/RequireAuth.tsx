import { Navigate, Outlet } from "react-router-dom";

import { TotpEnrollment } from "@/components/TotpEnrollment";
import type { Role } from "@/lib/api";
import { useAuth, homeFor } from "@/lib/auth";

export function RequireAuth({ role }: { role?: Role | Role[] }) {
  const { user, loading } = useAuth();
  if (loading) return null;
  if (!user) return <Navigate to="/login" replace />;
  // No role → any authenticated staff member (shared pages like History).
  // Список ролей нужен там, где страницу делят двое: сверку открывают и
  // аналитик, и супервайзер — заводить ему вторую учётку было бы нелепо.
  const allowed =
    role === undefined
      ? true
      : Array.isArray(role)
        ? role.includes(user.role)
        : user.role === role;
  if (!allowed) return <Navigate to={homeFor(user.role)} replace />;
  // Роль с обязательным вторым фактором до привязки не видит ничего: сервер ей
  // всё равно откажет, а пустые экраны с ошибками объясняют хуже, чем форма
  // привязки. Возвращаем её вместо Outlet, минуя и оболочку панели.
  if (user.totp_required && !user.totp_enrolled) return <TotpEnrollment />;
  return <Outlet />;
}
