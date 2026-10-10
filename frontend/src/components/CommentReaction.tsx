import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2, SmilePlus } from "lucide-react";
import { toast } from "sonner";

import { ApiError, reactToComment } from "@/lib/api";
import { REACTIONS } from "@/lib/reactions";
import { cn } from "@/lib/utils";

/** Reaction on a channel comment. It is set on the Telegram message itself, so
 *  the author sees it there — clicking the active one removes it (a bot may
 *  hold only one reaction per message). */
export function CommentReaction({
  commentId,
  reaction,
  canReact,
}: {
  commentId: number;
  reaction: string | null;
  canReact: boolean;
}) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);

  const react = useMutation({
    mutationFn: (emoji: string | null) => reactToComment(commentId, emoji),
    onSuccess: () => {
      setOpen(false);
      qc.invalidateQueries({ queryKey: ["comments"] });
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось поставить реакцию"),
  });

  // Read-only viewer (superuser): show what was set, offer nothing.
  if (!canReact) {
    return reaction ? <span className="text-sm leading-none">{reaction}</span> : null;
  }

  if (open) {
    return (
      <div className="flex flex-wrap items-center gap-0.5 rounded-full border bg-background px-1 py-0.5 shadow-sm">
        {REACTIONS.map((emoji) => (
          <button
            key={emoji}
            onClick={() => react.mutate(emoji === reaction ? null : emoji)}
            disabled={react.isPending}
            title={emoji === reaction ? "Убрать реакцию" : `Поставить ${emoji}`}
            className={cn(
              "grid h-6 w-6 place-items-center rounded-full text-sm leading-none transition-colors hover:bg-accent",
              emoji === reaction && "bg-primary/15",
            )}
          >
            {emoji}
          </button>
        ))}
        <button
          onClick={() => setOpen(false)}
          className="px-1 text-[10px] text-muted-foreground hover:text-foreground"
        >
          отмена
        </button>
      </div>
    );
  }

  return (
    <button
      onClick={() => setOpen(true)}
      disabled={react.isPending}
      title={reaction ? "Изменить реакцию" : "Поставить реакцию"}
      aria-label={reaction ? "Изменить реакцию" : "Поставить реакцию"}
      className={cn(
        "inline-flex h-6 items-center gap-1 rounded-full border px-1.5 text-sm leading-none transition-colors hover:border-primary/50",
        reaction ? "bg-primary/10" : "text-muted-foreground",
      )}
    >
      {react.isPending ? (
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
      ) : reaction ? (
        reaction
      ) : (
        <SmilePlus className="h-3.5 w-3.5" />
      )}
    </button>
  );
}
