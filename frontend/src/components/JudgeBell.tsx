import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, Gavel, MessageSquareWarning } from "lucide-react";
import { useNavigate } from "react-router-dom";

import { TicketDialog } from "@/components/TicketDialog";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { getJudgeNotifications, readJudgeNotification, type JudgeNotification } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { timeAgo } from "@/lib/format";

const KIND_LABEL: Record<JudgeNotification["kind"], string> = {
  question: "Новый вопрос судьям",
  clarify: "Уточнение от КМ",
  answer: "Ответ судьи",
  remark: "Замечание по ответу",
  cancelled: "Вопрос отменён",
  overdue: "Вопрос ждёт слишком долго",
};

/** Уведомления о вопросах судьям — в шапке у КМ, судьи и супервайзера.
 *  Хранятся в базе: офлайн они не теряются, а исчезают, только когда их
 *  открыли. Опрос раз в 20 секунд — брокер ради этого не нужен. */
export function JudgeBell() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [ticketId, setTicketId] = useState<number | null>(null);
  const { data } = useQuery({
    queryKey: ["judge", "notifications"],
    queryFn: getJudgeNotifications,
    refetchInterval: 20_000,
    refetchOnWindowFocus: true,
  });
  if (!data) return null;

  const open = async (n: JudgeNotification) => {
    try {
      await readJudgeNotification(n.id);
    } finally {
      qc.invalidateQueries({ queryKey: ["judge"] });
    }
    if (user?.role === "cm" && n.ticket_id) setTicketId(n.ticket_id);
    else navigate(`/judge-requests?id=${n.judge_request_id}`);
  };

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="icon" className="relative h-9 w-9" aria-label="Уведомления по вопросам судьям">
            <Bell className="h-4 w-4" />
            {data.unread > 0 && (
              <span className="absolute -right-0.5 -top-0.5 grid h-4 min-w-4 place-items-center rounded-full bg-destructive px-1 text-[10px] font-semibold text-destructive-foreground tabular-nums">
                {data.unread > 99 ? "99+" : data.unread}
              </span>
            )}
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-80">
          <DropdownMenuLabel>Вопросы судьям</DropdownMenuLabel>
          <DropdownMenuSeparator />
          {data.notifications.length === 0 ? (
            <p className="px-2 py-4 text-center text-sm text-muted-foreground">Нового нет</p>
          ) : (
            data.notifications.slice(0, 15).map((n) => (
              <DropdownMenuItem key={n.id} onClick={() => open(n)} className="flex-col items-start gap-0.5">
                <span className="flex items-center gap-1.5 text-sm font-medium">
                  {n.kind === "remark" ? <MessageSquareWarning className="h-3.5 w-3.5 text-destructive" /> : <Gavel className="h-3.5 w-3.5" />}
                  {KIND_LABEL[n.kind]} · {n.ticket_code ?? `#${n.ticket_id}`}
                </span>
                <span className="line-clamp-1 text-xs text-muted-foreground">{n.question_text}</span>
                <span className="text-[10px] text-muted-foreground">{timeAgo(n.created_at_utc)}</span>
              </DropdownMenuItem>
            ))
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      {/* КМ открывает ответ прямо в карточке тикета. */}
      <TicketDialog ticketId={ticketId} open={ticketId !== null} onOpenChange={(v) => !v && setTicketId(null)} />
    </>
  );
}
