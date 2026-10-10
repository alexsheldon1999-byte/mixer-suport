import { useState } from "react";
import { MoreHorizontal, type LucideIcon } from "lucide-react";
import { NavLink } from "react-router-dom";

import { CountBadge } from "@/components/CountBadge";
import { cn } from "@/lib/utils";

export interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
}

// Больше пяти пунктов в нижней панели не помещается: на экране 360 пикселей
// каждый станет уже 60, и подписи начнут рваться. Поэтому лишние уезжают
// в «Ещё» — так же поступают Material и iOS.
const MAX_TABS = 5;

/** Нижняя навигация — основной способ переключать разделы на телефоне.
 *
 *  Внизу, а не вверху, потому что до верхнего края экрана большим пальцем не
 *  дотянуться. Высота с запасом на системную полосу жестов: без
 *  safe-area-inset нижний ряд на iPhone перекрывается ею. */
export function MobileNav({
  items,
  ticketsBadge,
}: {
  items: NavItem[];
  ticketsBadge?: number;
}) {
  const [moreOpen, setMoreOpen] = useState(false);
  const compact = items.length > MAX_TABS;
  const primary = compact ? items.slice(0, MAX_TABS - 1) : items;
  const rest = compact ? items.slice(MAX_TABS - 1) : [];

  const tabClass = ({ isActive }: { isActive: boolean }) =>
    cn(
      // min-w-0: без него flex-1 не сжимается ниже длины подписи, и пять пунктов
      // распирали панель шире экрана — truncate ниже просто не срабатывал.
      "relative flex min-h-[52px] min-w-0 flex-1 flex-col items-center justify-center gap-0.5 px-1 py-1.5",
      "text-[10px] font-medium leading-tight transition-colors",
      isActive ? "text-primary" : "text-muted-foreground",
    );

  return (
    <>
      {moreOpen && (
        <div
          className="fixed inset-0 z-40 bg-black/50 lg:hidden"
          onClick={() => setMoreOpen(false)}
          aria-hidden
        />
      )}

      <nav
        aria-label="Разделы"
        className={cn(
          "fixed inset-x-0 bottom-0 z-40 border-t bg-background/95 backdrop-blur lg:hidden",
          "pb-[env(safe-area-inset-bottom)]",
        )}
      >
        {moreOpen && rest.length > 0 && (
          <div className="border-b p-2">
            {rest.map(({ to, label, icon: Icon }) => (
              <NavLink
                key={to}
                to={to}
                onClick={() => setMoreOpen(false)}
                className={({ isActive }) =>
                  cn(
                    "flex min-h-[48px] items-center gap-3 rounded-lg px-3 text-sm font-medium",
                    isActive ? "bg-secondary text-foreground" : "text-muted-foreground",
                  )
                }
              >
                <Icon className="h-5 w-5 shrink-0" />
                {label}
              </NavLink>
            ))}
          </div>
        )}

        <div className="flex items-stretch">
          {primary.map(({ to, label, icon: Icon }) => (
            <NavLink key={to} to={to} className={tabClass} onClick={() => setMoreOpen(false)}>
              <span className="relative">
                <Icon className="h-5 w-5" />
                {to === "/tickets" && (
                  <CountBadge
                    count={ticketsBadge}
                    tone="warning"
                    label="новых тикетов"
                    className="absolute -right-2.5 -top-1.5"
                  />
                )}
              </span>
              <span className="w-full truncate text-center">{label}</span>
            </NavLink>
          ))}

          {compact && (
            <button
              type="button"
              onClick={() => setMoreOpen((v) => !v)}
              aria-expanded={moreOpen}
              className={cn(
                "flex min-h-[52px] min-w-0 flex-1 flex-col items-center justify-center gap-0.5 px-1 py-1.5",
                "text-[10px] font-medium leading-tight transition-colors",
                moreOpen ? "text-primary" : "text-muted-foreground",
              )}
            >
              <MoreHorizontal className="h-5 w-5" />
              <span className="w-full truncate text-center">Ещё</span>
            </button>
          )}
        </div>
      </nav>
    </>
  );
}
