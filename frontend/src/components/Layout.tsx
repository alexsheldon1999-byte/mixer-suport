import { NavLink } from "react-router-dom";
import { motion } from "framer-motion";
import { getRole, logout } from "../lib/auth";
import { BrandLogo } from "./Logo";
import { pageIn } from "./motion";

const roleLabel: Record<string, string> = { support: "Поддержка", broadcast: "Рассылка" };

function NavItem({ to, children }: { to: string; children: React.ReactNode }) {
  return (
    <NavLink
      to={to}
      className={({ isActive }) =>
        "rounded-md px-2.5 py-1 text-[13px] font-medium transition-colors " +
        (isActive ? "bg-surface-2 text-ink" : "text-muted hover:text-ink")
      }
    >
      {children}
    </NavLink>
  );
}

export default function Layout({ children }: { children: React.ReactNode }) {
  const role = getRole();
  return (
    <div className="min-h-screen">
      <header className="sticky top-0 z-30 border-b border-line-soft bg-bg">
        <div className="mx-auto flex min-h-14 w-full max-w-[1180px] items-center gap-2 px-3 py-2 sm:gap-4 sm:px-6 sm:py-0">
          <BrandLogo className="h-5 w-auto sm:h-6" />
          <div className="mx-0 h-5 w-px bg-line-soft sm:mx-1" />
          <nav className="flex items-center gap-1">
            {role === "support" && <NavItem to="/tickets">Тикеты</NavItem>}
            {role === "broadcast" && <NavItem to="/broadcast">Рассылка</NavItem>}
          </nav>
          <div className="ml-auto flex items-center gap-1 sm:gap-3">
            {role && (
              <span className="hidden items-center gap-1.5 text-2xs font-medium text-faint sm:inline-flex">
                <span className="h-1.5 w-1.5 rounded-full bg-success" />
                {roleLabel[role] || role}
              </span>
            )}
            <button
              className="rounded-md px-2 py-1 text-[13px] font-medium text-faint transition-colors hover:text-coral"
              onClick={logout}
            >
              Выйти
            </button>
          </div>
        </div>
      </header>
      <motion.main
        variants={pageIn}
        initial="hidden"
        animate="show"
        className="mx-auto w-full max-w-[1180px] px-3 py-4 sm:px-6 sm:py-6"
      >
        {children}
      </motion.main>
    </div>
  );
}
