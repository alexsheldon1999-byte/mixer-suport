// Ticket categories a CM picks when closing a ticket.
// Mirrors app/services/categories.py — keep in sync (also served at
// GET /api/tickets/categories if you prefer to fetch instead).
export const TICKET_CATEGORIES = [
  "Регистрация",
  "Финансы",
  "Жалоба",
  "Игровые вопросы",
  "Технические проблемы",
  "Другое",
] as const;

export type TicketCategory = (typeof TICKET_CATEGORIES)[number];

export function categoryOptionLabel(category: string): string {
  return category === "Другое" ? "Другое (написать что именно)" : category;
}
