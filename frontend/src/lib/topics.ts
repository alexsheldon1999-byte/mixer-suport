// Mirrors app/services/topics.py — keep in sync.
export const TOPICS = {
  finance: "Финансы",
  authorization: "Авторизация",
  gameplay: "Игровые вопросы",
  other: "Другое",
} as const;

export type TopicId = keyof typeof TOPICS;

export const topicLabel = (topic: string | null | undefined) =>
  (TOPICS as Record<string, string>)[topic ?? ""] ?? "";

/** 1 — critical … 4 — low. Colour follows the same scale as the SLA badges. */
export const PRIORITY_STYLE: Record<number, { label: string; className: string }> = {
  1: { label: "Критичный", className: "bg-destructive/15 text-destructive" },
  2: { label: "Высокий", className: "bg-warning/15 text-warning" },
  3: { label: "Обычный", className: "bg-secondary text-secondary-foreground" },
  4: { label: "Низкий", className: "bg-muted text-muted-foreground" },
};
