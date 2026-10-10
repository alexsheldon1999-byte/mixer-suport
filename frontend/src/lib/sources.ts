// Mirrors app/services/sources.py — keep in sync.
export const SOURCE_LABELS: Record<string, string> = {
  bot_dm: "Личка бота",
  channel_comment: "Комментарии канала",
  channel_direct: "Сообщения канала",
  discord: "Discord",
};

export function sourceLabel(source: string | null | undefined): string {
  if (!source) return "";
  return SOURCE_LABELS[source] ?? source;
}
