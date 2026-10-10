import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import { Loader2, MessageSquare, TicketCheck, TicketPlus } from "lucide-react";
import { toast } from "sonner";

import { CommentModeration } from "@/components/CommentModeration";
import { CommentReaction } from "@/components/CommentReaction";
import { FormattedText } from "@/components/FormattedText";
import { MediaAttachment } from "@/components/MediaAttachment";
import { TicketDialog } from "@/components/TicketDialog";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import {
  createTicketFromComment,
  listComments,
  type ChannelComment,
  type CommentFeedItem,
  type CommentReply,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { initials, timeOfDay } from "@/lib/format";
import { useTournament } from "@/lib/tournament";
import { TOURNAMENTS, type TournamentId } from "@/lib/tournaments";
import { cn } from "@/lib/utils";

const author = (c: ChannelComment) => c.display_name || (c.external_username ? `@${c.external_username}` : "Аноним");

const dayKey = (iso: string) => iso.slice(0, 10);

function DaySeparator({ iso }: { iso: string }) {
  const label = new Date(iso).toLocaleDateString("ru-RU", { day: "numeric", month: "long" });
  return (
    <div className="flex justify-center py-2">
      <span className="rounded-full bg-background/80 px-3 py-1 text-xs text-muted-foreground shadow-sm">{label}</span>
    </div>
  );
}

/** A user's comment: left bubble, with the action that turns it into a ticket. */
function CommentBubble({
  comment,
  canCreate,
  creating,
  onCreate,
  onOpenTicket,
  showTournament,
}: {
  comment: ChannelComment;
  canCreate: boolean;
  creating: boolean;
  onCreate: () => void;
  onOpenTicket: (id: number) => void;
  showTournament: boolean;
}) {
  const taken = comment.status !== "pending";
  const deleted = Boolean(comment.deleted_at_utc);
  return (
    <div className="flex items-end gap-2">
      <Avatar className="h-7 w-7 shrink-0">
        <AvatarFallback className="text-[11px]">{initials(author(comment))}</AvatarFallback>
      </Avatar>

      <div
        className={cn(
          "group relative max-w-[80%] space-y-1.5 rounded-2xl rounded-bl-sm px-3.5 py-2 text-sm",
          // Already taken into work reads as "done": dimmed, with a success rail.
          taken
            ? "bg-secondary/50 text-secondary-foreground/80 ring-1 ring-success/40"
            : "bg-secondary text-secondary-foreground",
        )}
      >
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-xs font-medium text-primary">{author(comment)}</span>
          {comment.external_username && comment.display_name && (
            <span className="text-[11px] text-muted-foreground">@{comment.external_username}</span>
          )}
          {showTournament && (
            <Badge variant="secondary" className="h-4 px-1.5 text-[10px]">
              {TOURNAMENTS[comment.tournament as TournamentId] ?? comment.tournament}
            </Badge>
          )}
        </div>

        {/* Удалённый комментарий не исчезает из панели: менеджеру важно видеть,
            что здесь было сообщение и что с ним сделали. У читателей канала
            его уже нет. */}
        {deleted ? (
          <p className="text-xs italic text-muted-foreground">
            Комментарий удалён у всех
            {/* Замену текста больше не делают — надпись остаётся ради тех
                комментариев, что успели заменить до её отмены. */}
            {comment.replaced_text ? " и заменён текстом от бота" : ""}
          </p>
        ) : (
          <>
            {comment.text && <p className="whitespace-pre-wrap break-words">{comment.text}</p>}
            {comment.attachments.map((att, i) => (
              <MediaAttachment key={i} att={att} />
            ))}
            {!comment.text && comment.attachments.length === 0 && (
              <p className="italic opacity-70">вложение</p>
            )}
          </>
        )}
        {comment.replaced_text && (
          <p className="whitespace-pre-wrap break-words rounded-md border-l-2 border-primary/50 bg-background/40 px-2 py-1 text-xs">
            {comment.replaced_text}
          </p>
        )}

        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[10px] text-muted-foreground">{timeOfDay(comment.at)}</span>
          {/* Lands on the message in Telegram, so the author sees it there. */}
          {!deleted && (
            <CommentReaction commentId={comment.id} reaction={comment.reaction} canReact={canCreate} />
          )}
          {!deleted && canCreate && <CommentModeration comment={comment} />}
          {taken && comment.ticket_id != null && (
            <button
              onClick={() => onOpenTicket(comment.ticket_id!)}
              title="Открыть тикет"
              className="inline-flex items-center gap-1 rounded-full bg-success/15 px-2 py-0.5 text-[10px] font-medium text-success hover:bg-success/25"
            >
              <TicketCheck className="h-3 w-3" />
              {comment.ticket_code || `#${comment.ticket_id}`}
            </button>
          )}
        </div>

        {/* Small action on the bubble itself — one comment, one ticket. */}
        {!taken && !deleted && canCreate && (
          <button
            onClick={onCreate}
            disabled={creating}
            title="Создать тикет из сообщения"
            aria-label="Создать тикет из сообщения"
            className="absolute -right-2 -top-2 grid h-6 w-6 place-items-center rounded-full border bg-background text-muted-foreground shadow-sm transition-colors hover:border-primary hover:text-primary disabled:opacity-60"
          >
            {creating ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <TicketPlus className="h-3.5 w-3.5" />}
          </button>
        )}
      </div>
    </div>
  );
}

/** An answer that went back into the comment thread from the panel. */
function ReplyBubble({ reply, onOpenTicket }: { reply: CommentReply; onOpenTicket: (id: number) => void }) {
  if (reply.author_type === "system") {
    return (
      <div className="flex justify-center py-1">
        <div className="rounded-full bg-muted px-3 py-1 text-center text-xs text-muted-foreground">{reply.text}</div>
      </div>
    );
  }
  return (
    <div className="flex justify-end">
      <div className="max-w-[80%] space-y-1.5 rounded-2xl rounded-br-sm bg-primary px-3.5 py-2 text-sm text-primary-foreground">
        {reply.author && <div className="text-xs font-medium opacity-80">{reply.author}</div>}
        {reply.text && <FormattedText html={reply.text} className="block" />}
        {reply.attachments.map((att, i) => (
          <MediaAttachment key={i} att={att} outbound />
        ))}
        <div className="flex items-center gap-2 text-[10px] text-primary-foreground/70">
          <span>{timeOfDay(reply.at)}</span>
          <button onClick={() => onOpenTicket(reply.ticket_id)} className="underline-offset-2 hover:underline">
            к тикету
          </button>
        </div>
      </div>
    </div>
  );
}

export default function Comments() {
  const { user } = useAuth();
  const { scope: tournament } = useTournament();
  const qc = useQueryClient();
  const [ticketId, setTicketId] = useState<number | null>(null);
  const [creatingId, setCreatingId] = useState<number | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ["comments"],
    queryFn: listComments,
    refetchInterval: 5000, // the comment section should feel live
  });
  const messages = data?.messages ?? [];

  const bottom = useRef<HTMLDivElement>(null);
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [messages.length]);

  const create = useMutation({
    mutationFn: (id: number) => createTicketFromComment(id),
    onMutate: (id) => setCreatingId(id),
    onSuccess: ({ ticket }) => {
      toast.success(`Тикет ${ticket.ticket_code ?? ""} создан`);
      qc.invalidateQueries({ queryKey: ["comments"] });
      qc.invalidateQueries({ queryKey: ["tickets"] });
    },
    onError: () => toast.error("Не удалось создать тикет"),
    onSettled: () => setCreatingId(null),
  });

  const isCm = user?.role === "cm";
  let lastDay = "";

  return (
    <div className="flex h-[calc(100vh-9.5rem)] flex-col gap-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Комментарии</h1>
          <p className="text-sm text-muted-foreground">
            Переписка в комментариях канала. Любое сообщение можно превратить в тикет.
          </p>
        </div>
        {(data?.pending ?? 0) > 0 && <Badge variant="warning">Без тикета: {data?.pending}</Badge>}
      </div>

      <div className="flex-1 overflow-y-auto rounded-xl border bg-muted/30 p-4">
        {isLoading ? (
          <div className="space-y-3">
            {Array.from({ length: 5 }).map((_, i) => (
              <Skeleton key={i} className={cn("h-14 w-2/3 rounded-2xl", i % 2 && "ml-auto")} />
            ))}
          </div>
        ) : messages.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center gap-2 text-center text-muted-foreground">
            <MessageSquare className="h-6 w-6 opacity-60" />
            <p className="text-sm">Комментариев пока нет</p>
          </div>
        ) : (
          // A short conversation sits at the bottom of the panel, like a chat.
          <div className="flex min-h-full flex-col justify-end space-y-2">
            <AnimatePresence initial={false}>
              {messages.map((item: CommentFeedItem) => {
                const day = dayKey(item.at);
                const newDay = day !== lastDay;
                lastDay = day;
                return (
                  <motion.div
                    key={`${item.kind}-${item.id}`}
                    layout
                    initial={{ opacity: 0, y: 12, scale: 0.98 }}
                    animate={{ opacity: 1, y: 0, scale: 1 }}
                    transition={{ duration: 0.22, ease: [0.2, 0.6, 0.2, 1] }}
                    className="space-y-2"
                  >
                    {newDay && <DaySeparator iso={item.at} />}
                    {item.kind === "comment" ? (
                      <CommentBubble
                        comment={item}
                        canCreate={isCm}
                        creating={creatingId === item.id}
                        onCreate={() => create.mutate(item.id)}
                        onOpenTicket={setTicketId}
                        showTournament={tournament === "all"}
                      />
                    ) : (
                      <ReplyBubble reply={item} onOpenTicket={setTicketId} />
                    )}
                  </motion.div>
                );
              })}
            </AnimatePresence>
            <div ref={bottom} />
          </div>
        )}
      </div>

      <TicketDialog
        ticketId={ticketId}
        open={ticketId !== null}
        onOpenChange={(v) => !v && setTicketId(null)}
        readOnly={!isCm}
      />
    </div>
  );
}
