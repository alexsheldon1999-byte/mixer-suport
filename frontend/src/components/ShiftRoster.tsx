import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Eye, LogIn, LogOut, Loader2 } from "lucide-react";
import { toast } from "sonner";

import { ShiftReportCard } from "@/components/ShiftReportCard";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import {
  ApiError, closeShift, getShiftRoster, openShift, type ShiftReport, type ShiftSlots,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { formatDuration, initials } from "@/lib/format";

/** Состав смены и кнопка заступления — в углу панели.
 *
 *  Видно всем: менеджеру важно знать, один ли он тянет очередь, супервайзеру —
 *  сколько людей на линии прямо сейчас.
 *
 *  ponytail: состав опрашивается раз в 30 секунд. Смены меняются реже, чем раз
 *  в час, живая подписка тут была бы дороже пользы. */
export function ShiftRoster() {
  const { user, refresh } = useAuth();
  const qc = useQueryClient();
  const [report, setReport] = useState<ShiftReport | null>(null);
  // Открытие и закрытие смены подтверждаются: обе кнопки живут в углу, рядом
  // с навигацией, и промах по ним стоит либо чужого слота, либо оборванной
  // смены посреди разговора с игроком.
  const [confirm, setConfirm] = useState<"open" | "close" | null>(null);

  const { data } = useQuery({
    queryKey: ["shift-roster"],
    queryFn: getShiftRoster,
    refetchInterval: 30_000,
  });

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["shift-roster"] });
    qc.invalidateQueries({ queryKey: ["my-stats"] });
    refresh(); // роль наблюдателя живёт в сессии — обновляем её
  };

  const open = useMutation({
    mutationFn: openShift,
    onSuccess: () => {
      toast.success("Смена открыта");
      setConfirm(null);
      invalidate();
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось открыть смену"),
  });

  const close = useMutation({
    mutationFn: closeShift,
    onSuccess: (res) => {
      // Отчёт показываем сразу: закрыл смену — увидел, чем она кончилась.
      setConfirm(null);
      setReport(res.shift.report);
      invalidate();
    },
    onError: (e) =>
      toast.error(e instanceof ApiError ? e.message : "Не удалось закрыть смену", {
        // Смена могла закрыться, а ответ — не дойти: сервер своё дело
        // сделал, отчёт сохранён. Раньше человек оставался с исчезающей
        // плашкой и без цифр, хотя они лежали в базе.
        description: "Если смена всё же закрылась, отчёт остался в разделе «Мои смены».",
        duration: 10000,
      }),
  });

  if (!data || !user) return null;
  const { on_shift: onShift, slots, my_shift: mine } = data;
  const isCm = user.role === "cm";
  const busy = open.isPending || close.isPending;

  return (
    <>
      <div className="pointer-events-none fixed bottom-[calc(4.5rem+env(safe-area-inset-bottom))] left-3 z-20 lg:bottom-4 lg:left-4">
        <div className="pointer-events-auto flex items-center gap-2 rounded-full border bg-background/90 py-1.5 pl-2 pr-2 shadow-sm backdrop-blur">
          {onShift.length === 0 ? (
            <span className="px-1.5 text-xs text-muted-foreground">На смене никого</span>
          ) : (
            <>
              {/* Значки внахлёст: состав смены — один объект, а не список. */}
              <div className="flex -space-x-2">
                {onShift.slice(0, 5).map((cm) => (
                  <Avatar
                    key={cm.cm_id}
                    className="h-7 w-7 border-2 border-background"
                    title={`${cm.display_name || cm.username} — на смене с ${new Date(cm.opened_at_utc).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })}`}
                  >
                    <AvatarFallback className="text-[10px]">
                      {initials(cm.display_name || cm.username)}
                    </AvatarFallback>
                  </Avatar>
                ))}
                {onShift.length > 5 && (
                  <span className="flex h-7 w-7 items-center justify-center rounded-full border-2 border-background bg-muted text-[10px] font-medium">
                    +{onShift.length - 5}
                  </span>
                )}
              </div>
              <span className="text-xs tabular-nums text-muted-foreground">
                на смене{slots.total ? ` ${slots.taken}/${slots.total}` : ""}
              </span>
            </>
          )}

          {isCm && (
            mine ? (
              <Button
                size="sm"
                variant="ghost"
                className="h-8 gap-1.5 rounded-full px-2.5 text-xs"
                onClick={() => setConfirm("close")}
                disabled={busy}
              >
                {close.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <LogOut className="h-3.5 w-3.5" />}
                Закрыть смену
              </Button>
            ) : (
              <Button
                size="sm"
                className="h-8 gap-1.5 rounded-full px-2.5 text-xs"
                onClick={() => setConfirm("open")}
                disabled={busy}
              >
                {open.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <LogIn className="h-3.5 w-3.5" />}
                Открыть смену
              </Button>
            )
          )}

          {isCm && !mine && (
            <span
              className="flex items-center gap-1 rounded-full bg-muted px-2 py-0.5 text-[11px] font-medium text-muted-foreground"
              title="Смена не открыта — обращения доступны только для просмотра"
            >
              <Eye className="h-3 w-3" />
              просмотр
            </span>
          )}
        </div>
      </div>

      <ShiftConfirmDialog
        action={confirm}
        slots={slots}
        openedAt={mine?.opened_at_utc}
        inWork={data.my_open_tickets}
        busy={busy}
        onCancel={() => setConfirm(null)}
        onConfirm={() => (confirm === "open" ? open.mutate() : close.mutate())}
      />

      <Dialog open={report !== null} onOpenChange={(v) => !v && setReport(null)}>
        <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>Смена закрыта</DialogTitle>
          </DialogHeader>
          {report && <ShiftReportCard report={report} cmName={user.display_name} />}
          <p className="text-xs text-muted-foreground">
            Отчёт сохранён — его можно открыть снова в разделе «Мои смены».
          </p>
        </DialogContent>
      </Dialog>
    </>
  );
}


/** Подтверждение заступления и сдачи смены.
 *
 *  Не просто «вы уверены»: показываем то, что человек иначе узнал бы уже
 *  постфактум — свободные слоты при открытии и незакрытые обращения, которые
 *  уйдут смещику, при закрытии. */
function ShiftConfirmDialog({
  action,
  slots,
  openedAt,
  inWork,
  busy,
  onCancel,
  onConfirm,
}: {
  action: "open" | "close" | null;
  slots: ShiftSlots;
  openedAt?: string;
  inWork: number;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const closing = action === "close";
  // Округляем: formatDuration отдаёт дробные секунды как есть, и вместо
  // «2 минуты» получалось «1.984с».
  const elapsed = openedAt ? Math.round((Date.now() - new Date(openedAt).getTime()) / 1000) : 0;
  return (
    <Dialog open={action !== null} onOpenChange={(v) => !v && onCancel()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{closing ? "Закрыть смену?" : "Открыть смену?"}</DialogTitle>
        </DialogHeader>

        <div className="space-y-2 text-sm text-muted-foreground">
          {closing ? (
            <>
              <p>
                Смена идёт {elapsed < 60 ? "меньше минуты" : formatDuration(elapsed)}. После закрытия
                отвечать на обращения будет нельзя, пока вы не откроете новую.
              </p>
              {inWork > 0 && (
                <p className="rounded-md bg-warning/15 px-3 py-2 text-warning-foreground">
                  У вас {inWork} незакрытых обращений — они попадут в отчёт как передаваемые смещику.
                </p>
              )}
              <p>Сразу после закрытия вы увидите отчёт по смене.</p>
            </>
          ) : (
            <>
              <p>Обращения станут доступны для работы, а вы появитесь в составе смены.</p>
              <p>
                {slots.total
                  ? `Свободных мест: ${slots.free} из ${slots.total}.`
                  : "Ограничения по числу мест нет."}
              </p>
            </>
          )}
        </div>

        <DialogFooter className="gap-2 sm:gap-2">
          <Button variant="ghost" onClick={onCancel} disabled={busy}>
            Отмена
          </Button>
          <Button onClick={onConfirm} disabled={busy}>
            {busy && <Loader2 className="h-4 w-4 animate-spin" />}
            {closing ? "Закрыть смену" : "Открыть смену"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
