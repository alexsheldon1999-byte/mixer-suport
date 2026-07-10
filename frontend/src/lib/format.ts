export function fmtDate(v: string | null | undefined): string {
  if (!v) return "";
  const d = new Date(v);
  if (isNaN(d.getTime())) return String(v);
  return d.toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" });
}

export function fmtTime(v: string | null | undefined): string {
  if (!v) return "";
  const d = new Date(v);
  if (isNaN(d.getTime())) return String(v);
  return d.toLocaleTimeString("ru-RU");
}

/** Human "time since" in Russian. */
export function age(v: string | null | undefined): string {
  if (!v) return "";
  const m = Math.max(0, Math.floor((Date.now() - new Date(v).getTime()) / 60000));
  if (m < 60) return m + " мин";
  const h = Math.floor(m / 60);
  if (h < 24) return h + " ч " + (m % 60) + " мин";
  return Math.floor(h / 24) + " д " + (h % 24) + " ч";
}

export const statusLabels: Record<string, string> = {
  new: "Ждёт реакции",
  reacted: "В работе",
  answered: "Ждёт закрытия",
};

export const sourceLabels: Record<string, string> = {
  direct: "Директ",
  comment: "Комментарии",
};
