import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, Gavel, Hourglass, Loader2, MessageSquareWarning, RotateCcw, XCircle } from "lucide-react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import {
  ApiError, askJudges, cancelJudgeRequest, clarifyJudgeRequest, getTicketJudgeRequests,
  getTicketTimeBreakdown, newIdempotencyKey, type JudgeRequest,
} from "@/lib/api";
import { formatDuration } from "@/lib/format";
import { TOURNAMENTS, type TournamentId } from "@/lib/tournaments";
import { cn } from "@/lib/utils";

export const QUESTION_MAX = 2000;

const tournamentName = (id: string) => TOURNAMENTS[id as TournamentId] ?? id;

/** «Вопрос №2» или «Уточнение №1 к вопросу №2». Разные самостоятельные
 *  вопросы тикета никогда не получают один номер. */
export function requestLabel(request: Pick<JudgeRequest, "question_no" | "clarification_no" | "round">) {
  const number = request.question_no ?? request.round;
  return request.clarification_no
    ? `Уточнение №${request.clarification_no} к вопросу №${number}`
    : `Вопрос №${number}`;
}

export function dateTime(iso: string | null) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("ru-RU", {
    day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
  });
}

/** Состояние судейского вопроса — не статус тикета: тикет живёт своей жизнью. */
export function requestState(request: JudgeRequest, thread: JudgeRequest[] = []) {
  if (request.status === "open") return { label: "Ожидает ответа судьи", variant: "warning" as const };
  if (request.status === "cancelled") return { label: "Отменён", variant: "secondary" as const };
  if (thread.some((r) => r.parent_request_id === request.id)) {
    return { label: "Требуется уточнение", variant: "default" as const };
  }
  if (request.remarks.some((m) => m.status === "new")) return { label: "Есть замечание", variant: "destructive" as const };
  if (request.remarks.length) return { label: "Завершён · с замечаниями", variant: "secondary" as const };
  return { label: "Ответ получен", variant: "success" as const };
}

export function JudgeRequestBody({ request, thread = [] }: { request: JudgeRequest; thread?: JudgeRequest[] }) {
  const state = requestState(request, thread);
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <span className="font-medium text-foreground">{requestLabel(request)}</span>
        <Badge variant={state.variant}>{state.label}</Badge>
        <span>{request.cm_name ?? "КМ"} · {dateTime(request.created_at_utc)}</span>
        <span className="inline-flex items-center gap-1 tabular-nums" title="Время ожидания судьи">
          <Hourglass className="h-3 w-3" /> {formatDuration(request.waited_seconds)}
        </span>
      </div>
      {/* Внутренние тексты — только как текст: React экранирует их сам. */}
      <p className="whitespace-pre-wrap break-words text-sm">{request.question_text}</p>
      {request.answer && (
        <div className="rounded-md border-l-2 border-primary bg-primary/5 px-3 py-2">
          <p className="text-xs text-muted-foreground">
            Ответ судьи · {request.answer.judge_name ?? "судья"} · {dateTime(request.answer.created_at_utc)}
          </p>
          <p className="whitespace-pre-wrap break-words text-sm">{request.answer.answer_text}</p>
        </div>
      )}
      {request.remarks.map((m) => (
        <div key={m.id} className="rounded-md border-l-2 border-destructive/60 bg-destructive/5 px-3 py-2">
          <p className="flex items-center gap-1 text-xs text-muted-foreground">
            <MessageSquareWarning className="h-3 w-3" /> Замечание по ответу · {m.author_display_name ?? "участник группы"}
            {" "}· {dateTime(m.created_at_utc)}
            {m.status === "new" && <Badge variant="destructive" className="ml-1">новое</Badge>}
          </p>
          <p className="whitespace-pre-wrap break-words text-sm">{m.remark_text}</p>
        </div>
      ))}
      {request.status === "cancelled" && request.cancellation_reason && (
        <p className="text-xs text-muted-foreground">Отменён: {request.cancellation_reason}</p>
      )}
    </div>
  );
}

function useTicketJudge(ticketId: number) {
  return useQuery({
    queryKey: ["judge", "ticket", ticketId],
    queryFn: () => getTicketJudgeRequests(ticketId),
    // Ответ судьи приходит в фоне — карточка подтягивает его сама.
    refetchInterval: 15_000,
  });
}

/** Диалог вопроса судьям (или уточнения после ответа). Ключ повтора живёт
 *  столько же, сколько открытая форма: двойной клик и ретрай дают тот же вопрос. */
export function AskJudgesDialog({ open, onOpenChange, ticketId, ticketCode, tournament, parent }: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  ticketId: number;
  ticketCode: string | null;
  tournament: string;
  parent?: JudgeRequest | null;
}) {
  const qc = useQueryClient();
  const [text, setText] = useState("");
  const [idem, setIdem] = useState(newIdempotencyKey);
  const mutation = useMutation({
    mutationFn: () => (parent ? clarifyJudgeRequest(parent.id, text.trim(), idem) : askJudges(ticketId, text.trim(), idem)),
    onSuccess: () => {
      toast.success(parent ? "Уточнение отправлено судьям" : "Вопрос отправлен судьям");
      qc.invalidateQueries({ queryKey: ["judge"] });
      setText("");
      setIdem(newIdempotencyKey());
      onOpenChange(false);
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось отправить вопрос"),
  });
  const trimmed = text.trim();

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{parent ? `Уточнение к вопросу №${parent.question_no ?? parent.round}` : "Задать вопрос судьям"}</DialogTitle>
        </DialogHeader>
        <p className="text-sm text-muted-foreground">
          Тикет <span className="font-medium text-foreground">{ticketCode ?? `#${ticketId}`}</span> ·{" "}
          {tournamentName(tournament)}. Вопрос внутренний — игрок его не увидит. Пока судья не ответит,
          время ожидания фиксируется отдельно.
        </p>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="judge-question">Вопрос</Label>
          <Textarea
            id="judge-question"
            rows={5}
            maxLength={QUESTION_MAX}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="Что нужно решить судьям?"
          />
          <span className="text-right text-xs text-muted-foreground tabular-nums">{text.length}/{QUESTION_MAX}</span>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Отмена</Button>
          <Button disabled={!trimmed || mutation.isPending} onClick={() => mutation.mutate()}>
            {mutation.isPending ? <Loader2 className="animate-spin" /> : <Gavel />}
            Отправить судьям
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** Кнопка в ряду действий карточки. Сама решает, доступна ли: функция включена,
 *  открытого вопроса нет, а первичный ответ игроку уже дан. */
export function AskJudgesButton({ ticketId, ticketCode, tournament, firstResponded }: {
  ticketId: number; ticketCode: string | null; tournament: string; firstResponded: boolean;
}) {
  const { data } = useTicketJudge(ticketId);
  const [open, setOpen] = useState(false);
  if (!data?.enabled) return null;
  const pending = data.requests.some((r) => r.status === "open");
  const hint = pending
    ? "Уже ждём ответа судей"
    : !firstResponded ? "Сначала ответьте игроку — вопрос судьям не заменяет первичную реакцию" : undefined;
  return (
    <>
      <Button variant="ghost" size="sm" onClick={() => setOpen(true)} disabled={!!hint} title={hint}>
        <Gavel className="h-4 w-4" /> Задать вопрос судьям
      </Button>
      <AskJudgesDialog open={open} onOpenChange={setOpen} ticketId={ticketId} ticketCode={ticketCode} tournament={tournament} />
    </>
  );
}

/** История взаимодействия с судьями внутри карточки тикета. */
export function TicketJudgePanel({ ticketId, ticketCode, tournament, canAct }: {
  ticketId: number; ticketCode: string | null; tournament: string; canAct: boolean;
}) {
  const qc = useQueryClient();
  const { data } = useTicketJudge(ticketId);
  const timing = useQuery({
    queryKey: ["judge", "time", ticketId],
    queryFn: () => getTicketTimeBreakdown(ticketId),
    enabled: !!data?.requests.length,
    refetchInterval: 30_000,
  });
  const [expanded, setExpanded] = useState(true);
  const [cancelling, setCancelling] = useState<JudgeRequest | null>(null);
  const [reason, setReason] = useState("");
  const [clarifyFor, setClarifyFor] = useState<JudgeRequest | null>(null);

  const cancel = useMutation({
    mutationFn: () => cancelJudgeRequest(cancelling!.id, reason.trim()),
    onSuccess: () => {
      toast.success("Вопрос отменён, ожидание судьи остановлено");
      qc.invalidateQueries({ queryKey: ["judge"] });
      setCancelling(null);
      setReason("");
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось отменить"),
  });

  const requests = data?.requests ?? [];
  if (!requests.length) return null;
  const open = requests.find((r) => r.status === "open");
  const lastAnswered = [...requests].reverse().find((r) => r.status === "answered");

  return (
    <div className="border-b bg-amber-500/5">
      <button
        onClick={() => setExpanded(!expanded)}
        className="flex w-full items-center gap-2 px-4 py-2 text-left text-xs font-medium"
      >
        <Gavel className="h-3.5 w-3.5 text-amber-600" />
        Вопросы судьям · {requests.length}
        {open && <Badge variant="warning">Ожидаем судью · {formatDuration(open.waited_seconds)}</Badge>}
        {timing.data && (
          <span className="text-muted-foreground tabular-nums">
            · ожидание судей всего {formatDuration(timing.data.judge_wait_seconds)}
          </span>
        )}
        <ChevronDown className={cn("ml-auto h-3.5 w-3.5 transition-transform", expanded && "rotate-180")} />
      </button>
      {expanded && (
        <div className="max-h-[40vh] space-y-3 overflow-y-auto px-4 pb-3">
          {requests.map((r) => (
            <div key={r.id} className="rounded-lg border bg-background p-3">
              <JudgeRequestBody request={r} thread={requests} />
              {canAct && r.status === "open" && (
                <Button variant="ghost" size="sm" className="mt-2 h-7 text-muted-foreground" onClick={() => setCancelling(r)}>
                  <XCircle className="h-3.5 w-3.5" /> Отменить вопрос
                </Button>
              )}
              {canAct && !open && lastAnswered?.id === r.id && data?.enabled && (
                <Button variant="ghost" size="sm" className="mt-2 h-7" onClick={() => setClarifyFor(r)}>
                  <RotateCcw className="h-3.5 w-3.5" /> Уточнить у судей
                </Button>
              )}
            </div>
          ))}
        </div>
      )}

      <Dialog open={cancelling !== null} onOpenChange={(v) => { if (!v) { setCancelling(null); setReason(""); } }}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Отменить вопрос судьям?</DialogTitle>
          </DialogHeader>
          <p className="text-sm text-muted-foreground">
            Ожидание судьи остановится сейчас. Вопрос и причина останутся в истории, судьи увидят отмену.
          </p>
          <Textarea value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} placeholder="Причина (обязательно)" />
          <DialogFooter>
            <Button variant="outline" onClick={() => setCancelling(null)}>Назад</Button>
            <Button variant="destructive" disabled={reason.trim().length < 3 || cancel.isPending} onClick={() => cancel.mutate()}>
              {cancel.isPending && <Loader2 className="animate-spin" />} Отменить вопрос
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {clarifyFor && (
        <AskJudgesDialog
          open
          onOpenChange={(v) => !v && setClarifyFor(null)}
          ticketId={ticketId}
          ticketCode={ticketCode}
          tournament={tournament}
          parent={clarifyFor}
        />
      )}
    </div>
  );
}
