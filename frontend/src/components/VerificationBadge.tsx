import {
  Archive, ShieldAlert, ShieldCheck, ShieldQuestion, TriangleAlert, Unlink,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { KycPlayerStatus } from "@/lib/api";
import { cn } from "@/lib/utils";

/** Статус верификации одним значком. Не путать со `StatusBadge` — тот про
 *  статус обращения в поддержку.
 *
 *  Общий на всю панель намеренно. Раньше подпись рисовали в трёх местах, и две
 *  копии смотрели не на статус, а на признак «из архива»: всё живое они
 *  подписывали «Проверен», включая незавершённые проверки. Человек видел себя
 *  проверенным в одном списке и «в проверке» в другом — и шёл спрашивать, кому
 *  из двух верить. */
export const VERIFICATION = {
  verified: { label: "Проверен", icon: ShieldCheck, className: "bg-emerald-600 hover:bg-emerald-600" },
  rejected: { label: "Отказ", icon: ShieldAlert, variant: "destructive" as const },
  pending: { label: "В проверке", icon: ShieldQuestion, variant: "secondary" as const },
  unlinked: { label: "Нет связки", icon: Unlink, variant: "outline" as const },
  // Отдельно от «нет связки»: там заявку ждут, здесь идут править данные.
  invalid_steam: { label: "Неверный Steam ID", icon: TriangleAlert, variant: "outline" as const,
                   className: "border-amber-500/60 text-amber-700 dark:text-amber-400" },
  // Проверка есть, но в выгрузке прежней платформы. Не зелёный намеренно:
  // это снимок на дату переезда, и выдавать его за свежую проверку нельзя.
  archive: { label: "Проверен ранее", icon: Archive, variant: "outline" as const,
             className: "border-sky-500/60 text-sky-700 dark:text-sky-400" },
};

export function VerificationBadge({ status, className }: {
  status: KycPlayerStatus;
  className?: string;
}) {
  const spec = VERIFICATION[status];
  // Неизвестный статус лучше показать как есть, чем промолчать: молчание
  // выглядит как «всё хорошо», а это может быть и отказ.
  if (!spec) return <Badge variant="outline" className={className}>{status}</Badge>;
  const Icon = spec.icon;
  return (
    <Badge
      variant={"variant" in spec ? spec.variant : undefined}
      className={cn("gap-1 whitespace-nowrap", "className" in spec ? spec.className : undefined, className)}
    >
      <Icon className="h-3.5 w-3.5" />
      {spec.label}
    </Badge>
  );
}
