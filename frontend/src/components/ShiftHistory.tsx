import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronRight, Clock3 } from "lucide-react";

import { ShiftReportCard } from "@/components/ShiftReportCard";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { getShiftHistory, type CmShift } from "@/lib/api";
import { formatDuration } from "@/lib/format";

function period(shift: CmShift) {
  const opts = { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" } as const;
  const from = new Date(shift.opened_at_utc).toLocaleString("ru-RU", opts);
  const to = shift.closed_at_utc
    ? new Date(shift.closed_at_utc).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })
    : "—";
  return `${from} — ${to}`;
}

/** Закрытые смены с отчётами.
 *
 *  Отчёт хранится в самой смене, а не пересчитывается: тикеты вычищаются
 *  политикой хранения, и через месяц пересчитать уже нечего. */
export function ShiftHistory({ cmId }: { cmId?: number }) {
  const [open, setOpen] = useState<CmShift | null>(null);
  const { data, isLoading } = useQuery({
    queryKey: ["shift-history", cmId ?? "me"],
    queryFn: () => getShiftHistory(cmId),
  });

  return (
    <>
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Смены</CardTitle>
        </CardHeader>
        <CardContent>
          {isLoading ? (
            <Skeleton className="h-24 w-full" />
          ) : data?.shifts.length ? (
            <div className="space-y-1.5">
              {data.shifts.map((shift) => (
                <button
                  key={shift.id}
                  onClick={() => setOpen(shift)}
                  className="flex w-full items-center gap-3 rounded-lg border px-3 py-2 text-left transition-colors hover:border-primary/40 hover:bg-accent/40"
                >
                  <Clock3 className="h-4 w-4 shrink-0 text-muted-foreground" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-medium">{period(shift)}</span>
                    <span className="text-xs text-muted-foreground">
                      закрыто {shift.report?.closed ?? 0} · взято {shift.report?.claimed ?? 0} ·{" "}
                      {formatDuration(shift.report?.duration_seconds ?? null) || "—"}
                    </span>
                  </span>
                  {/* Смену закрыла система — человек ушёл, не сдав её. */}
                  {shift.auto_closed && <Badge variant="secondary">автозакрытие</Badge>}
                  <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground" />
                </button>
              ))}
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">Закрытых смен пока нет.</p>
          )}
        </CardContent>
      </Card>

      <Dialog open={open !== null} onOpenChange={(v) => !v && setOpen(null)}>
        <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>
              Смена {open?.display_name ? `· ${open.display_name}` : ""}
            </DialogTitle>
          </DialogHeader>
          {open?.report && <ShiftReportCard report={open.report} cmName={open.display_name} />}
        </DialogContent>
      </Dialog>
    </>
  );
}
