import { useQuery } from "@tanstack/react-query";

import { ticketCounters, type TicketCounters } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { tournamentsIn, type TournamentScope } from "@/lib/tournaments";

/** Badge counters for the whole panel. Every caller shares this one poll —
 *  React Query dedupes by key, so extra call sites cost no extra requests. */
export function useTicketCounters() {
  const { user } = useAuth();
  return useQuery({
    queryKey: ["ticket-counters"],
    queryFn: ticketCounters,
    refetchInterval: 5000,
    // Опрос продолжается и в фоновой вкладке — именно там уведомления и нужны.
    // По умолчанию библиотека его останавливает, и менеджер, свернувший панель,
    // не узнавал бы о новых обращениях вовсе.
    refetchIntervalInBackground: true,
    // Считать нечего на экране входа — и нечего маркетингу с аналитиком:
    // очередь обращений им закрыта, и опрос отвечал бы «403» каждые пять секунд.
    enabled:
      !!user && !["manager", "analyst", "judge"].includes(user.role),
  });
}

function scoped(data: TicketCounters | undefined, scope: TournamentScope) {
  if (!data) return [];
  // Счётчики приходят по турнирам, а область просмотра бывает целой кампанией —
  // разворачиваем её в набор здесь, одной точкой на всю панель.
  return tournamentsIn(scope).map((id) => data.tournaments[id]);
}

/** Untaken tickets in the given scope — the badge next to "Тикеты". */
export function newTickets(data: TicketCounters | undefined, scope: TournamentScope): number {
  return scoped(data, scope).reduce((sum, row) => sum + (row?.new ?? 0), 0);
}

/** Новые тикеты + непрочитанное + ждущие ответа — что контур просит у КМ.
 *  Значок гаснет только когда сходил менеджер, а не когда он просто посмотрел. */
export function pendingActions(data: TicketCounters | undefined, scope: TournamentScope): number {
  return scoped(data, scope).reduce((sum, row) => sum + (row?.actions ?? 0), 0);
}

/** Непрочитанное в моих обращениях выбранного контура — значок вкладки «Мои».
 *
 *  Именно контура, а не общий итог: список под значком показывает один турнир,
 *  и сквозной счётчик загорался от сообщения в соседнем — значок горит, а
 *  вкладка пуста. Про соседний контур по-прежнему говорит тумблер: его
 *  `actions` включают непрочитанное, так что незамеченным сообщение не
 *  останется. */
export function mineUnread(data: TicketCounters | undefined, scope: TournamentScope): number {
  return scoped(data, scope).reduce((sum, row) => sum + (row?.mine_unread ?? 0), 0);
}
