import {
  BarChart3, BookText, Bot, ClipboardList, Gavel, History, LayoutDashboard, LogOut, Megaphone, ListChecks, MessageSquare, ShieldCheck, Ticket, TicketCheck, TriangleAlert, Users } from "lucide-react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";

import { BrandMark } from "@/components/BrandMark";
import { CampaignSwitcher } from "@/components/CampaignSwitcher";
import { CountBadge } from "@/components/CountBadge";
import { EngagementPrompt } from "@/components/EngagementPrompt";
import { JudgeBell } from "@/components/JudgeBell";
import { MobileNav } from "@/components/MobileNav";
import { ShiftRoster } from "@/components/ShiftRoster";
import { SoundToggle } from "@/components/SoundToggle";
import { ThemeToggle } from "@/components/ThemeToggle";
import { TournamentToggle } from "@/components/TournamentToggle";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useAuth } from "@/lib/auth";
import { newTickets, useTicketCounters } from "@/lib/counters";
import { initials } from "@/lib/format";
import { useNewTicketAlert } from "@/lib/sound";
import { useTournament } from "@/lib/tournament";
import { ALL_TOURNAMENTS, tournamentsIn } from "@/lib/tournaments";
import { cn } from "@/lib/utils";

const NAV = {
  cm: [
    { to: "/dashboard", label: "Дашборд", icon: LayoutDashboard },
    { to: "/tickets", label: "Тикеты", icon: Ticket },
    // Статистики у менеджера нет: раздел показывает KPI и выплаты по всем,
    // и это дело супервайзера. Свои смены — здесь: отчёт при сдаче можно
    // не успеть увидеть, а он нужен и потом.
    { to: "/my-shifts", label: "Мои смены", icon: ClipboardList },
    { to: "/comments", label: "Комментарии", icon: MessageSquare },
    { to: "/regulations", label: "Регламент", icon: BookText },
    { to: "/history", label: "История", icon: History },
  ],
  // Менеджер инвайтов: обращений и смен у него нет, только промокоды.
  manager: [
    { to: "/invites", label: "Инвайты", icon: TicketCheck },
    { to: "/broadcasts", label: "Рассылки", icon: Megaphone },
  ],
  // Аналитик данных: одна страница и ничего больше. Узость роли — не упущение,
  // а смысл: она открывает паспортные данные игроков.
  analyst: [
    { to: "/players", label: "Игроки", icon: ListChecks },
    { to: "/kyc", label: "Сверка", icon: ShieldCheck },
    // Отдельным пунктом, а не фильтром в «Игроках»: этих людей в той
    // таблице нет вовсе — она строится от составов, а они из них выпали.
    { to: "/steam-mismatch", label: "Без связки", icon: TriangleAlert },
  ],
  // Судья: проверка игроков и вопросы от менеджеров поддержки.
  judge: [
    { to: "/verify", label: "Проверка игроков", icon: ShieldCheck },
    { to: "/judge-requests", label: "Вопросы от КМ", icon: Gavel },
  ],
  superuser: [
    { to: "/overview", label: "Обзор", icon: LayoutDashboard },
    // Инвайтов здесь нет: промокоды — работа маркетинга, и мешать её с
    // надзором за поддержкой в одном меню незачем.
    { to: "/cms", label: "Менеджеры", icon: Users },
    { to: "/shift-stats", label: "Статистика", icon: BarChart3 },
    { to: "/ai", label: "ИИ", icon: Bot },
    { to: "/judge-requests", label: "Судьи", icon: Gavel },
    { to: "/players", label: "Игроки", icon: ListChecks },
    // Супервайзеру сверка нужна не ради паспортов, а ради журнала обращений:
    // кто и кого смотрел. Его собственные просмотры пишутся туда же.
    { to: "/kyc", label: "Сверка", icon: ShieldCheck },
    // Отдельным пунктом, а не фильтром в «Игроках»: этих людей в той
    // таблице нет вовсе — она строится от составов, а они из них выпали.
    { to: "/steam-mismatch", label: "Без связки", icon: TriangleAlert },
    { to: "/comments", label: "Комментарии", icon: MessageSquare },
    { to: "/regulations", label: "Регламент", icon: BookText },
    { to: "/history", label: "История", icon: History },
  ],
};

// «Менеджер» уже занят поддержкой, поэтому новая роль названа полнее — иначе
// в списке учёток две разные работы выглядели бы одинаково.
const ROLE_LABEL = {
  cm: "Менеджер",
  manager: "Менеджер инвайтов",
  analyst: "Аналитик данных",
  judge: "Судья",
  superuser: "Супервайзер",
};

export function AppShell() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const { enabled: soundEnabled, toggle: toggleSound, permission } = useNewTicketAlert();
  const { data: counters } = useTicketCounters();
  const { scope, campaign } = useTournament();
  if (!user) return null;
  const items = NAV[user.role];
  // Смены, звук новых обращений и контур турнира — всё это про работу с
  // очередью. У аналитика её нет, а переключатель контура ему прямо врёт:
  // сверка ищет игрока по всем турнирам сразу, а не по выбранному.
  const worksWithQueue = user.role !== "analyst" && user.role !== "judge";
  // У кампании с единственным турниром выбирать нечего. Проверка нужна и здесь,
  // а не только внутри тумблера: без неё на телефоне оставалась бы пустая
  // полоса с разделителем — строка ни про что.
  // Роль без разделов: у судьи одна страница. Тогда и переключать нечего —
  // ни кампанию, ни контур, ни раздел. Оставить эти кнопки значило бы показать
  // органы управления, которые ничего не делают: проверка ищет по всем
  // турнирам сразу, независимо от выбранного.
  const bare = items.length === 0;
  // Судье контур не нужен: проверка ищет по всем турнирам, а очередь вопросов
  // фильтрует турнир сама. Переключатель кампании ему бы только врал.
  const scopeless = bare || user.role === "judge";
  const showToggle = !scopeless
    && campaign !== ALL_TOURNAMENTS
    && tournamentsIn(campaign).length > 1;

  return (
    <div className="flex min-h-screen flex-col">
      <header className="sticky top-0 z-30 border-b bg-background/80 backdrop-blur">
        <div className="mx-auto flex h-14 w-full max-w-[1200px] items-center gap-4 px-4 sm:px-6">
          {scopeless ? (
            <span className="flex items-center gap-2">
              <BrandMark className="h-6 w-6 shrink-0 text-primary" aria-hidden />
              <span className="text-sm font-semibold">{user.role === "judge" ? "Судейская" : "Проверка"}</span>
            </span>
          ) : (
            <CampaignSwitcher />
          )}

          <nav className="hidden items-center gap-1 lg:flex">
            {items.map(({ to, label, icon: Icon }) => (
              <NavLink
                key={to}
                to={to}
                className={({ isActive }) =>
                  cn(
                    "inline-flex items-center gap-2 rounded-md px-3 py-1.5 text-sm font-medium transition-colors",
                    isActive
                      ? "bg-secondary text-foreground"
                      : "text-muted-foreground hover:text-foreground",
                  )
                }
              >
                <Icon className="h-4 w-4" />
                {label}
                {/* Untaken tickets of the active contour, right where they live. */}
                {to === "/tickets" && (
                  <CountBadge count={newTickets(counters, scope)} tone="warning" label="новых тикетов" />
                )}
              </NavLink>
            ))}
          </nav>

          <div className="ml-auto flex items-center gap-2">
            {/* Контур нужен и аналитику: по нему режется список игроков.
                Скрыты от него только смены, звук и проверки вовлечённости. */}
            {showToggle && (
              <span className="hidden lg:inline">
                <TournamentToggle />
              </span>
            )}
            {(user.role === "cm" || user.role === "judge" || user.role === "superuser") && <JudgeBell />}
            {worksWithQueue && (
              <SoundToggle enabled={soundEnabled} onToggle={toggleSound} permission={permission} />
            )}
            <span className="hidden lg:inline">
              <ThemeToggle />
            </span>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" className="gap-2 px-2">
                  <Avatar className="h-7 w-7">
                    <AvatarFallback>{initials(user.display_name)}</AvatarFallback>
                  </Avatar>
                  <span className="hidden text-sm font-medium sm:inline">{user.display_name}</span>
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-52">
                <DropdownMenuLabel className="flex flex-col">
                  <span>{user.display_name}</span>
                  <span className="text-xs font-normal text-muted-foreground">{ROLE_LABEL[user.role]}</span>
                </DropdownMenuLabel>
                <DropdownMenuSeparator />
                <DropdownMenuItem
                  onClick={async () => {
                    await logout();
                    navigate("/login", { replace: true });
                  }}
                >
                  <LogOut />
                  Выйти
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </div>

        {/* На телефоне переключатель контуров живёт отдельной строкой: в шапке
            он ужимался до 24 пикселей по высоте — вдвое меньше пальца. */}
        {showToggle && (
          <div className="border-t px-4 py-2 lg:hidden">
            <TournamentToggle full />
          </div>
        )}
      </header>

      <main
        className={cn(
          "mx-auto w-full max-w-[1200px] flex-1 px-4 py-6 sm:px-6",
          // Запас под нижнее меню — только если оно есть: у судьи его нет, и
          // на телефоне снизу оставалась бы пустая полоса в палец высотой.
          !bare && "pb-[calc(4.5rem+env(safe-area-inset-bottom))] lg:pb-6",
        )}
      >
        <Outlet />
      </main>

      {worksWithQueue && <ShiftRoster />}
      {/* Проверка вовлечённости приходит в любой момент смены, поэтому живёт
          в оболочке, а не на конкретной странице. */}
      {worksWithQueue && <EngagementPrompt />}
      {!bare && <MobileNav items={items} ticketsBadge={newTickets(counters, scope)} />}
    </div>
  );
}
