import type { ShiftReport } from "@/lib/api";
import { formatDuration } from "@/lib/format";

/** Цвета долей времени реакции: зелёный — норма, жёлтый — выше, красный —
 *  критично. Заданы явными кодами, а не токенами темы: те же цвета уходят на
 *  печать, где тёмная тема превратила бы лист в чёрный прямоугольник. */
export const REACTION_COLORS: Record<string, string> = {
  target: "#16a34a",
  warn: "#d97706",
  over: "#dc2626",
};

/** Палитра для тем: их ровно четыре плюс «без темы», поэтому список, а не
 *  генератор оттенков — так цвета стабильны от смены к смене. */
export const TOPIC_COLORS = ["#4f7cff", "#16a34a", "#d97706", "#9333ea", "#64748b"];

function dateTime(iso: string): string {
  return new Date(iso).toLocaleString("ru-RU", {
    day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
  });
}

function block(title: string, rows: { label: string; count: number }[]): string {
  if (rows.length === 0) return "";
  return `\n${title}:\n` + rows.map((r) => `  ${r.label}: ${r.count}`).join("\n") + "\n";
}

/** Отчёт простым текстом — чтобы вставить в чат сдачи смены.
 *
 *  Без разметки намеренно: сообщение уходит в Telegram и должно читаться
 *  одинаково и там, и в заметках, и в письме. */
export function reportToText(
  report: ShiftReport, cmName?: string | null, scopeLabel?: string | null,
): string {
  // Контур в заголовке обязателен: отчёт уходит в чат сдачи смены, и по одним
  // цифрам не понять, это оба турнира или один.
  const head = `Отчёт по смене${cmName ? ` — ${cmName}` : ""}${scopeLabel ? ` · ${scopeLabel}` : ""}`;
  const period = `${dateTime(report.opened_at_utc)} — ${dateTime(report.closed_at_utc)} (${formatDuration(report.duration_seconds)})`;

  const tails = report.open_tails.length
    ? `\nПередаётся смещику (${report.open_tails.length}):\n` +
      report.open_tails
        .map((t) => `  ${t.ticket_code || `#${t.id}`} — ${t.display_name || "без имени"}`)
        .join("\n") + "\n"
    : "\nПередаётся смещику: нет\n";

  return (
    `${head}\n${period}\n\n` +
    `Взято в работу: ${report.claimed}\n` +
    `Закрыто: ${report.closed}\n` +
    `Первых ответов: ${report.answered}\n` +
    `Средняя реакция: ${formatDuration(report.avg_reaction_seconds) || "—"}\n` +
    `Худшая реакция: ${formatDuration(report.worst_reaction_seconds) || "—"}\n` +
    block("Время реакции", report.by_reaction) +
    block("По источникам", report.by_source) +
    block("По темам", report.by_topic) +
    tails
  );
}
