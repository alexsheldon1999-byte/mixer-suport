import { useEffect, useState } from "react";
import { Navigate } from "react-router-dom";
import { getRole, restoreRole, type Role } from "../lib/auth";

export default function RequireRole({
  role,
  children,
}: {
  role: Role;
  children: React.ReactNode;
}) {
  const [current, setCurrent] = useState<Role | null | undefined>(() => getRole() ?? undefined);

  useEffect(() => {
    if (current !== undefined) return;
    restoreRole().then(setCurrent);
  }, [current]);

  if (current === undefined) return null;
  if (current !== role) return <Navigate to="/login" replace />;
  return <>{children}</>;
}
