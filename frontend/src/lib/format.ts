import { formatDistanceToNowStrict } from "date-fns";
import { ru } from "date-fns/locale";

export function timeAgo(iso: string | null): string {
  if (!iso) return "—";
  try {
    return formatDistanceToNowStrict(new Date(iso), { addSuffix: true, locale: ru });
  } catch {
    return "—";
  }
}

export function timeOfDay(iso: string | null): string {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  } catch {
    return "";
  }
}

export function durationSeconds(fromIso: string | null, toIso: string | null): number | null {
  if (!fromIso || !toIso) return null;
  const ms = new Date(toIso).getTime() - new Date(fromIso).getTime();
  return ms >= 0 ? Math.round(ms / 1000) : null;
}

export function formatDuration(seconds: number | null): string {
  if (seconds == null) return "—";
  if (seconds < 60) return `${seconds}с`;
  const m = Math.floor(seconds / 60);
  if (m < 60) return `${m}м ${seconds % 60}с`;
  const h = Math.floor(m / 60);
  return `${h}ч ${m % 60}м`;
}

export function initials(name: string | null | undefined): string {
  if (!name) return "?";
  const parts = name.trim().split(/\s+/).slice(0, 2);
  return parts.map((p) => p[0]?.toUpperCase() ?? "").join("") || "?";
}
