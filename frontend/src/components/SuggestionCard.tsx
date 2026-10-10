import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Bot, ChevronDown, ChevronUp, FileText, Loader2, PencilLine, Send, X } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { FormattedText } from "@/components/FormattedText";
import { Button } from "@/components/ui/button";
import { ApiError, decideSuggestion, type AiSuggestion } from "@/lib/api";

/** Пока воркер думает, тикет стоит в состоянии `handling`. Без этой подсказки
 *  пустое место под перепиской выглядит как «ИИ ничего не предложил», хотя
 *  ответ ещё в пути. */
export function AiThinking() {
  return (
    <div className="flex items-center gap-2 rounded-xl border border-primary/20 bg-primary/5 px-3 py-2 text-xs text-primary">
      <span className="relative flex h-3.5 w-3.5 items-center justify-center">
        <Bot className="h-3.5 w-3.5" />
      </span>
      <span>ИИ думает</span>
      <Loader2 className="h-3 w-3 animate-spin opacity-70" />
    </div>
  );
}

/** Черновик ответа от ИИ. Отправляет его человек — три кнопки и есть разметка
 *  качества модели: accepted / edited / rejected. */
export function SuggestionCard({
  ticketId,
  suggestion,
  onInsert,
}: {
  ticketId: number;
  suggestion: AiSuggestion;
  onInsert: (text: string) => void;
}) {
  const qc = useQueryClient();
  // Свёрнутое состояние живёт в компоненте: менеджеру нужно убрать карточку с
  // глаз на время, а не навсегда — вердикт по черновику это отдельное действие.
  const [collapsed, setCollapsed] = useState(false);

  const decide = useMutation({
    mutationFn: (outcome: "accepted" | "edited" | "rejected") =>
      decideSuggestion(ticketId, suggestion.id, outcome),
    onSuccess: (_, outcome) => {
      if (outcome === "accepted") toast.success("Ответ отправлен");
      qc.invalidateQueries({ queryKey: ["ticket", ticketId] });
      qc.invalidateQueries({ queryKey: ["tickets"] });
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось обработать черновик"),
  });
  const isAnswer = suggestion.action === "answer";
  const accent = isAnswer
    ? "border-primary/30 bg-primary/5"
    : "border-amber-500/30 bg-amber-500/5";
  const accentText = isAnswer ? "text-primary" : "text-amber-700 dark:text-amber-300";

  if (collapsed) {
    return (
      <button
        type="button"
        onClick={() => setCollapsed(false)}
        className={`flex w-full items-center gap-2 rounded-xl border px-3 py-1.5 text-xs font-medium ${accent} ${accentText} hover:opacity-80`}
      >
        <Bot className="h-3.5 w-3.5 shrink-0" />
        <span>{isAnswer ? "Черновик от ИИ" : "ИИ передал человеку"}</span>
        <span className="truncate font-normal text-muted-foreground">
          {isAnswer ? suggestion.reply.replace(/<[^>]*>/g, " ").trim() : suggestion.reason}
        </span>
        <ChevronDown className="ml-auto h-3.5 w-3.5 shrink-0 opacity-70" />
      </button>
    );
  }

  return (
    <div className={`space-y-2 rounded-xl border p-3 ${accent}`}>
      <div className={`flex items-center gap-2 text-xs font-medium ${accentText}`}>
        <Bot className="h-3.5 w-3.5" />
        {isAnswer ? "Черновик от ИИ" : "ИИ передал человеку"}
        <span className="text-muted-foreground">уверенность {Math.round(suggestion.confidence * 100)}%</span>
        <button
          type="button"
          onClick={() => setCollapsed(true)}
          className="ml-auto flex items-center gap-1 rounded px-1.5 py-0.5 font-normal text-muted-foreground hover:bg-foreground/5"
        >
          <ChevronUp className="h-3.5 w-3.5" /> Скрыть
        </button>
      </div>

      {/* Утверждённая формулировка уйдёт целиком, вместе с картинкой, — в
          карточке виден только её текст, поэтому про картинку надо сказать. */}
      {suggestion.script_title && (
        <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <FileText className="h-3.5 w-3.5 shrink-0" />
          <span className="truncate">Готовый ответ: {suggestion.script_title}</span>
        </div>
      )}

      {isAnswer ? (
        <FormattedText html={suggestion.reply} className="block text-sm" />
      ) : (
        <p className="text-sm text-muted-foreground">{suggestion.reason || "ИИ не нашёл безопасный ответ по регламенту."}</p>
      )}

      <div className="flex flex-wrap gap-2">
        {isAnswer && (
          <>
            <Button size="sm" onClick={() => decide.mutate("accepted")} disabled={decide.isPending}>
              {decide.isPending ? <Loader2 className="animate-spin" /> : <Send />}
              Отправить
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={decide.isPending}
              onClick={() => {
                onInsert(suggestion.reply);
                decide.mutate("edited");
              }}
            >
              <PencilLine /> Поправить
            </Button>
          </>
        )}
        <Button
          variant="ghost"
          size="sm"
          className="text-muted-foreground"
          disabled={decide.isPending}
          onClick={() => decide.mutate("rejected")}
        >
          <X /> {isAnswer ? "Не подходит" : "Понятно"}
        </Button>
      </div>
    </div>
  );
}
