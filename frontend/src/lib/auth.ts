export type Role = "support";

const ROLE_KEY = "admin_role";

export function getRole(): Role | null {
  const role = sessionStorage.getItem(ROLE_KEY);
  return role === "support" ? role : null;
}

export function setRole(role: Role) {
  sessionStorage.setItem(ROLE_KEY, role);
}

export function clearRole() {
  sessionStorage.removeItem(ROLE_KEY);
}

export async function restoreRole(): Promise<Role | null> {
  try {
    const res = await fetch("/admin/me", { credentials: "same-origin" });
    if (!res.ok) {
      clearRole();
      return null;
    }
    const data = await res.json();
    const role = data.role === "support" ? data.role : null;
    if (role) setRole(role);
    else clearRole();
    return role;
  } catch {
    clearRole();
    return null;
  }
}

export function homeFor(_role: Role): string {
  return "/tickets";
}

export async function logout() {
  clearRole();
  try {
    await fetch("/admin/logout", { method: "POST", credentials: "same-origin" });
  } catch {
    /* best effort */
  }
  window.location.href = "/login";
}
