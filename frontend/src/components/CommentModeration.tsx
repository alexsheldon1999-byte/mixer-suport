import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { ApiError, deleteComment, type ChannelComment } from "@/lib/api";

/** Удаление комментария пользователя под постом.
 *
 *  Только удаление: правка чужого текста в Telegram невозможна и подменялась
 *  публикацией «исправленного» варианта от имени бота — то есть чужие слова
 *  выходили как будто от поддержки. Раз это спорно, механики больше нет.
 *  Уже заменённые раньше комментарии по-прежнему видны в истории. */
export function CommentModeration({ comment }: { comment: ChannelComment }) {
  const [open, setOpen] = useState(false);
  const qc = useQueryClient();

  const remove = useMutation({
    mutationFn: () => deleteComment(comment.id),
    onSuccess: () => {
      toast.success("Комментарий удалён");
      qc.invalidateQueries({ queryKey: ["comments"] });
      setOpen(false);
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось удалить"),
  });

  return (
    <>
      <button
        title="Удалить комментарий"
        aria-label="Удалить комментарий"
        onClick={() => setOpen(true)}
        className="grid h-6 w-6 place-items-center rounded-full text-muted-foreground transition-colors hover:bg-background/60 hover:text-destructive"
      >
        <Trash2 className="h-3.5 w-3.5" />
      </button>

      <Dialog open={open} onOpenChange={(v) => !v && setOpen(false)}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Удалить комментарий?</DialogTitle>
          </DialogHeader>

          <div className="space-y-2 text-sm text-muted-foreground">
            <p>Комментарий пропадёт под постом у всех читателей. Отменить это нельзя.</p>
            <blockquote className="max-h-40 overflow-y-auto rounded-md border-l-2 border-border bg-muted px-3 py-2 text-foreground">
              {comment.text || "вложение без текста"}
            </blockquote>
          </div>

          <DialogFooter className="gap-2 sm:gap-2">
            <Button variant="ghost" onClick={() => setOpen(false)} disabled={remove.isPending}>
              Отмена
            </Button>
            <Button variant="destructive" onClick={() => remove.mutate()} disabled={remove.isPending}>
              {remove.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
              Удалить
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
