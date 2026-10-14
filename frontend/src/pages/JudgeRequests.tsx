import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDownUp, ArrowLeft, Check, Gavel, Hourglass, Loader2, MessageSquareWarning, Paperclip, Send } from "lucide-react";
import { useSearchParams } from "react-router-dom";
import { toast } from "sonner";

import { FormattedText } from "@/components/FormattedText";
import { JudgeRequestBody, dateTime, requestLabel, requestState } from "@/components/JudgeRequests";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import {
  ApiError, acknowledgeRemark, answerJudgeRequest, getJudgeQueue, getJudgeRequest,
  type JudgeQueueView, type JudgeRequestDetail,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { formatDuration } from "@/lib/format";
import { TOURNAMENTS, type TournamentId } from "@/lib/tournaments";
import { cn } from "@/lib/utils";

const VIEWS: { value: JudgeQueueView; label: string }[] = [
  { value: "new", label: "Новые" },
  { value: "open", label: "Ожидают ответа" },
  { value: "answered", label: "Отвеченные" },
  { value: "remarks", label: "С замечаниями" },
  { value: "all", label: "Все" },
];
const ANSWER_MAX = 4000;
const tournamentName = (id: string) => TOURNAMENTS[id as TournamentId] ?? id;
const POLL = { refetchInterval: 15_000, refetchOnWindowFocus: true } as const;

/** «Вопросы от КМ» — судейский контур. Турнир выбирается здесь же: общий
 *  переключатель контура панели к судейской очереди не относится. */
export default function JudgeRequests() {
  const [params, setParams] = useSearchParams();
  const selected = Number(params.get("id")) || null;
  const [view, setView] = useState<JudgeQueueView>("open");
  const [tournament, setTournament] = useState("");
  const [order, setOrder] = useState<"desc" | "asc">("desc");

  const queue = useQuery({
    queryKey: ["judge", "queue", view, tournament, order],
    queryFn: () => getJudgeQueue(view, tournament || null, order),
    ...POLL,
  });
  const select = (id: number | null) => {
    const next = new URLSearchParams(params);
    if (id) next.set("id", String(id));
    else next.delete("id");
    setParams(next, { replace: true });
  };

  return (
    <div className="space-y-4">
      <div>
        <h1 className="flex items-center gap-2 text-xl font-semibold tracking-tight">
          <Gavel className="h-5 w-5" /> Вопросы от КМ
        </h1>
        <p className="text-sm text-muted-foreground">
          Внутренние вопросы поддержки. Ответ уходит менеджеру, а не игроку.
        </p>
      </div>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,380px),1fr]">
        <div className={cn("space-y-3", selected && "hidden lg:block")}>
          <Tabs value={view} onValueChange={(v) => setView(v as JudgeQueueView)}>
            <TabsList className="h-auto flex-wrap">
              {VIEWS.map((v) => (
                <TabsTrigger key={v.value} value={v.value} className="text-xs">{v.label}</TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
          <div className="flex flex-wrap gap-2">
            <select
              value={tournament}
              onChange={(e) => setTournament(e.target.value)}
              className="h-8 rounded-md border bg-background px-2 text-sm"
              aria-label="Турнир"
            >
              <option value="">Все турниры</option>
              {Object.entries(TOURNAMENTS).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
            </select>
            <Button size="sm" variant="ghost" className="h-8" onClick={() => setOrder(order === "desc" ? "asc" : "desc")}>
              <ArrowDownUp /> {order === "desc" ? "Сначала новые" : "Сначала старые"}
            </Button>
          </div>

          {queue.isLoading ? (
            <div className="space-y-2">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-20 w-full" />)}</div>
          ) : queue.isError ? (
            <p className="text-sm text-destructive">Не удалось загрузить вопросы.</p>
          ) : !queue.data?.requests.length ? (
            <div className="rounded-xl border border-dashed py-12 text-center text-sm text-muted-foreground">
              Вопросов нет
            </div>
          ) : (
            <ul className="space-y-2">
              {queue.data.requests.map((r) => {
                const state = requestState(r);
                return (
                  <li key={r.id}>
                    <button
                      onClick={() => select(r.id)}
                      className={cn(
                        "w-full rounded-xl border bg-card p-3 text-left transition-colors hover:border-primary/40",
                        selected === r.id && "border-primary",
                      )}
                    >
                      <div className="flex flex-wrap items-center gap-2 text-xs">
                        <span className="font-mono font-medium">{r.ticket_code ?? `#${r.ticket_id}`}</span>
                        <span className="text-muted-foreground">{requestLabel(r)}</span>
                        <Badge variant="outline">{tournamentName(r.tournament)}</Badge>
                        <Badge variant={state.variant}>{state.label}</Badge>
                        {/* «Новое» — персонально для этого судьи. */}
                        {!!r.is_new && <Badge variant="default">новое</Badge>}
                        {!!r.remarks_new && (
                          <Badge variant="destructive"><MessageSquareWarning className="h-3 w-3" /> замечание</Badge>
                        )}
                      </div>
                      <p className="mt-1 line-clamp-2 text-sm">{r.question_text}</p>
                      <p className="mt-1 flex items-center gap-2 text-xs text-muted-foreground">
                        {r.cm_name ?? "КМ"} · {dateTime(r.created_at_utc)}
                        <span className="inline-flex items-center gap-1 tabular-nums">
                          <Hourglass className="h-3 w-3" /> {formatDuration(r.waited_seconds)}
                        </span>
                      </p>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <div className={cn(!selected && "hidden lg:block")}>
          {selected ? (
            <RequestDetail id={selected} onBack={() => select(null)} />
          ) : (
            <div className="rounded-xl border border-dashed py-24 text-center text-sm text-muted-foreground">
              Выберите вопрос слева
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function RequestDetail({ id, onBack }: { id: number; onBack: () => void }) {
  const { user } = useAuth();
  const qc = useQueryClient();
  const isJudge = user?.role === "judge";
  const detail = useQuery({ queryKey: ["judge", "detail", id], queryFn: () => getJudgeRequest(id), ...POLL });
  const [text, setText] = useState("");
  useEffect(() => setText(""), [id]);

  const refresh = () => qc.invalidateQueries({ queryKey: ["judge"] });
  const answer = useMutation({
    mutationFn: () => answerJudgeRequest(id, text.trim()),
    onSuccess: () => {
      toast.success("Ответ отправлен менеджеру");
      setText("");
      refresh();
    },
    onError: (e) => {
      toast.error(e instanceof ApiError ? e.message : "Не удалось отправить ответ");
      refresh();
    },
  });
  const ack = useMutation({
    mutationFn: acknowledgeRemark,
    onSuccess: refresh,
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось отметить"),
  });

  if (detail.isLoading) return <Skeleton className="h-96 w-full" />;
  if (detail.isError || !detail.data) return <p className="text-sm text-destructive">Не удалось открыть вопрос.</p>;
  const { request, thread, ticket } = detail.data as JudgeRequestDetail;

  return (
    <div className="space-y-4">
      <Button variant="ghost" size="sm" className="-ml-2 lg:hidden" onClick={onBack}>
        <ArrowLeft /> К списку
      </Button>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="flex flex-wrap items-center gap-2 text-base">
            <Gavel className="h-4 w-4" /> Вопрос по тикету {request.ticket_code ?? `#${request.ticket_id}`}
            <Badge variant="outline">{tournamentName(request.tournament)}</Badge>
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          {thread.map((r) => (
            <div key={r.id} className={cn("rounded-lg border p-3", r.id === request.id && "border-primary/50")}>
              <JudgeRequestBody request={r} thread={thread} />
              {isJudge && r.remarks.filter((m) => m.status === "new").map((m) => {
                // Сервер проверяет это сам; здесь — чтобы не показывать кнопку
                // тому, кому она всё равно ответит отказом.
                const allowed = r.answer?.judge_id === user?.user_id
                  || m.delegate_judge_id === user?.user_id
                  || r.answer?.judge_active === 0 || r.answer?.judge_active === false;
                return allowed ? (
                  <Button key={m.id} size="sm" variant="outline" className="mt-2 h-7"
                    disabled={ack.isPending} onClick={() => ack.mutate(m.id)}>
                    <Check className="h-3.5 w-3.5" /> Замечание прочитано
                  </Button>
                ) : (
                  <p key={m.id} className="mt-2 text-xs text-muted-foreground">
                    Замечание адресовано автору ответа ({r.answer?.judge_name ?? "судья"}).
                  </p>
                );
              })}
            </div>
          ))}

          {isJudge && request.status === "open" && (
            <div className="space-y-2">
              <Textarea
                rows={5}
                maxLength={ANSWER_MAX}
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder="Решение судей — его увидит менеджер, не игрок"
              />
              <div className="flex items-center justify-between">
                <span className="text-xs text-muted-foreground tabular-nums">{text.length}/{ANSWER_MAX}</span>
                <Button disabled={!text.trim() || answer.isPending} onClick={() => answer.mutate()}>
                  {answer.isPending ? <Loader2 className="animate-spin" /> : <Send />} Ответить
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-base">История обращения</CardTitle>
          <p className="text-xs text-muted-foreground">Только просмотр. Вложения — без файлов.</p>
        </CardHeader>
        <CardContent>
          {!ticket ? (
            <p className="text-sm text-muted-foreground">
              Обращение удалено по сроку хранения — история вопроса сохранена выше.
            </p>
          ) : (
            <div className="space-y-2">
              <p className="text-xs text-muted-foreground">
                {ticket.display_name ?? "Игрок"}{ticket.external_username ? ` · @${ticket.external_username}` : ""}
                {" "}· создано {dateTime(ticket.created_at_utc)}
              </p>
              <div className="max-h-[50vh] space-y-2 overflow-y-auto rounded-lg bg-muted/30 p-3">
                {ticket.messages.map((m) => (
                  <div key={m.id} className={cn("flex", m.direction === "out" ? "justify-end" : "justify-start")}>
                    <div className={cn(
                      "max-w-[85%] rounded-lg px-3 py-2 text-sm",
                      m.direction === "out" ? "bg-primary/10" : "bg-background border",
                    )}>
                      {m.text && (m.direction === "out" && m.author_type === "cm"
                        // Ответы КМ хранятся уже очищенным HTML — как в карточке тикета.
                        ? <FormattedText html={m.text} />
                        : <span className="whitespace-pre-wrap break-words">{m.text}</span>)}
                      {m.attachments.map((a, i) => (
                        <p key={i} className="flex items-center gap-1 text-xs text-muted-foreground">
                          <Paperclip className="h-3 w-3" /> {a.file_name ?? a.type}
                        </p>
                      ))}
                      <p className="mt-1 text-[10px] text-muted-foreground">{dateTime(m.created_at_utc)}</p>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
