import { Hourglass, MessageCircleWarning } from "lucide-react";

import { timeAgo } from "@/lib/format";
import { cn } from "@/lib/utils";

const KINDS = {
  // Ждём игрока — обращение просто висит, это не срочно, но и не забыто.
  user: {
    icon: Hourglass,
    label: "Ждём игрока",
    tone: "bg-muted text-muted-foreground",
    hint: "Игрок не отвечает больше часа",
  },
  // Ждут нас — это уже нарушение обещанного времени ответа.
  cm: {
    icon: MessageCircleWarning,
    label: "Ждёт ответа",
    tone: "bg-warning/20 text-warning-foreground",
    hint: "Игрок ждёт ответа больше 15 минут",
  },
};

/** Значок затянувшегося ожидания на карточке обращения.
 *
 *  Два состояния намеренно выглядят по-разному: «ждёт ответа» — про долг
 *  менеджера и подсвечено, «ждём игрока» — нейтральное напоминание. */
export function WaitingBadge({
  waitingFor,
  since,
  compact = false,
  className,
}: {
  waitingFor?: "user" | "cm" | null;
  since?: string | null;
  compact?: boolean;
  className?: string;
}) {
  if (!waitingFor) return null;
  const kind = KINDS[waitingFor];
  const Icon = kind.icon;
  const elapsed = since ? timeAgo(since) : "";

  return (
    <span
      title={`${kind.hint}${elapsed ? ` · ${elapsed}` : ""}`}
      className={cn(
        "inline-flex shrink-0 items-center gap-1 rounded-full px-1.5 py-0.5 text-[10px] font-medium",
        kind.tone,
        className,
      )}
    >
      <Icon className="h-3 w-3" />
      {!compact && kind.label}
    </span>
  );
}
