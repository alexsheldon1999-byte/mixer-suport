import type { Ticket } from "@/lib/api";
import { durationSeconds } from "@/lib/format";

// Reaction-time SLA thresholds (seconds): ≤3м норма, 3–5м выше нормы, >5м критично.
export const SLA_TARGET = 180;
export const SLA_WARN = 300;

/** CSS colour for a reaction time, matching the reaction chart's points. */
export function slaColor(sec: number | null | undefined): string {
  if (sec == null) return "oklch(var(--border))";
  if (sec <= SLA_TARGET) return "oklch(var(--success))";
  if (sec <= SLA_WARN) return "oklch(var(--warning))";
  return "oklch(var(--destructive))";
}

export function slaLabel(sec: number | null | undefined): string {
  if (sec == null) return "—";
  if (sec <= SLA_TARGET) return "в норме";
  if (sec <= SLA_WARN) return "выше нормы";
  return "критично";
}

/** CM first-response time for a ticket, or null if never answered. */
export function ticketReactionSeconds(t: Ticket): number | null {
  return durationSeconds(t.created_at_utc, t.first_response_at_utc);
}
