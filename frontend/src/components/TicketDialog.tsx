import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertTriangle,
  ArrowLeft,
  BadgeCheck,
  Bot,
  ChevronDown,
  FileText,
  History,
  ImageIcon,
  Loader2,
  Paperclip,
  Send,
  Tag,
  Trash2,
  UserRound,
} from "lucide-react";
import { toast } from "sonner";

import { FormattedText } from "@/components/FormattedText";
import { AskJudgesButton, TicketJudgePanel } from "@/components/JudgeRequests";
import { MediaAttachment } from "@/components/MediaAttachment";
import { RichEditor } from "@/components/RichEditor";
import { AiThinking, SuggestionCard } from "@/components/SuggestionCard";
import { contentWithoutImage } from "@/components/ScriptContent";
import { StatusBadge } from "@/components/StatusBadge";
import { WaitingBadge } from "@/components/WaitingBadge";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  ApiError,
  claimTicket,
  closeTicket,
  deleteTicketMessage,
  discardTicket,
  getTicket,
  listScripts,
  releaseTicket,
  replyMedia,
  replyScript,
  replyTicket,
  type TicketHistoryItem,
  type TicketMessage,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { TICKET_CATEGORIES, categoryOptionLabel } from "@/lib/categories";
import { sourceLabel } from "@/lib/sources";
import { durationSeconds, formatDuration, initials, timeAgo, timeOfDay } from "@/lib/format";
import { slaColor, slaLabel } from "@/lib/sla";
import { cn } from "@/lib/utils";

function Bubble({ message, onDelete }: { message: TicketMessage; onDelete?: () => void }) {
  // Удалённый ответ не исчезает из переписки: менеджеру важно видеть, что здесь
  // что-то было и это убрали. У пользователя сообщения уже нет.
  if (message.deleted_at_utc) {
    return (
      <div className="flex justify-end">
        <div className="rounded-2xl border border-dashed px-3.5 py-2 text-xs italic text-muted-foreground">
          Сообщение удалено
        </div>
      </div>
    );
  }
  if (message.author_type === "system") {
    return (
      <div className="flex justify-center py-1">
        <div className="rounded-full bg-muted px-3 py-1 text-center text-xs text-muted-foreground">
          {message.text}
        </div>
      </div>
    );
  }
  const outbound = message.direction === "out";
  const byAi = message.author_type === "ai";
  const hasMedia = message.attachments.length > 0;
  return (
    <div className={cn("flex", outbound ? "justify-end" : "justify-start")}>
      <div
        className={cn(
          "max-w-[80%] space-y-2 rounded-2xl px-3.5 py-2 text-sm",
          outbound
            ? byAi
              // Ответ бота отличается от ответа человека — иначе не понять, кто говорил.
              ? "rounded-br-sm border border-primary/40 bg-primary/10 text-foreground"
              : "rounded-br-sm bg-primary text-primary-foreground"
            : "rounded-bl-sm bg-secondary text-secondary-foreground",
        )}
      >
        {/* Outbound (CM) text is Telegram-HTML; inbound user text stays plain. */}
        {message.text &&
          (outbound ? (
            <FormattedText html={message.text} className="block" />
          ) : (
            <p className="whitespace-pre-wrap break-words">{message.text}</p>
          ))}
        {hasMedia &&
          message.attachments.map((att, i) => <MediaAttachment key={i} att={att} outbound={outbound} />)}
        {!message.text && !hasMedia && <p className="italic opacity-70">вложение</p>}
        <div
          className={cn(
            "flex items-center gap-1 text-[10px]",
            outbound && !byAi ? "text-primary-foreground/70" : "text-muted-foreground",
          )}
        >
          {byAi && <Bot className="h-3 w-3" />}
          {byAi && "ИИ · "}
          {timeOfDay(message.created_at_utc)}
          {/* Мессенджер не подтвердил отправку. Сообщение почти наверняка ушло,
              поэтому повтор чаще всего создаст дубль — об этом и предупреждаем. */}
          {message.delivered === false && (
            <span
              title="Мессенджер не подтвердил отправку. Скорее всего сообщение доставлено — проверьте чат, прежде чем отправлять повторно."
              className="ml-1 inline-flex items-center gap-0.5"
            >
              <AlertTriangle className="h-3 w-3" />
              не подтверждено
            </span>
          )}
          {onDelete && (
            <button
              type="button"
              onClick={onDelete}
              title="Удалить сообщение у пользователя"
              className="ml-1 opacity-60 transition-opacity hover:opacity-100"
            >
              <Trash2 className="h-3 w-3" />
              <span className="sr-only">Удалить сообщение</span>
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

/** Canned replies, right inside the conversation: send as is (keeps the script's
 *  image) or drop the text into the composer to edit before sending. */
function ScriptPicker({
  onInsert,
  onSend,
  sending,
}: {
  onInsert: (content: string) => void;
  onSend: (scriptId: number) => void;
  sending: boolean;
}) {
  const [open, setOpen] = useState(false);
  const { data, isLoading } = useQuery({
    queryKey: ["scripts", "script"],
    queryFn: () => listScripts("script"),
    enabled: open, // only fetch when the CM actually reaches for a script
  });
  const scripts = data?.scripts ?? [];

  return (
    <>
      <Button variant="ghost" size="sm" onClick={() => setOpen(true)} disabled={sending}>
        {sending ? <Loader2 className="animate-spin" /> : <FileText className="h-3.5 w-3.5 opacity-60" />}
        Скрипты
      </Button>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Скрипты</DialogTitle>
          </DialogHeader>
          <div className="max-h-[60vh] space-y-2 overflow-y-auto">
            {isLoading ? (
              <p className="py-8 text-center text-sm text-muted-foreground">Загрузка…</p>
            ) : scripts.length === 0 ? (
              <p className="py-8 text-center text-sm text-muted-foreground">
                Скриптов пока нет — их заводит супервайзер в разделе «Регламент».
              </p>
            ) : (
              scripts.map((script) => (
                <div key={script.id} className="rounded-xl border p-3">
                  <div className="flex items-center gap-2 font-medium">
                    {script.title}
                    {script.image_media_id && (
                      <ImageIcon className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-label="с картинкой" />
                    )}
                  </div>
                  <p className="mt-1 line-clamp-2 text-sm text-muted-foreground">{script.preview || "—"}</p>
                  <div className="mt-2 flex gap-2">
                    <Button
                      size="sm"
                      onClick={() => {
                        onSend(script.id);
                        setOpen(false);
                      }}
                    >
                      <Send /> Отправить
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => {
                        onInsert(contentWithoutImage(script.content));
                        setOpen(false);
                      }}
                      title={script.image_media_id ? "Картинка не попадёт в поле ответа" : undefined}
                    >
                      В поле ответа
                    </Button>
                  </div>
                </div>
              ))
            )}
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}

function HistoryPanel({
  history,
  onOpen,
}: {
  history: TicketHistoryItem[];
  onOpen: (id: number) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  if (!history.length) return null;
  return (
    <div className="border-b bg-muted/20">
      <button
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full items-center gap-2 px-4 py-2 text-xs font-medium text-muted-foreground hover:text-foreground"
      >
        <History className="h-3.5 w-3.5" />
        Прошлые обращения этого пользователя
        <Badge variant="secondary" className="ml-0.5">{history.length}</Badge>
        <ChevronDown className={cn("ml-auto h-4 w-4 transition-transform", expanded && "rotate-180")} />
      </button>
      {expanded && (
        <div className="max-h-40 space-y-1 overflow-y-auto px-2 pb-2">
          {history.map((h) => (
            <button
              key={h.id}
              onClick={() => onOpen(h.id)}
              className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs hover:bg-accent/50"
            >
              <span className="shrink-0 font-medium tabular-nums">{h.ticket_code || `#${h.id}`}</span>
              <StatusBadge status={h.status} />
              {h.category && (
                <span className="inline-flex shrink-0 items-center gap-1 text-muted-foreground">
                  <Tag className="h-3 w-3" />
                  {h.category}
                </span>
              )}
              <span className="truncate text-muted-foreground">{h.first_text || "—"}</span>
              <span className="ml-auto shrink-0 text-muted-foreground">{timeAgo(h.created_at_utc)}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

const isEmptyHtml = (html: string) =>
  !html.replace(/<[^>]*>/g, "").replace(/&nbsp;/g, " ").trim();

export function TicketDialog({
  ticketId,
  open,
  onOpenChange,
  readOnly = false,
  initialContent,
}: {
  ticketId: number | null;
  open: boolean;
  onOpenChange: (v: boolean) => void;
  readOnly?: boolean;
  initialContent?: string; // preload the composer (e.g. a script draft)
}) {
  const qc = useQueryClient();
  const [text, setText] = useState("");
  // Remount the rich editor to (re)load content: on ticket switch, draft insert,
  // or after a successful send (to clear it).
  const [editorKey, setEditorKey] = useState(0);
  useEffect(() => {
    setText(initialContent ?? "");
    setEditorKey((k) => k + 1);
  }, [ticketId, initialContent, open]);
  const fileInput = useRef<HTMLInputElement>(null);
  // When the CM opens a past ticket from the history panel, view it read-only
  // without losing the current ticket (a Back button restores it).
  const { user } = useAuth();
  const [historyId, setHistoryId] = useState<number | null>(null);
  // Отказ подтверждаем: обращение уходит из «моих» и достаётся кому-то другому.
  const [confirmRelease, setConfirmRelease] = useState(false);
  // Флуд убирают из очереди насовсем, поэтому спрашиваем подтверждение.
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  useEffect(() => setHistoryId(null), [ticketId, open]);
  const viewId = historyId ?? ticketId;
  const inHistory = historyId !== null;
  // Смена не открыта: переписку видно, отвечать нельзя. Сервер это тоже
  // проверяет — здесь лишь не показываем кнопки, которые вернут 403.
  const observer = user?.observer === true;
  const effectiveReadOnly = readOnly || inHistory || observer;

  const { data, isLoading } = useQuery({
    queryKey: ["ticket", viewId],
    queryFn: () => getTicket(viewId!),
    enabled: open && viewId != null,
    refetchInterval: 3000, // an open conversation should feel live
  });

  // Auto-scroll to the newest message as they stream in.
  const messages = data?.messages;
  const bottom = useRef<HTMLDivElement>(null);
  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages?.length, open]);

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["ticket", viewId] });
    qc.invalidateQueries({ queryKey: ["tickets"] });
    qc.invalidateQueries({ queryKey: ["ticket-counters"] }); // badges follow at once
  };

  const clearEditor = () => {
    setText("");
    setEditorKey((k) => k + 1);
  };

  const reply = useMutation({
    mutationFn: (t: string) => replyTicket(viewId!, t),
    onSuccess: () => {
      clearEditor();
      invalidate();
    },
    // Причину показываем как есть: «смена не открыта» и «Discord недоступен» —
    // разные беды с разными действиями, а общая фраза их скрывала.
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось отправить ответ"),
  });

  const sendMedia = useMutation({
    mutationFn: (file: File) => replyMedia(viewId!, file, isEmptyHtml(text) ? undefined : text),
    onSuccess: () => {
      clearEditor();
      invalidate();
    },
    onError: () => toast.error("Не удалось отправить файл"),
  });

  // Sent server-side as a sequence (text → photo → text), so the script's inline
  // image survives — which pasting into the composer could not do.
  const sendScript = useMutation({
    mutationFn: (scriptId: number) => replyScript(viewId!, scriptId),
    onSuccess: () => {
      clearEditor();
      invalidate();
    },
    onError: () => toast.error("Не удалось отправить скрипт"),
  });

  const onPickFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) sendMedia.mutate(file);
    e.target.value = ""; // allow re-selecting the same file
  };

  // Удаление своего ответа. Спрашиваем подтверждение: у пользователя сообщение
  // исчезнет насовсем, вернуть его нельзя.
  const removeMessage = useMutation({
    mutationFn: (messageId: number) => deleteTicketMessage(viewId!, messageId),
    onSuccess: () => {
      toast.success("Сообщение удалено");
      invalidate();
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const claim = useMutation({
    mutationFn: () => claimTicket(viewId!),
    onSuccess: invalidate,
  });

  const discard = useMutation({
    mutationFn: () => discardTicket(viewId!),
    onSuccess: () => {
      toast.success("Обращение убрано как флуд");
      invalidate();
      setConfirmDiscard(false);
      onOpenChange(false);
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось убрать обращение"),
  });

  const release = useMutation({
    mutationFn: () => releaseTicket(viewId!),
    onSuccess: () => {
      toast.success("Обращение вернулось в общий пул");
      invalidate();
      setConfirmRelease(false);
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось отказаться"),
  });

  const close = useMutation({
    mutationFn: (category: string | null) => closeTicket(viewId!, category),
    onSuccess: () => {
      toast.success("Тикет закрыт");
      invalidate();
      onOpenChange(false);
    },
    // Чужое или убранное обращение сервер закрыть не даст — это надо видеть.
    onError: (e) => {
      toast.error(e instanceof ApiError ? e.message : "Не удалось закрыть");
      invalidate();
    },
  });

  const ticket = data?.ticket;
  const reaction = ticket ? durationSeconds(ticket.created_at_utc, ticket.first_response_at_utc) : null;
  const closeWithCategory = (category: string) => {
    if (category !== "Другое") {
      close.mutate(category);
      return;
    }
    const detail = window.prompt("Что именно?");
    if (detail === null) return;
    const clean = detail.trim();
    close.mutate(clean ? `Другое: ${clean}` : "Другое");
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="flex flex-col gap-0 p-0
                   h-[100dvh] max-h-[100dvh] w-screen max-w-none rounded-none border-0
                   sm:h-[92vh] sm:max-h-[92vh] sm:w-[96vw] sm:max-w-[1400px] sm:rounded-xl sm:border"
      >
        <DialogHeader className="flex-row items-start gap-3 border-b p-3 sm:items-center sm:p-4">
          <Avatar>
            <AvatarFallback>{initials(ticket?.display_name)}</AvatarFallback>
          </Avatar>
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <DialogTitle className="truncate text-base tabular-nums">
                {ticket?.ticket_code || (ticket ? `#${ticket.id}` : "Тикет")}
              </DialogTitle>
              {ticket && ticket.is_registered !== null &&
                (ticket.is_registered ? (
                  <Badge variant="success" className="shrink-0">
                    <BadgeCheck className="h-3 w-3" /> Зарегистрирован
                  </Badge>
                ) : (
                  <Badge variant="secondary" className="shrink-0">
                    <UserRound className="h-3 w-3" /> Гость
                  </Badge>
                ))}
            </div>
            <p className="truncate text-xs text-muted-foreground">
              {ticket?.display_name || "Аноним"}
              {ticket?.external_username ? ` · @${ticket.external_username}` : ""}
            </p>
            {reaction != null && (
              <p className="mt-1 flex items-center gap-1.5 text-xs">
                <span className="h-2 w-2 rounded-full" style={{ background: slaColor(reaction) }} />
                <span className="text-muted-foreground">
                  Время реакции: {formatDuration(reaction)} · {slaLabel(reaction)}
                </span>
              </p>
            )}
          </div>
          <div className="flex shrink-0 flex-col items-end gap-1 pt-7 sm:pt-0">
            {ticket && <StatusBadge status={ticket.status} carriedOver={!!ticket.carried_over_at_utc && !ticket.assigned_cm_id} />}
            {/* Чей ход, если ожидание затянулось. */}
            {ticket && (
              <WaitingBadge waitingFor={ticket.waiting_for} since={ticket.waiting_since_utc} />
            )}
            {ticket?.source && <Badge variant="secondary">{sourceLabel(ticket.source)}</Badge>}
            {ticket?.category && (
              <Badge variant="outline" className="gap-1">
                <Tag className="h-3 w-3" />
                {ticket.category}
              </Badge>
            )}
          </div>
        </DialogHeader>

        {inHistory ? (
          <button
            onClick={() => setHistoryId(null)}
            className="flex items-center gap-2 border-b bg-muted/20 px-4 py-2 text-xs font-medium text-muted-foreground hover:text-foreground"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Вернуться к текущему обращению
          </button>
        ) : (
          <HistoryPanel history={data?.history ?? []} onOpen={setHistoryId} />
        )}

        {/* Вопросы судьям — внутренние, отдельно от переписки с игроком. */}
        {!inHistory && ticket && (
          <TicketJudgePanel
            ticketId={ticket.id}
            ticketCode={ticket.ticket_code}
            tournament={ticket.tournament}
            canAct={!effectiveReadOnly && ticket.status !== "closed" && ticket.assigned_cm_id === user?.user_id}
          />
        )}

        <div className="flex-1 space-y-2 overflow-y-auto bg-muted/30 p-4">
          {isLoading ? (
            <p className="py-8 text-center text-sm text-muted-foreground">Загрузка…</p>
          ) : (
            <AnimatePresence initial={false}>
              {messages?.map((m) => (
                <motion.div
                  key={m.id}
                  layout
                  initial={{ opacity: 0, y: 12, scale: 0.98 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  transition={{ duration: 0.22, ease: [0.2, 0.6, 0.2, 1] }}
                >
                  <Bubble
                    message={m}
                    onDelete={
                      m.direction === "out" && m.author_type !== "system" && !m.deleted_at_utc
                        ? () => {
                            if (confirm("Удалить сообщение? У пользователя оно тоже исчезнет."))
                              removeMessage.mutate(m.id);
                          }
                        : undefined
                    }
                  />
                </motion.div>
              ))}
            </AnimatePresence>
          )}
          <div ref={bottom} />
        </div>

        {observer && !inHistory && ticket && ticket.status !== "closed" && (
          <div className="border-t p-3 text-sm text-muted-foreground">
            Смена не открыта — нажмите «Открыть смену» внизу слева, чтобы отвечать.
          </div>
        )}

        {!effectiveReadOnly && ticket && ticket.status !== "closed" && (
          <div className="space-y-2 border-t p-3">
            {data?.suggestion && ticket ? (
              <SuggestionCard
                ticketId={ticket.id}
                suggestion={data.suggestion}
                onInsert={(text) => {
                  setText(text);
                  setEditorKey((k) => k + 1);
                }}
              />
            ) : (
              ticket?.ai_state === "handling" && <AiThinking />
            )}
            <RichEditor
              key={editorKey}
              html={text}
              onChange={setText}
              placeholder="Ответ пользователю…"
              onSubmit={() => !isEmptyHtml(text) && reply.mutate(text)}
            />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap gap-2">
                {ticket.assigned_cm_id == null && (
                  <Button variant="outline" size="sm" onClick={() => claim.mutate()} disabled={claim.isPending}>
                    Взять в работу
                  </Button>
                )}
                <Button
                  variant="ghost"
                  size="sm"
                  className="text-muted-foreground"
                  onClick={() => setConfirmDiscard(true)}
                  disabled={discard.isPending}
                >
                  {discard.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
                  Отказаться
                </Button>
                {/* Отказаться можно только от своего: чужое обращение так не
                    отберёшь, и кнопка у чужого тикета не показывается. */}
                {ticket.assigned_cm_id === user?.user_id && (
                  <Button
                    variant="ghost"
                    size="sm"
                    className="text-muted-foreground"
                    onClick={() => setConfirmRelease(true)}
                    disabled={release.isPending}
                  >
                    {release.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
                    Вернуть в пул
                  </Button>
                )}
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button variant="ghost" size="sm" disabled={close.isPending}>
                      {close.isPending ? <Loader2 className="animate-spin" /> : null}
                      Закрыть тикет
                      <ChevronDown className="h-3.5 w-3.5 opacity-60" />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="start" className="w-56">
                    {TICKET_CATEGORIES.map((c) => (
                      <DropdownMenuItem key={c} onClick={() => closeWithCategory(c)}>
                        <Tag className="h-3.5 w-3.5 text-muted-foreground" />
                        {categoryOptionLabel(c)}
                      </DropdownMenuItem>
                    ))}
                    <DropdownMenuSeparator />
                    <DropdownMenuItem onClick={() => close.mutate(null)} className="text-muted-foreground">
                      Без категории
                    </DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>

                {/* Вопрос судьям — только по своему обращению. */}
                {ticket.assigned_cm_id === user?.user_id && (
                  <AskJudgesButton
                    ticketId={ticket.id}
                    ticketCode={ticket.ticket_code}
                    tournament={ticket.tournament}
                    firstResponded={
                      !!ticket.first_response_at_utc ||
                      !!messages?.some((m) => m.direction === "out" && m.author_type === "cm" && !m.deleted_at_utc)
                    }
                  />
                )}

                {/* Canned replies live here now — the CM never leaves the chat. */}
                <ScriptPicker
                  onInsert={(content) => {
                    setText(content);
                    setEditorKey((k) => k + 1); // remount so the editor loads it
                  }}
                  onSend={(scriptId) => sendScript.mutate(scriptId)}
                  sending={sendScript.isPending}
                />
              </div>
              <div className="ml-auto flex shrink-0 gap-2 pb-[env(safe-area-inset-bottom)]">
                <input ref={fileInput} type="file" className="hidden" onChange={onPickFile} />
                <Button
                  variant="outline"
                  size="icon"
                  className="h-9 w-9"
                  onClick={() => fileInput.current?.click()}
                  disabled={sendMedia.isPending}
                  title="Прикрепить файл"
                >
                  {sendMedia.isPending ? <Loader2 className="animate-spin" /> : <Paperclip />}
                </Button>
                <Button
                  size="sm"
                  onClick={() => reply.mutate(text)}
                  disabled={isEmptyHtml(text) || reply.isPending}
                >
                  {reply.isPending ? <Loader2 className="animate-spin" /> : <Send />}
                  Отправить
                </Button>
              </div>
            </div>
          </div>
        )}
      </DialogContent>

      <Dialog open={confirmDiscard} onOpenChange={setConfirmDiscard}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Убрать обращение как флуд?</DialogTitle>
          </DialogHeader>
          <div className="space-y-2 text-sm text-muted-foreground">
            <p>
              Обращение исчезнет из очереди и не попадёт ни в статистику, ни в отчёт
              смены. Игроку ничего не отправляется.
            </p>
            <p>
              Переписка останется в базе: если человек потом напишет по делу, вы увидите
              её в истории его обращений.
            </p>
          </div>
          <DialogFooter className="gap-2 sm:gap-2">
            <Button variant="ghost" onClick={() => setConfirmDiscard(false)} disabled={discard.isPending}>
              Отмена
            </Button>
            <Button variant="destructive" onClick={() => discard.mutate()} disabled={discard.isPending}>
              {discard.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
              Убрать
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={confirmRelease} onOpenChange={setConfirmRelease}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Вернуть обращение в общий пул?</DialogTitle>
          </DialogHeader>
          <div className="space-y-2 text-sm text-muted-foreground">
            <p>
              Обращение вернётся в общий пул, и его сможет взять любой менеджер.
              Игрок ничего не увидит — для него ничего не меняется.
            </p>
            <p>
              Переписка сохранится. Если вы не ответили, обращение останется в вашей
              статистике как взятое без ответа.
            </p>
          </div>
          <DialogFooter className="gap-2 sm:gap-2">
            <Button variant="ghost" onClick={() => setConfirmRelease(false)} disabled={release.isPending}>
              Отмена
            </Button>
            <Button onClick={() => release.mutate()} disabled={release.isPending}>
              {release.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
              Вернуть
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Dialog>
  );
}
