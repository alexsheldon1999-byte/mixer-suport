import { Badge } from "@/components/ui/badge";
import type { TicketStatus } from "@/lib/api";

const STATUS: Record<TicketStatus, { label: string; variant: "warning" | "default" | "secondary" }> = {
  open: { label: "Новый", variant: "warning" },
  in_progress: { label: "В работе", variant: "default" },
  answered: { label: "В работе", variant: "default" },
  closed: { label: "Закрыт", variant: "secondary" },
  unauthorized: { label: "Без авторизации", variant: "secondary" },
};

/** Статус обращения. Не путать с `VerificationBadge` — тот про верификацию. */
export function StatusBadge({ status, carriedOver = false }: {
  status: TicketStatus;
  carriedOver?: boolean;
}) {
  if (carriedOver && status !== "closed") {
    return (
      <Badge variant="destructive" title="Тикет вели на прошлой смене и вернули в общий пул">
        В работе с прошлой смены
      </Badge>
    );
  }
  const { label, variant } = STATUS[status];
  return <Badge variant={variant}>{label}</Badge>;
}
