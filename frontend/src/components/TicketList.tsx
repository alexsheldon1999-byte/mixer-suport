import { AnimatePresence, motion } from "framer-motion";
import { BadgeCheck, MessageSquare, UserRound } from "lucide-react";

import { CountBadge } from "@/components/CountBadge";
import { StatusBadge } from "@/components/StatusBadge";
import { TopicBadge } from "@/components/TopicBadge";
import { WaitingBadge } from "@/components/WaitingBadge";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Skeleton } from "@/components/ui/skeleton";
import type { Ticket } from "@/lib/api";
import { useTicketCounters } from "@/lib/counters";
import { initials, timeAgo } from "@/lib/format";

export function TicketList({
  tickets,
  loading,
  onOpen,
  emptyLabel = "Тикетов нет",
  borderColor,
}: {
  tickets: Ticket[] | undefined;
  loading: boolean;
  onOpen: (id: number) => void;
  emptyLabel?: string;
  borderColor?: (t: Ticket) => string | undefined;
}) {
  // Shared poll with the rest of the badges — no extra request per list.
  const { data: counters } = useTicketCounters();
  const unread = counters?.unread_by_ticket;
  if (loading && !tickets) {
    return (
      <div className="space-y-2">
        {Array.from({ length: 4 }).map((_, i) => (
          <Skeleton key={i} className="h-[62px] w-full rounded-xl" />
        ))}
      </div>
    );
  }

  if (!tickets?.length) {
    return (
      <div className="flex flex-col items-center gap-2 rounded-xl border border-dashed py-16 text-center text-muted-foreground">
        <MessageSquare className="h-6 w-6 opacity-60" />
        <p className="text-sm">{emptyLabel}</p>
      </div>
    );
  }

  return (
    <div className="space-y-2">
      <AnimatePresence initial={false}>
        {tickets.map((t) => (
          <motion.button
            key={t.id}
            layout
            initial={{ opacity: 0, y: -8, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, scale: 0.97, transition: { duration: 0.15 } }}
            transition={{ duration: 0.25, ease: [0.2, 0.6, 0.2, 1] }}
            onClick={() => onOpen(t.id)}
            style={borderColor ? { borderColor: borderColor(t), borderLeftWidth: 3 } : undefined}
            className="flex w-full flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border bg-card p-3 text-left transition-colors hover:bg-accent/40 sm:flex-nowrap [&:not([style])]:hover:border-primary/40"
          >
            <Avatar>
              <AvatarFallback>{initials(t.display_name)}</AvatarFallback>
            </Avatar>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="truncate font-medium tabular-nums">
                  {t.ticket_code || `#${t.id}`}
                </span>
                {t.is_registered === null ? null : t.is_registered ? (
                  <BadgeCheck className="h-4 w-4 shrink-0 text-success" aria-label="Зарегистрирован" />
                ) : (
                  <UserRound className="h-4 w-4 shrink-0 text-muted-foreground/50" aria-label="Гость" />
                )}
                <span className="shrink-0 text-xs text-muted-foreground">
                  {t.external_username ? `@${t.external_username}` : t.platform}
                </span>
              </div>
              <div className="flex items-center gap-1.5">
                {/* Тема от ИИ, цвет — по приоритету, который из неё следует. */}
                <TopicBadge topic={t.topic} priority={t.priority} />
                <p className="truncate text-sm text-muted-foreground">
                  {/* «Вы» — чтобы отвеченное не читалось как заданный вопрос. */}
                  {t.last_direction === "out" && <span className="text-foreground/70">Вы: </span>}
                  {t.last_text || t.first_text || "—"}
                </p>
              </div>
            </div>
            <div className="flex w-full shrink-0 items-center justify-between gap-1.5 sm:w-auto sm:flex-col sm:items-end">
              <div className="flex items-center gap-1.5">
                {/* Unseen messages in a ticket I am working on. */}
                <CountBadge count={unread?.[String(t.id)]?.unread} label="новых сообщений" />
                {/* Затянувшееся ожидание — видно прямо в списке, без открытия. */}
                <WaitingBadge waitingFor={t.waiting_for} since={t.waiting_since_utc} compact />
                <StatusBadge status={t.status} carriedOver={!!t.carried_over_at_utc && !t.assigned_cm_id} />
              </div>
              <span className="text-xs text-muted-foreground">{timeAgo(t.last_activity_at_utc)}</span>
            </div>
          </motion.button>
        ))}
      </AnimatePresence>
    </div>
  );
}
