import {
  ALL_TOURNAMENTS, CAMPAIGN_STORAGE_KEY, TOURNAMENT_STORAGE_KEY,
} from "@/lib/tournaments";

// Контур по умолчанию — кампания Winline: в ней живут все данные, накопленные
// до разделения на кампании.
const DEFAULT_SCOPE = "winline";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

/** `manager` — менеджер инвайтов: промокоды и (позже) рассылки.
 *  `analyst` — аналитик данных: сверка игрока с его верификацией, и только она.
 *  `judge` — судья турнира: ответ «верифицирован или нет» и ничего больше. */
export type Role = "superuser" | "cm" | "manager" | "analyst" | "judge";
export type TicketStatus = "open" | "in_progress" | "answered" | "closed" | "unauthorized";
/** `unauthorized` — обращения незарегистрированных игроков: их нет в очереди
 *  и в статистике, но написанное человеком должно быть видно. */
export type TicketScope = "all" | "mine" | "unassigned" | "unauthorized";

export interface SessionUser {
  user_id: number;
  role: Role;
  display_name: string | null;
  // Менеджер без открытой смены: очередь видно, работать нельзя.
  observer: boolean;
  /** Роли обязателен второй фактор (аналитик — данные под NDA). */
  totp_required: boolean;
  /** Приложение-аутентификатор уже привязано. */
  totp_enrolled: boolean;
}

export interface Ticket {
  id: number;
  ticket_code: string | null;
  platform: string;
  external_username: string | null;
  display_name: string | null;
  first_text: string | null;
  status: TicketStatus;
  category: string | null;
  tournament: string;
  source: string | null;
  topic: string; // определяется ИИ при поступлении; "unknown" пока не определено
  priority: number; // 1 — критичный … 4 — низкий
  ai_state: "idle" | "handling" | "answered" | "escalated";
  carried_over_at_utc?: string | null; // вернулся в пул при пересдаче смены
  // Затянувшееся ожидание: 'user' — молчит игрок, 'cm' — молчит менеджер.
  waiting_for?: "user" | "cm" | null;
  waiting_since_utc?: string | null;
  assigned_cm_id: number | null;
  // null там, где регистрации нет: Mixer Cup и Discord. Значок не рисуем.
  is_registered: boolean | null;
  // Последняя реплика переписки — то, что видно в строке списка. Первое
  // сообщение там врало: недельный разговор выглядел как новое обращение.
  last_text?: string | null;
  last_direction?: "in" | "out" | null;
  created_at_utc: string;
  first_response_at_utc: string | null;
  closed_at_utc: string | null;
  last_user_msg_at_utc: string | null;
  last_activity_at_utc: string;
}

export interface TicketHistoryItem {
  id: number;
  ticket_code: string | null;
  status: TicketStatus;
  category: string | null;
  first_text: string | null;
  created_at_utc: string;
  closed_at_utc: string | null;
}

export interface Attachment {
  type: string;
  media_id?: string;
  file_name?: string;
  mime_type?: string;
  duration?: number;
  width?: number;
  height?: number;
  too_large?: boolean;
  stripped?: boolean; // media file expired (retention) — only a text placeholder remains
}

export interface AiSuggestion {
  id: number;
  action: "answer" | "escalate";
  reply: string;
  confidence: number;
  reason: string | null;
  /** Заполнен — ИИ выбрал утверждённый готовый ответ, и уйдёт он целиком,
   *  вместе с картинкой, а не тем текстом, что виден в карточке. */
  script_title: string | null;
}

export interface TicketMessage {
  id: number;
  direction: "in" | "out";
  author_type: "user" | "cm" | "system" | "ai";
  author_cm_id: number | null;
  text: string | null;
  attachments: Attachment[];
  created_at_utc: string;
  deleted_at_utc?: string | null; // менеджер убрал свой ответ
  delivered?: boolean; // false — мессенджер не подтвердил отправку
}

// The comment section is one chat: users' comments interleaved with the answers
// already sent from the panel.
export type CommentStatus = "pending" | "processing" | "accepted";

export interface ChannelComment {
  kind: "comment";
  id: number;
  platform: string;
  external_user_id: string;
  external_username: string | null;
  display_name: string | null;
  text: string | null;
  attachments: Attachment[];
  tournament: string;
  at: string;
  status: CommentStatus;
  ticket_id: number | null;
  ticket_code: string | null;
  ticket_status: TicketStatus | null;
  reaction: string | null; // emoji set on the Telegram message itself
  // Модерация: комментарий убран у людей и/или заменён текстом от бота.
  deleted_at_utc?: string | null;
  // Замена текста больше не делается — поля остались ради уже заменённых
  // раньше комментариев: без них в истории появилась бы необъяснимая дыра.
  replaced_text?: string | null;
  replaced_at_utc?: string | null;
}

export interface CommentReply {
  kind: "reply";
  id: number;
  text: string | null;
  attachments: Attachment[];
  at: string;
  ticket_id: number;
  author_type: "cm" | "system";
  author: string | null;
}

export type CommentFeedItem = ChannelComment | CommentReply;

// Active tournament for the current CM/superuser. Auto-attached to every GET so
// each screen is scoped without threading the value through every call site.
// Initialised from storage so the very first fetch is already scoped correctly.
/** Область просмотра до того, как поднимется TournamentProvider: первые запросы
 *  успевают уйти раньше него. Считается из тех же двух ключей, что и у него —
 *  кампания и, если выбран, турнир внутри неё. Провайдер на монтировании
 *  пересчитает то же самое и заодно отбросит турнир из чужой кампании. */
function storedScope(): string {
  if (typeof localStorage === "undefined") return DEFAULT_SCOPE;
  const campaign = localStorage.getItem(CAMPAIGN_STORAGE_KEY);
  const tournament = localStorage.getItem(TOURNAMENT_STORAGE_KEY);
  // До появления кампаний хранился только турнир — он и остаётся областью,
  // пока провайдер не запишет кампанию рядом.
  if (!campaign) return tournament || DEFAULT_SCOPE;
  if (campaign === ALL_TOURNAMENTS) return ALL_TOURNAMENTS;
  return tournament || campaign;
}

let activeTournament: string = storedScope();

export function setActiveTournament(tournament: string): void {
  activeTournament = tournament;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method || "GET").toUpperCase();
  let url = path;
  if (method === "GET" && path.startsWith("/api/") && !/[?&]tournament=/.test(path)) {
    url += (path.includes("?") ? "&" : "?") + "tournament=" + encodeURIComponent(activeTournament);
  }
  const res = await fetch(url, {
    ...init,
    credentials: "same-origin",
    headers: {
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      ...(init.headers || {}),
    },
  });
  let data: unknown = null;
  try {
    data = await res.json();
  } catch {
    /* empty body */
  }
  if (!res.ok) {
    const detail = (data as { detail?: unknown } | null)?.detail;
    throw new ApiError(res.status, formatApiDetail(detail) || res.statusText || "Ошибка запроса");
  }
  return data as T;
}

function formatApiDetail(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (typeof item === "string") return item;
        if (item && typeof item === "object") {
          const obj = item as { loc?: unknown[]; msg?: unknown };
          const loc = Array.isArray(obj.loc) ? obj.loc.filter((part) => part !== "body").join(".") : "";
          return [loc, obj.msg].filter(Boolean).join(": ");
        }
        return "";
      })
      .filter(Boolean)
      .join("; ");
  }
  return "";
}

// --- Auth ---
/** `code` — одноразовый код из приложения. Нужен ролям, которым он обязателен;
 *  без него сервер отвечает 428, и панель показывает поле для кода. */
export const login = (username: string, password: string, code?: string) =>
  request<SessionUser>("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({ username, password, code: code || null }),
  });

export const logout = () => request<{ ok: boolean }>("/api/auth/logout", { method: "POST" });
export const me = () => request<SessionUser>("/api/auth/me");

// --- Tickets ---
export const listTickets = (scope: TicketScope, q?: string) =>
  request<{ tickets: Ticket[] }>(
    `/api/tickets?scope=${scope}` + (q ? `&q=${encodeURIComponent(q)}` : ""),
  );

export interface TournamentCounters {
  new: number; // untaken tickets ("Новый")
  unread: number; // unseen messages in my active tickets
  // Прочитанные, но неотвеченные дольше порога — те, у кого горят часики
  // «Ждёт ответа». Непрочитанные сюда не входят, чтобы не считать дважды.
  awaiting: number;
  // Непрочитанное только в моих обращениях этого контура — значок вкладки «Мои».
  mine_unread: number;
  actions: number; // new + unread + awaiting — what the tournament toggle shows
}

export interface TicketCounters {
  latest: Record<string, number>; // newest ticket id per contour — drives the chime
  tournaments: Record<string, TournamentCounters>;
  mine_unread: number; // my tickets that have unseen messages
  // Код и контур — чтобы уведомление могло назвать конкретный тикет.
  unread_by_ticket: Record<
    string,
    { unread: number; ticket_code: string | null; tournament: string; carried_over: boolean }
  >;
}

// Every badge in the panel plus the sound alert come from this one poll. Not
// scoped to the active tournament on purpose: the toggle shows both contours.
export const ticketCounters = () => request<TicketCounters>("/api/tickets/counters");

// Вердикт менеджера по черновику ИИ. "accepted" ещё и отправляет его пользователю.
export const decideSuggestion = (
  ticketId: number,
  suggestionId: number,
  outcome: "accepted" | "edited" | "rejected",
) =>
  request<{ ticket: Ticket | null; outcome: string }>(
    `/api/tickets/${ticketId}/suggestion/${suggestionId}`,
    { method: "POST", body: JSON.stringify({ outcome }) },
  );

export const getTicket = (id: number) =>
  request<{
    ticket: Ticket;
    messages: TicketMessage[];
    history: TicketHistoryItem[];
    suggestion: AiSuggestion | null;
  }>(`/api/tickets/${id}`);

/** Убрать свой ответ из переписки — и из чата пользователя тоже. */
export const deleteTicketMessage = (ticketId: number, messageId: number) =>
  request<{ messages: TicketMessage[] }>(`/api/tickets/${ticketId}/messages/${messageId}`, {
    method: "DELETE",
  });

export const claimTicket = (id: number) =>
  request<{ ticket: Ticket }>(`/api/tickets/${id}/claim`, { method: "POST" });

/** Признать обращение флудом: оно уходит из очереди и из статистики. */
export const discardTicket = (id: number) =>
  request<{ ticket: Ticket }>(`/api/tickets/${id}/discard`, { method: "POST" });

/** Вернуть взятое обращение в общий пул (не путать с отказом от флуда). */
export const releaseTicket = (id: number) =>
  request<{ ticket: Ticket }>(`/api/tickets/${id}/release`, { method: "POST" });

export const replyTicket = (id: number, text: string) =>
  request<{ ticket: Ticket }>(`/api/tickets/${id}/reply`, {
    method: "POST",
    body: JSON.stringify({ text }),
  });

export async function replyMedia(id: number, file: File, caption?: string) {
  const form = new FormData();
  form.append("file", file);
  if (caption) form.append("caption", caption);
  // No explicit Content-Type: the browser sets the multipart boundary.
  const res = await fetch(`/api/tickets/${id}/reply-media`, {
    method: "POST",
    credentials: "same-origin",
    body: form,
  });
  let data: unknown = null;
  try {
    data = await res.json();
  } catch {
    /* empty */
  }
  if (!res.ok) throw new ApiError(res.status, (data as { detail?: string })?.detail || "Не удалось отправить файл");
  return data as { ticket: Ticket };
}

// --- History archive (closed tickets, both roles) ---
export interface HistoryTicket {
  id: number;
  ticket_code: string | null;
  platform: string;
  tournament: string;
  source: string | null;
  category: string | null;
  display_name: string | null;
  external_username: string | null;
  first_text: string | null;
  created_at_utc: string;
  closed_at_utc: string | null;
  first_response_at_utc: string | null;
}

export interface HistoryFilters {
  q?: string;
  category?: string;
  platform?: string;
  date_from?: string;
  date_to?: string;
  offset?: number;
}

export function searchHistory(f: HistoryFilters) {
  const p = new URLSearchParams();
  if (f.q) p.set("q", f.q);
  if (f.category) p.set("category", f.category);
  if (f.platform) p.set("platform", f.platform);
  if (f.date_from) p.set("date_from", f.date_from);
  if (f.date_to) p.set("date_to", f.date_to);
  if (f.offset) p.set("offset", String(f.offset));
  return request<{ tickets: HistoryTicket[]; has_more: boolean; categories: string[] }>(
    `/api/tickets/history?${p.toString()}`,
  );
}

// --- Library: canned replies ("script"), knowledge ("regulation") and bot
// instructions ("policy" — never retrieved, always in the AI's system prompt) ---
export type ScriptKind = "script" | "regulation" | "policy";
export type KnowledgeSafety = "auto" | "draft" | "human_only";

export interface Script {
  id: number;
  title: string;
  content: string; // Telegram-safe HTML; U+FFFC marks the image position
  image_media_id: string | null;
  kind: ScriptKind;
  tournament: "all" | "mixer_cup" | "super_mixer";
  source: "any" | "bot_dm" | "channel_comment" | "channel_direct" | "discord";
  topic: "unknown" | "finance" | "authorization" | "gameplay" | "other";
  safety: KnowledgeSafety;
  preview: string;
  updated_at_utc: string;
}

export interface KnowledgeOverview {
  mode: "fts" | "hybrid";
  provider_ready: boolean;
  embedding_provider: string | null;
  embedding_model: string | null;
  chunks_total: number;
  chunks_embedded: number;
  chunks_missing_embeddings: number;
  coverage: number;
  by_safety: Record<KnowledgeSafety, number | undefined>;
  by_topic: Record<Script["topic"], number | undefined>;
  by_tournament: Record<string, number>;
  latest_updated_at_utc: string | null;
}

export interface KnowledgeSearchResult {
  chunk_id: string;
  source_id: number;
  title: string;
  content: string;
  tournament: Script["tournament"];
  source: Script["source"];
  topic: Script["topic"];
  safety: KnowledgeSafety;
  score: number;
  fts_score: number;
  vector_score: number;
}

export interface KnowledgeGraphNode {
  chunk_id: string;
  source_id: number;
  source_kind: ScriptKind;
  title: string;
  tournament: Script["tournament"];
  source: Script["source"];
  topic: Script["topic"];
  safety: KnowledgeSafety;
  chunk_index: number;
  position: number;
  x: number;
  y: number;
  has_embedding: boolean;
}

export interface KnowledgeGraphEdge {
  from: string;
  to: string;
  weight: number;
  kind: "vector" | "metadata";
}

export interface KnowledgeGraph {
  mode: "vector" | "metadata";
  nodes: KnowledgeGraphNode[];
  edges: KnowledgeGraphEdge[];
}

export interface RagEvalCase {
  id: number;
  question: string;
  expected_title: string;
  expected_safety: KnowledgeSafety;
  tournament: Script["tournament"];
  source: Script["source"];
  topic: Script["topic"];
  active: number;
  note: string;
  /** negative — на такой вопрос выдача обязана быть пустой */
  kind: "positive" | "negative";
}

export interface RagEvalResult {
  id: number;
  run_id: number;
  case_id: number;
  question: string;
  tournament: Script["tournament"];
  source: Script["source"];
  topic: Script["topic"];
  passed: boolean;
  expected_title: string;
  expected_safety: KnowledgeSafety;
  top_title: string | null;
  top_safety: KnowledgeSafety | null;
  reason: string;
  /** позиция ожидаемого документа в выдаче; null — не нашёлся вовсе */
  rank: number | null;
  retrieved: Pick<KnowledgeSearchResult, "chunk_id" | "title" | "safety" | "score" | "fts_score" | "vector_score">[];
}

export interface RagEvalRun {
  id: number;
  at_utc: string;
  mode: "fts" | "hybrid";
  total: number;
  passed: number;
  failed: number;
  /** сколько раз нужный документ оказался первым — модель читает выдачу сверху */
  top1: number;
  mrr: number;
  results: RagEvalResult[];
}

interface ScriptSave {
  title: string;
  content: string;
  image_media_id: string | null;
  kind?: ScriptKind;
  tournament?: Script["tournament"];
  source?: Script["source"];
  topic?: Script["topic"];
  safety?: KnowledgeSafety;
}

export const listScripts = (kind?: ScriptKind) =>
  request<{ scripts: Script[] }>(`/api/scripts${kind ? `?kind=${kind}` : ""}`);

export const getKnowledgeOverview = (tournament: Script["tournament"] = "all") =>
  request<KnowledgeOverview>(`/api/scripts/knowledge?tournament=${encodeURIComponent(tournament)}`);

export const rebuildKnowledge = () =>
  request<{ chunks: number }>("/api/scripts/knowledge/rebuild", { method: "POST" });

export const embedKnowledge = () =>
  request<{ embedded: number }>("/api/scripts/knowledge/embed", { method: "POST" });

export const searchKnowledge = (params: {
  q: string;
  tournament?: Script["tournament"];
  source?: Script["source"];
  topic?: Script["topic"];
  limit?: number;
}) => {
  const q = new URLSearchParams({
    q: params.q,
    tournament: params.tournament ?? "all",
    source: params.source ?? "any",
    topic: params.topic ?? "unknown",
    limit: String(params.limit ?? 6),
  });
  return request<{ mode: "fts" | "hybrid"; results: KnowledgeSearchResult[] }>(
    `/api/scripts/knowledge/search?${q.toString()}`,
  );
};

export const getKnowledgeGraph = (params: {
  tournament?: Script["tournament"];
  source?: Script["source"];
  topic?: Script["topic"];
  limit?: number;
}) => {
  const q = new URLSearchParams({
    tournament: params.tournament ?? "all",
    source: params.source ?? "any",
    topic: params.topic ?? "unknown",
    limit: String(params.limit ?? 80),
  });
  return request<KnowledgeGraph>(`/api/scripts/knowledge/graph?${q.toString()}`);
};

export const getRagEval = () =>
  request<{ cases: RagEvalCase[]; latest_run: RagEvalRun | null }>("/api/scripts/knowledge/eval");

export const runRagEval = () =>
  request<{ run: RagEvalRun }>("/api/scripts/knowledge/eval/run", { method: "POST" });

export const createScript = (body: ScriptSave) =>
  request<Script>("/api/scripts", { method: "POST", body: JSON.stringify(body) });

export const updateScript = (id: number, body: ScriptSave) =>
  request<Script>(`/api/scripts/${id}`, { method: "PATCH", body: JSON.stringify(body) });

export async function deleteScript(id: number): Promise<void> {
  const res = await fetch(`/api/scripts/${id}`, { method: "DELETE", credentials: "same-origin" });
  if (!res.ok) throw new ApiError(res.status, "Не удалось удалить скрипт");
}

export async function uploadScriptImage(file: File): Promise<string> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch("/api/scripts/image", { method: "POST", credentials: "same-origin", body: form });
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, (data as { detail?: string })?.detail || "Не удалось загрузить картинку");
  return (data as { media_id: string }).media_id;
}

// Send a whole script (text + optional inline image) to a ticket as a sequence.
export const replyScript = (ticketId: number, scriptId: number) =>
  request<{ ticket: Ticket }>(`/api/tickets/${ticketId}/reply-script`, {
    method: "POST",
    body: JSON.stringify({ script_id: scriptId }),
  });

export const closeTicket = (id: number, category?: string | null) =>
  request<{ ticket: Ticket }>(`/api/tickets/${id}/close`, {
    method: "POST",
    body: JSON.stringify({ category: category ?? null }),
  });

// --- Channel comments moderation ---
export const listComments = () =>
  request<{ messages: CommentFeedItem[]; pending: number }>("/api/comments");

// Sets (or clears, with null) the bot's reaction on the comment in Telegram.
export const reactToComment = (id: number, emoji: string | null) =>
  request<{ comment: ChannelComment }>(`/api/comments/${id}/reaction`, {
    method: "POST",
    body: JSON.stringify({ emoji }),
  });

export const createTicketFromComment = (id: number) =>
  request<{ ticket: Ticket }>(`/api/comments/${id}/ticket`, { method: "POST" });

// --- CM management (superuser) ---
export interface CmAccount {
  id: number;
  username: string;
  display_name: string | null;
  is_active: boolean;
  created_at_utc: string;
  max_sessions: number; // devices allowed to stay logged in; 0 = unlimited
  active_sessions: number;
  password_set_at_utc: string | null;
  /** «cm» — поддержка, «manager» — инвайты. */
  role: Role;
}

export interface CmRosterRow extends CmAccount {
  open_count: number;
  closed_today: number;
  avg_reaction_today_seconds: number | null;
  /** Только у поддержки: рейтинг за всю историю и по всем турнирам. */
  rating?: { average_rating: number | null; rating_count: number };
}

// --- Оценки поддержки (CSAT) ---
/** Агрегат по исходным оценкам. `average_rating` — null, пока оценок нет. */
export interface CsatRating {
  average_rating: number | null;
  rating_count: number;
  rating_sum: number;
  distribution: Record<"1" | "2" | "3" | "4" | "5", number>;
  /** Доля оценок 4–5 — аналитика, не основной рейтинг. */
  positive_percent: number | null;
}

export interface CsatReview {
  id: number;
  survey_id: number;
  score: number;
  comment: string | null;
  comment_at_utc: string | null;
  received_at_utc: string;
  is_valid: boolean;
  excluded_reason: string | null;
  excluded_at_utc: string | null;
  excluded_by_name: string | null;
  ticket_id: number;
  ticket_code: string | null;
  /** false — обращение уже удалено политикой хранения. */
  ticket_exists: boolean;
  platform: string;
  tournament: string;
  closed_at_utc: string;
}

export interface CsatReviewPage {
  reviews: CsatReview[];
  total: number;
  page: number;
  page_size: number;
}

export interface CsatReviewQuery {
  page: number;
  score?: number | null;
  /** Отдельный параметр: общий `tournament` панели на рейтинг не влияет. */
  reviewTournament?: string | null;
  order: "desc" | "asc";
}

export interface CsatEvent {
  id: number;
  event: string;
  actor_user_id: number | null;
  actor_name: string | null;
  details: Record<string, unknown> | null;
  at_utc: string;
}

export interface CsatSettings {
  enabled: boolean;
  discord_vote_minutes: number;
  telegram_vote_minutes: number;
  comment_minutes: number;
  comments_enabled: boolean;
  comment_max_length: number;
  defaults: Omit<CsatSettings, "defaults" | "limits" | "queue">;
  limits: Record<"discord_vote_minutes" | "telegram_vote_minutes" | "comment_minutes" | "comment_max_length", [number, number]>;
  queue: { queued: number; awaiting: number; failed: number; unknown: number; archive_failed: number };
}

export type CsatSettingsPatch = Partial<Omit<CsatSettings, "defaults" | "limits" | "queue">>;

export interface CsatProblem {
  id: number;
  ticket_id: number;
  ticket_code: string | null;
  platform: string;
  tournament: string;
  created_at_utc: string;
  delivery_state: string;
  delivery_attempts: number;
  thread_state: string;
  last_error: string | null;
}

export const getMyRating = () => request<CsatRating>("/api/csat/me");

export const getCmRating = (cmId: number) => request<CsatRating>(`/api/csat/cms/${cmId}`);

export const getCmReviews = (cmId: number, q: CsatReviewQuery) => {
  const params = new URLSearchParams({ page: String(q.page), page_size: "20", order: q.order });
  if (q.score) params.set("score", String(q.score));
  if (q.reviewTournament) params.set("review_tournament", q.reviewTournament);
  return request<CsatReviewPage>(`/api/csat/cms/${cmId}/reviews?${params}`);
};

export const excludeReview = (id: number, reason: string) =>
  request<{ rating: CsatRating }>(`/api/csat/responses/${id}/exclude`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });

export const restoreReview = (id: number, reason: string) =>
  request<{ rating: CsatRating }>(`/api/csat/responses/${id}/restore`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });

export const getReviewEvents = (id: number) =>
  request<{ events: CsatEvent[] }>(`/api/csat/responses/${id}/events`);

export const getCsatSettings = () => request<CsatSettings>("/api/csat/settings");

export const updateCsatSettings = (patch: CsatSettingsPatch) =>
  request<CsatSettings>("/api/csat/settings", { method: "PATCH", body: JSON.stringify(patch) });

export const getCsatProblems = () => request<{ surveys: CsatProblem[] }>("/api/csat/problems");

export const retryCsatSurvey = (id: number) =>
  request<unknown>(`/api/csat/surveys/${id}/retry`, { method: "POST" });

/** Повторить архивирование треда Discord после исчерпания попыток.
 *  `queued: false` — задание уже стояло в очереди, второе не появилось. */
export const retryCsatArchive = (id: number) =>
  request<{ queued: boolean }>(`/api/csat/surveys/${id}/retry-archive`, { method: "POST" });

export type StatsRange = "day" | "week" | "month";

export interface ReactionBucket {
  bucket: string;
  avg_reaction_seconds: number | null;
  count: number;
}

export interface CmStats {
  cm: CmAccount;
  range: StatsRange;
  closed_today: number;
  count: number;
  avg_reaction_seconds: number | null;
  series: ReactionBucket[];
}

export const listCms = () => request<{ cms: CmRosterRow[] }>("/api/cms");

export const getCmStats = (id: number, range: StatsRange) =>
  request<CmStats>(`/api/cms/${id}/stats?range=${range}`);

export const getCmClosedTickets = (id: number, range: "day" | "week") =>
  request<{ tickets: Ticket[] }>(`/api/cms/${id}/tickets?range=${range}`);

// --- AI control panel (superuser) ---
export interface AiMode {
  id: string;
  label: string;
  implemented: boolean; // false → режим сохраняется, но пока работает как classify
}

export interface AiSettings {
  mode: string;
  auto_topics: string[];
  modes: AiMode[];
  topics: { id: string; label: string }[];
  provider_ready: boolean;
  sensitive_topics: string[]; // деньги и доступ — панель предупреждает при выборе
  model: string;
}

export interface AiStats {
  range: StatsRange;
  total: number;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
  series: { bucket: string; count: number }[];
  drafts: { accepted?: number; edited?: number; rejected?: number; pending?: number };
}

/** Определяет ли ИИ темы обращений — от этого зависит фильтр очереди по темам.
 *  Доступно менеджеру, в отличие от полных настроек ИИ. */
export const getTopicsEnabled = () => request<{ enabled: boolean }>("/api/ai/topics-enabled");

/** Открытый ключ VAPID. Пустой — push на сервере не настроен. */
export const getPushKey = () => request<{ key: string; enabled: boolean }>("/api/push/key");

export const subscribePush = (subscription: PushSubscriptionJSON) =>
  request<{ ok: boolean }>("/api/push/subscribe", {
    method: "POST",
    body: JSON.stringify(subscription),
  });

export const getAiSettings = () => request<AiSettings>("/api/ai/settings");

export const updateAiSettings = (mode: string, auto_topics: string[]) =>
  request<AiSettings>("/api/ai/settings", {
    method: "PATCH",
    body: JSON.stringify({ mode, auto_topics }),
  });

export const getAiStats = (range: StatsRange) => request<AiStats>(`/api/ai/stats?range=${range}`);

// --- Aggregate stats ---
export interface OverviewStats {
  open: number;
  unassigned: number;
  assigned: number;
  closed_today: number;
  avg_reaction_today_seconds: number | null;
}

export interface MyStats {
  // Считается за открытую смену, а не по календарным суткам.
  shift_open: boolean;
  shift_started_at_utc: string | null;
  open_count: number;
  closed_shift: number;
  avg_reaction_shift_seconds: number | null;
}

// --- Смены ---
export interface ShiftSlots {
  total: number;   // 0 — без ограничения
  taken: number;
  free: number | null;  // null при total = 0
}

export interface ShiftMember {
  cm_id: number;
  display_name: string | null;
  username: string;
  opened_at_utc: string;
}

/** Отчёт, который менеджер получает при закрытии смены. */
export interface ShiftReport {
  opened_at_utc: string;
  closed_at_utc: string;
  duration_seconds: number;
  claimed: number;
  answered: number;
  closed: number;
  avg_reaction_seconds: number | null;
  worst_reaction_seconds: number | null;
  // Итог по SLA (регламент §8). У смен, закрытых до его появления, поля нет.
  kpi?: {
    total: number;
    passed: number;
    percent: number | null;
    failed_first_response: number;
    failed_resolution: number;
    failures: KpiFailure[];
  };
  // Доли по порогам времени реакции: target / warn / over.
  by_reaction: { key: string; label: string; count: number }[];
  by_source: { key: string; label: string; count: number }[];
  by_topic: { key: string; label: string; count: number }[];
  // Тот же отчёт, посчитанный отдельно по каждому контуру. Считается при
  // закрытии смены: позже собрать нечем. У старых смен поля нет — фильтр
  // контура для них не показываем.
  by_tournament?: Record<string, ShiftReport>;
  open_tails: {
    id: number;
    ticket_code: string | null;
    display_name: string | null;
    status: TicketStatus;
    last_activity_at_utc: string;
  }[];
}

export interface CmShift {
  id: number;
  cm_id: number;
  display_name?: string | null;
  username?: string;
  opened_at_utc: string;
  closed_at_utc: string | null;
  auto_closed: boolean;
  report: ShiftReport | null;
}

export interface ShiftRoster {
  slots: ShiftSlots;
  on_shift: ShiftMember[];
  my_shift: { id: number; opened_at_utc: string } | null;
  observer: boolean;
  // Сколько обращений уйдёт смещику при закрытии смены — по всем контурам.
  my_open_tickets: number;
}

// --- Статистика по сменам: KPI и выплаты (регламент §8) ---
export interface KpiFailure {
  ticket_id: number;
  ticket_code: string | null;
  // Контур: коды, выданные до починки нумерации, повторяются в обоих турнирах.
  // У смен, закрытых до этого, поля нет.
  tournament?: string | null;
  reaction_seconds: number;
  resolution_seconds: number | null;
  first_response_ok: boolean;
  resolution_ok: boolean;
  passed: boolean;
}

export interface ShiftPayout {
  share: number;          // доля ставки по KPI
  base_rub: number;
  high_load: boolean;
  bonus_rub: number;
  total_rub: number;
  sla_breach: boolean;    // KPI ниже 80%
}

export interface ShiftStatsRow {
  id: number;
  cm_id: number;
  display_name: string | null;
  username: string | null;
  opened_at_utc: string;
  closed_at_utc: string;
  auto_closed: boolean;
  duration_seconds: number | null;
  claimed: number;
  answered: number;
  closed: number;
  avg_reaction_seconds: number | null;
  worst_reaction_seconds: number | null;
  kpi_percent: number | null;
  kpi_total: number;
  kpi_passed: number;
  failed_first_response: number;
  failed_resolution: number;
  payout: ShiftPayout;
  kpi_available: boolean;
}

export interface CmPayrollRow {
  cm_id: number;
  display_name: string | null;
  username: string | null;
  shifts: number;
  claimed: number;
  closed: number;
  kpi_total: number;
  kpi_passed: number;
  kpi_percent: number | null;
  payout_rub: number;
  high_load_shifts: number;
  breaches: number;
  consecutive_breaches: number;
  warning: "warning" | "final_warning" | "termination" | null;
  warning_label: string | null;
}

/** Ступень шкалы выплаты: от какого KPI платится какая доля ставки. */
export interface PayoutTier {
  percent: number;
  share: number;
}

export interface PayrollSettings {
  rate_rub: number;
  bonus_rub: number;
  high_load_tickets: number;
  below_share: number;
  // Пороги SLA задаются супервайзером: по ним считаются и KPI, и деньги.
  first_response_seconds: number;
  resolution_seconds: number;
  borderline_seconds: number;
  breach_percent: number;
  payout_tiers: PayoutTier[];
  /** Эталон отклика на проверку вовлечённости. */
  engagement_target_seconds: number;
}

export interface ShiftStats {
  shifts: ShiftStatsRow[];
  by_cm: CmPayrollRow[];
  totals: {
    shifts: number;
    cms: number;
    claimed: number;
    closed: number;
    kpi_total: number;
    kpi_passed: number;
    kpi_percent: number | null;
    payout_rub: number;
    high_load_shifts: number;
    breach_shifts: number;
    breach_percent: number;
  };
  settings: PayrollSettings;
  period: { key: string; since_utc: string; until_utc: string };
}

export type StatsPeriod = "week" | "month" | "quarter";

// --- Журнал SLA: гибкие срезы ---
export type SlaVerdict = "passed" | "failed_first" | "failed_resolution" | "failed_both" | "unanswered";

export interface SlaFilters {
  period: StatsPeriod | "custom";
  since?: string;   // YYYY-MM-DD, только для period=custom
  until?: string;
  group?: string;   // измерение разбивки
  cm_ids?: number[];
  tournaments?: string[];
  sources?: string[];
  topics?: string[];
  verdicts?: SlaVerdict[];
  borderline?: boolean;
  ai_handled?: boolean;
}

export interface SlaTicket {
  ticket_id: number;
  ticket_code: string | null;
  display_name: string | null;
  cm_id: number;
  cm_name: string | null;
  tournament: string | null;
  source: string | null;
  platform: string | null;
  topic: string | null;
  verdict: SlaVerdict;
  borderline: number;
  reaction_seconds: number | null;
  resolution_seconds: number | null;
  first_response_at_utc: string | null;
  shift_closed_at_utc: string;
}

export interface SlaSlice {
  key: string | number | null;
  label: string;
  count: number;
  kpi_percent: number | null;
}

export interface SlaStats {
  totals: {
    tickets: number; answered: number; kpi_percent: number | null; passed: number;
    borderline: number; unanswered: number; failed_first: number; failed_resolution: number;
    avg_reaction_seconds: number | null; median_reaction_seconds: number | null;
    avg_resolution_seconds: number | null; cms: number;
  };
  by_verdict: SlaSlice[];
  breakdown: SlaSlice[];
  histogram: { label: string; count: number; over_sla: boolean }[];
  heatmap: { weekday: number; weekday_label: string; hour: number; count: number; kpi_percent: number | null }[];
  series: { date: string; count: number; kpi_percent: number | null }[];
  comparison: Record<string, { now: number | null; before: number | null; delta: number | null }>;
  sla: { first_response_seconds: number; resolution_seconds: number };
  period: { key: string; since_utc: string; until_utc: string };
  group: string;
}

export interface SlaOptions {
  cms: { id: number; name: string }[];
  tournaments: string[];
  sources: string[];
  topics: string[];
  verdicts: Record<SlaVerdict, string>;
}

/** Фильтры в строку запроса. Пустые не отправляем — иначе адрес превращается
 *  в кашу, а сервер всё равно их игнорирует. */
export function slaQuery(filters: SlaFilters): string {
  const params = new URLSearchParams({ period: filters.period });
  if (filters.since) params.set("since", filters.since);
  if (filters.until) params.set("until", filters.until);
  if (filters.group) params.set("group", filters.group);
  const lists: [string, (string | number)[] | undefined][] = [
    ["cm_ids", filters.cm_ids], ["tournaments", filters.tournaments],
    ["sources", filters.sources], ["topics", filters.topics], ["verdicts", filters.verdicts],
  ];
  for (const [key, value] of lists) if (value?.length) params.set(key, value.join(","));
  for (const key of ["borderline", "ai_handled"] as const) {
    if (filters[key] !== undefined) params.set(key, filters[key] ? "1" : "0");
  }
  return params.toString();
}

export const getSlaStats = (filters: SlaFilters) =>
  request<SlaStats>(`/api/stats/sla?${slaQuery(filters)}`);
export const getSlaTickets = (filters: SlaFilters) =>
  request<{ tickets: SlaTicket[]; verdicts: Record<SlaVerdict, string> }>(
    `/api/stats/sla/tickets?${slaQuery(filters)}`,
  );
export const getSlaOptions = () => request<SlaOptions>("/api/stats/sla/options");
export const slaExportUrl = (filters: SlaFilters) => `/api/stats/sla/export?${slaQuery(filters)}`;
export const rebuildSlaLedger = () =>
  request<{ rows: number }>("/api/stats/sla/rebuild", { method: "POST" });

export const getShiftStats = (period: StatsPeriod, cmId?: number) =>
  request<ShiftStats>(`/api/stats/shifts?period=${period}` + (cmId ? `&cm_id=${cmId}` : ""));
export const getPayrollSettings = () => request<PayrollSettings>("/api/stats/payroll-settings");
/** Частичное сохранение: не присланное поле остаётся прежним.
 *  При изменении порогов SLA сервер сам пересобирает журнал и возвращает,
 *  сколько строк пересчитал. */
export const setPayrollSettings = (payload: Partial<PayrollSettings>) =>
  request<PayrollSettings & { rebuilt_rows?: number }>("/api/stats/payroll-settings", {
    method: "PATCH",
    body: JSON.stringify(payload),
  });

/** Убрать комментарий пользователя под постом — и в Telegram тоже. */
export const deleteComment = (commentId: number) =>
  request<{ comment: ChannelComment }>(`/api/comments/${commentId}`, { method: "DELETE" });

// --- Проверки вовлечённости ---
export interface EngagementCheck {
  id: number;
  asked_at_utc: string;
}

export interface EngagementCmRow {
  cm_id: number;
  display_name: string | null;
  username: string | null;
  checks: number;
  answered: number;
  ignored: number;
  over_target: number;
  avg_seconds: number | null;
  worst_seconds: number | null;
}

export interface EngagementStats {
  by_cm: EngagementCmRow[];
  totals: {
    checks: number;
    answered: number;
    ignored: number;
    avg_seconds: number | null;
    over_target: number;
    target_seconds: number;
  };
}

export const getEngagementCheck = () =>
  request<{ check: EngagementCheck | null; prompt: string; target_seconds: number }>(
    "/api/engagement/pending",
  );
export const ackEngagementCheck = (id: number) =>
  request<{ check: EngagementCheck }>(`/api/engagement/${id}/ack`, { method: "POST" });
export const getEngagementStats = (filters: SlaFilters) =>
  request<EngagementStats>(`/api/stats/engagement?${slaQuery(filters)}`);

export const getShiftSlots = () => request<ShiftSlots>("/api/shift/slots");
export const getShiftRoster = () => request<ShiftRoster>("/api/shift/roster");
export const openShift = () =>
  request<{ shift: CmShift; slots: ShiftSlots }>("/api/shift/open", { method: "POST" });
export const closeShift = () =>
  request<{ shift: CmShift; slots: ShiftSlots }>("/api/shift/close", { method: "POST" });
export const getShiftHistory = (cmId?: number) =>
  request<{ shifts: CmShift[] }>("/api/shift/history" + (cmId ? `?cm_id=${cmId}` : ""));
export const setShiftSlots = (total: number) =>
  request<ShiftSlots>("/api/shift/slots", { method: "PATCH", body: JSON.stringify({ total }) });

export const getOverviewStats = () => request<OverviewStats>("/api/overview/stats");
export const getMyStats = () => request<MyStats>("/api/me/stats");

// --- Registration requests ---
export type RegistrationStatus = "pending" | "approved" | "rejected";

export interface RegistrationRequest {
  id: number;
  platform: string;
  external_user_id: string;
  external_username: string | null;
  display_name: string | null;
  created_at_utc: string;
  status: RegistrationStatus;
  // Заполнены только у обработанных заявок.
  decided_at_utc: string | null;
  decided_by: string | null;
}

export interface RegistrationDecision {
  ok: boolean;
  id: number;
  status: string | null;
  already_decided: boolean; // true → another CM decided first (collision)
  decided_by_cm_id?: number | null;
}

export const listRegistrations = (status: RegistrationStatus = "pending") =>
  request<{ requests: RegistrationRequest[] }>(`/api/registrations?status=${status}`);

export const approveRegistration = (id: number) =>
  request<RegistrationDecision>(`/api/registrations/${id}/approve`, { method: "POST" });

export const rejectRegistration = (id: number) =>
  request<RegistrationDecision>(`/api/registrations/${id}/reject`, { method: "POST" });

/** `role` — «cm» (поддержка) или «manager» (инвайты и рассылки). */
export const createCm = (
  username: string, password: string, display_name: string,
  role: "cm" | "manager" | "analyst" | "judge" = "cm",
) =>
  request<CmAccount>("/api/cms", {
    method: "POST",
    body: JSON.stringify({ username, password, display_name, role }),
  });

export const updateCm = (
  id: number,
  patch: { is_active?: boolean; new_password?: string; max_sessions?: number },
) => request<CmAccount>(`/api/cms/${id}`, { method: "PATCH", body: JSON.stringify(patch) });

// The password is stored as a hash — the server can only show a freshly set one,
// and only in this response.
export const resetCmPassword = (id: number) =>
  request<{ password: string; cm: CmAccount }>(`/api/cms/${id}/password`, { method: "POST" });

export const resetCmSessions = (id: number) =>
  request<{ dropped: number; cm: CmAccount }>(`/api/cms/${id}/sessions`, { method: "DELETE" });

// --- Инвайты: промокоды, по которым игроки регистрируются в турнире ---
export interface Invite {
  id: number;
  code: string;
  note: string | null;
  is_active: boolean;
  created_at_utc: string;
  manager_id: number;
  manager_name: string | null;
  /** Сколько заявок пришло по коду и сколько из них одобрено. */
  used: number;
  approved: number;
  /** Одноразовый: сработал — и погас. */
  redeemed_at_utc: string | null;
  /** Код скопировали и отправили человеку, но он им ещё не воспользовался. */
  handed_out_at_utc: string | null;
  guest_name: string | null;
  guest_status: string | null;
}

export interface InviteRegistration {
  id: number;
  platform: string;
  external_username: string | null;
  display_name: string | null;
  status: string;
  registered_at_utc: string;
}

/** Сводка по состояниям кодов — то, ради чего маркетинг открывает панель. */
export interface InviteSummary {
  total: number;
  free: number;
  handed_out: number;
  redeemed: number;
  disabled: number;
  pending: number;
}

/** Состояния, по которым фильтруется список кодов. */
export type InviteStatus = "" | "free" | "handed_out" | "redeemed" | "disabled";

export const getInviteSummary = () => request<InviteSummary>("/api/invites/summary");

/** Пачка кодов сразу: раздают поштучно, а заводят десятками. */
export const createInvitesBulk = (count: number, note?: string) =>
  request<{ invites: Invite[]; created: number }>("/api/invites/bulk", {
    method: "POST",
    body: JSON.stringify({ count, note }),
  });

/** Взять следующий невыданный код. Он сразу помечается выданным, поэтому
 *  повторное нажатие даёт уже другой — одно приглашение не уйдёт двоим. */
export const takeNextInvite = () =>
  request<Invite>("/api/invites/next", { method: "POST" });

export const listInvites = (status: InviteStatus = "") =>
  request<{ invites: Invite[] }>("/api/invites" + (status ? `?status=${status}` : ""));

/** Адрес выгрузки кодов списком. Файл собирает сервер: на экране видны только
 *  последние три сотни, и выгрузка из них теряла бы остальные. */
export const inviteExportUrl = (status: InviteStatus = "") =>
  "/api/invites/export.txt" + (status ? `?status=${status}` : "");

export const createInvite = (body: { code?: string; note?: string; manager_id?: number }) =>
  request<Invite>("/api/invites", { method: "POST", body: JSON.stringify(body) });

export const setInviteActive = (id: number, is_active: boolean) =>
  request<Invite>(`/api/invites/${id}`, {
    method: "PATCH",
    body: JSON.stringify({ is_active }),
  });

export const listInviteRegistrations = (id: number) =>
  request<{ registrations: InviteRegistration[] }>(`/api/invites/${id}/registrations`);

/** Адрес картинки-купона. Отдаётся сервером, поэтому и копируется как файл. */
export const inviteCouponUrl = (id: number) => `/api/invites/${id}/coupon.png`;

export const listInviteManagers = () =>
  request<{ managers: { id: number; name: string; is_active: boolean }[] }>(
    "/api/invites/managers/list",
  );

// --- Рассылки: одно сообщение многим игрокам ---
export interface Broadcast {
  id: number;
  text: string;
  /** «text» — просто сообщение, «invite» — персональный купон каждому. */
  kind: "text" | "invite";
  audience: string;
  audience_label: string;
  tournament: string;
  status: "draft" | "sending" | "done";
  total: number;
  sent: number;
  failed: number;
  author_name: string | null;
  created_at_utc: string;
  finished_at_utc: string | null;
}

export interface BroadcastPreview {
  /** Сколько ников в списке и скольким из них есть куда писать. */
  total: number;
  found: number;
  /** Ники, которые ни разу не писали в сообщения сообщества. */
  missing: string[];
  kind: string;
  /** Сколько кодов уже свободно и сколько придётся создать под рассылку. */
  free_codes: number;
  codes_to_create: number;
  sample: { display_name: string | null; external_username: string | null }[];
}

export interface BroadcastFailure {
  id: number;
  display_name: string | null;
  external_username: string | null;
  external_user_id: string;
  error: string | null;
}

/** Сколько человек получит сообщение — до отправки: отозвать её нельзя. */
export const previewBroadcast = (text: string, usernames: string, kind = "text") =>
  request<BroadcastPreview>("/api/broadcasts/preview", {
    method: "POST",
    body: JSON.stringify({ text, usernames, kind }),
  });

export const sendBroadcast = (text: string, usernames: string, kind = "text") =>
  request<Broadcast>("/api/broadcasts", {
    method: "POST",
    body: JSON.stringify({ text, usernames, kind }),
  });

export const listBroadcasts = () => request<{ broadcasts: Broadcast[] }>("/api/broadcasts");

export const getBroadcast = (id: number) =>
  request<Broadcast & { failures: BroadcastFailure[] }>(`/api/broadcasts/${id}`);

// --- Сверка игрока с верификацией (роль аналитика) ---

/** Результат сверки. Персональных данных не несёт — только идентификаторы. */
export interface KycMatch {
  nickname: string;
  found: boolean;
  verified: boolean;
  reason: string;
  /** Человеческое объяснение, почему не нашли: без него остаётся гадать. */
  explanation: string;
  steam_id64: string | null;
  applicant_id: string | null;
  review_answer: string | null;
  review_status: string | null;
  level_name: string | null;
  source: string | null;
  /** Прочие попытки того же игрока — решение может быть не единственным. */
  other_attempts: number;
  player: { nickname?: string; steam_id?: string; mmr?: number };
}

export interface KycDocument {
  type: string | null;
  number: string | null;
  country: string | null;
  issued: string | null;
  valid_until: string | null;
}

export interface KycImage {
  kind: string;
  type: string | null;
  image_id: string;
}

/** Паспортные данные. Приходят с сервера на лету и нигде не сохраняются. */
export interface KycIdentity {
  applicant_id: string;
  inspection_id: string | null;
  first_name: string | null;
  last_name: string | null;
  dob: string | null;
  country: string | null;
  email: string | null;
  /** Кошелёк PayCash из анкеты: по нему платят призовые, и аналитику он нужен
   *  рядом с человеком, а не отдельным запросом. */
  wallet: string | null;
  review_answer: string | null;
  review_status: string | null;
  level_name: string | null;
  documents: KycDocument[];
  images: KycImage[];
  /** Данные из выгрузки прежней платформы, а не живая проверка. */
  archived?: boolean;
}

export interface KycLookup {
  id: number;
  user_id: number;
  action: string;
  nickname: string | null;
  steam_id64: string | null;
  applicant_id: string | null;
  image_id: string | null;
  result: string;
  /** Область выборки — заполняется у выгрузки: «271 строк · контур mixer_cup». */
  details: string | null;
  at_utc: string;
}

export const matchPlayer = (nickname: string) =>
  request<KycMatch>(`/api/kyc/match?nickname=${encodeURIComponent(nickname)}`);

export const getApplicant = (applicantId: string) =>
  request<KycIdentity>(`/api/kyc/applicant/${encodeURIComponent(applicantId)}`);

/** Ссылка на скан. Идёт через наш сервер: проверка роли и запись в журнал. */
export const documentImageUrl = (applicantId: string, imageId: string) =>
  `/api/kyc/applicant/${encodeURIComponent(applicantId)}/image/${encodeURIComponent(imageId)}`;

export const kycAudit = (limit = 200) =>
  request<{ lookups: KycLookup[] }>(`/api/kyc/audit?limit=${limit}`);

export const myKycAudit = () => request<{ lookups: KycLookup[] }>("/api/kyc/my-audit");

/** Состояние раздела и индекса связок: пустой индекс объясняет пустой поиск. */
export interface KycStatus {
  configured: boolean;
  total: number;
  players: number;
  verified: number;
}

export const kycStatus = () => request<KycStatus>("/api/kyc/status");


// --- Второй фактор ---

export interface TotpSetup {
  secret: string;
  uri: string;
  /** data:image/png — QR для приложения. null, если рисовать нечем: тогда
   *  секрет вводят в приложение буквами. */
  qr: string | null;
}

export const setupTotp = () => request<TotpSetup>("/api/auth/totp/setup", { method: "POST" });

export const confirmTotp = (code: string) =>
  request<{ ok: boolean }>("/api/auth/totp/confirm", {
    method: "POST",
    body: JSON.stringify({ code }),
  });

/** Сброс привязки супервайзером — единственный путь при утере телефона. */
export const resetTotp = (cmId: number) =>
  request<{ ok: boolean; dropped_sessions: number }>(`/api/cms/${cmId}/totp/reset`, {
    method: "POST",
  });

/** Строка списка игроков. Персональных данных не несёт — только идентификаторы
 *  и статус проверки; паспорт открывается отдельным обращением. */
export interface KycPlayer {
  nickname: string | null;
  steam_id64: string;
  mmr: number | null;
  tournament_id: number | null;
  tournament_name: string | null;
  tournament_status: string | null;
  applicant_id: string | null;
  review_answer: string | null;
  review_status: string | null;
  source: string | null;
  /** Кошелёк PayCash из анкеты: по нему ищут наравне со Steam ID. */
  wallet: string | null;
  /** verified — проверку прошёл; rejected — отказ; pending — идёт;
   *  unlinked — заявку сопоставить не удалось (это не то же, что «не проверен»);
   *  invalid_steam — на платформе вместо Steam ID мусор, сопоставлять нечем;
   *  archive — проверен на прежней платформе, данные из выгрузки. Отдельно от
   *  `verified` намеренно: это снимок на дату переезда, а не живая проверка. */
  status: KycPlayerStatus;
}

export type KycPlayerStatus =
  | "verified" | "rejected" | "pending" | "unlinked" | "invalid_steam" | "archive";

/** Проверенный человек, которого нет ни в одном доступном составе.
 *
 *  API турниров отдаёт только идущие, завершённые скрывает — без этого списка
 *  такой человек не виден в панели нигде. */
export interface KycOutsidePlayer {
  steam_id64: string;
  applicant_id: string;
  review_answer: string | null;
  review_status: string | null;
  status: KycPlayerStatus;
  source: string | null;
  created_at: string | null;
  archived: boolean;
}

/** Почему проверку не привязать к игроку. Причины разделены, а не свалены в
 *  «что-то не так со Steam ID»: чинятся они по-разному. */
export type SteamMismatchReason = "missing" | "malformed" | "unknown";

export interface SteamMismatchRow {
  source: "didit" | "archive";
  id: string;
  steam_raw: string | null;
  reason: SteamMismatchReason;
  wallet: string | null;
  status: "verified" | "archive";
  created_at: string | null;
}

export function getSteamMismatch() {
  return request<{
    rows: SteamMismatchRow[];
    counts: Record<SteamMismatchReason, number>;
    total: number;
  }>("/api/kyc/steam-mismatch");
}

export function getKycOutside() {
  return request<{ players: KycOutsidePlayer[] }>("/api/kyc/outside");
}

/** Найденный по кошельку или Steam ID — в том числе вне составов турниров. */
export interface KycFound extends KycOutsidePlayer {
  wallet: string | null;
  nickname: string | null;
  in_tournament: boolean;
}

/** Ответ судье: проверен человек или нет.
 *
 *  Полей ровно семь, и это предел роли, а не текущая полнота: паспортных
 *  данных судья не видит. Сервер собирает строку из идентификаторов и
 *  проверяет набор ключей тестом — расширить его здесь, в типе, не выйдет.
 */
export interface VerificationCheck {
  /** Что именно спросили — судья сверяет свой список построчно. */
  query: string;
  found: boolean;
  nickname: string | null;
  steam_id64: string | null;
  wallet: string | null;
  verified: boolean;
  /** `archive` — проверен на прежней платформе: тоже «да», но иной свежести. */
  status: KycPlayerStatus;
}

/** Проверить список сразу: судья сверяет состав, а не игрока за игроком.
 *
 *  Контур не передаётся намеренно — судья ищет по всем турнирам. Человек мог
 *  проходить проверку в другом контуре, и «не найден» из-за тумблера было бы
 *  ложным ответом на вопрос о личности.
 */
export function checkVerification(queries: string[]) {
  return request<{ results: VerificationCheck[] }>("/api/kyc/check", {
    method: "POST",
    body: JSON.stringify({ queries }),
  });
}

/** Строка списка игроков для судьи: те же поля, что в ответе проверки,
 *  плюс турнир — по нему судья фильтрует у себя на экране. */
export interface RosterPlayer {
  nickname: string | null;
  steam_id64: string;
  wallet: string | null;
  tournament_id: number | null;
  tournament_name: string | null;
  contour: string | null;
  verified: boolean;
  status: KycPlayerStatus;
}

/** Все игроки со статусами — вторая вкладка судьи.
 *
 *  Контур не передаётся: сервер отдаёт все турниры сразу, а режет их фильтр на
 *  экране. Так он отзывается мгновенно и не зависит от переключателя в шапке,
 *  которого у судьи нет.
 */
/** Селфи проверенного игрока, с водяным знаком смотрящего. Только по кнопке:
 *  каждый просмотр пишется в журнал. Забираем сами, а не ссылкой в <img>, чтобы
 *  показать понятную причину, если фото нет. */
export async function getSelfie(steamId64: string): Promise<Blob> {
  const res = await fetch(`/api/kyc/selfie/${encodeURIComponent(steamId64)}`, {
    credentials: "same-origin",
  });
  if (!res.ok) {
    const detail = await res.json().catch(() => null);
    throw new ApiError(res.status, detail?.detail || `Ошибка ${res.status}`);
  }
  return res.blob();
}

export function getJudgeRoster() {
  return request<{ players: RosterPlayer[] }>("/api/kyc/roster");
}

export function findKyc(q: string) {
  return request<{ players: KycFound[] }>(`/api/kyc/find?q=${encodeURIComponent(q)}`);
}

/** Турнир платформы. `total` может быть нулём — турнир на стадии редукциона
 *  ещё не набрал состав, и это осмысленный ответ, а не повод его прятать. */
export interface KycTournament {
  id: number | null;
  name: string | null;
  status: string | null;
  total: number;
}

export interface KycPlayersPage {
  players: KycPlayer[];
  total: number;
  counts: Record<string, number>;
  tournaments: KycTournament[];
}

export const listPlayers = () => request<KycPlayersPage>("/api/kyc/players");

/** Ссылка на выгрузку. Прямая ссылка, а не fetch: файл отдаёт браузер, а
 *  cookie сессии уезжает сама (same-origin).
 *
 *  Две формы, обе по строке на человека. Без `full` — краткая: ФИО, серия и
 *  номер, документ, только по прошедшим верификацию. С `full` — все строки
 *  таблицы и всё, что о человеке известно; паспортные колонки заполняются
 *  только у проверенных. Обе содержат персональные данные, поэтому каждое
 *  скачивание пишется в журнал обращений. */
export function exportCsvUrl(params: Record<string, string | number | null | undefined>): string {
  return `/api/kyc/export.csv?${csvQuery(params)}`;
}

/** Выгрузка «проверены в Didit, но не в составе». Отдельная от общей: та
 *  строится от составов турниров и таких людей не показывает вовсе. */
export function exportOutsideCsvUrl(
  params: Record<string, string | number | null | undefined>,
): string {
  return `/api/kyc/export-outside.csv?${csvQuery(params)}`;
}

function csvQuery(params: Record<string, string | number | null | undefined>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== "") query.set(key, String(value));
  }
  return query.toString();
}

// --- Вопросы судьям ---
export type JudgeRequestStatus = "open" | "answered" | "cancelled";

export interface JudgeAnswer {
  id: number;
  judge_id: number;
  judge_name: string | null;
  /** Автор ответа отключён — подтвердить замечание может замещающий судья. */
  judge_active?: number | boolean | null;
  answer_text: string;
  created_at_utc: string;
}

export interface JudgeRemark {
  id: number;
  judge_answer_id: number;
  source: "telegram";
  author_display_name: string | null;
  remark_text: string;
  status: "new" | "acknowledged";
  created_at_utc: string;
  delegate_judge_id?: number | null;
  acknowledged_as?: "author" | "delegate" | "substitute" | null;
}

export interface JudgeRequest {
  id: number;
  ticket_id: number;
  ticket_code: string | null;
  tournament: string;
  cm_id: number;
  cm_name?: string | null;
  parent_request_id: number | null;
  round: number;
  /** Сквозной номер самостоятельного вопроса в тикете. */
  question_no: number | null;
  /** 0 — сам вопрос, 1, 2 … — уточнения к нему. */
  clarification_no: number;
  /** Очередь судьи: этот судья вопрос ещё не открывал. */
  is_new?: number | boolean;
  question_text: string;
  status: JudgeRequestStatus;
  created_at_utc: string;
  answered_at_utc: string | null;
  cancelled_at_utc: string | null;
  cancellation_reason: string | null;
  /** Ожидание судьи: до ответа/отмены, у открытого — до сейчас. */
  waited_seconds: number;
  answer: JudgeAnswer | null;
  remarks: JudgeRemark[];
  unread?: number;
  remarks_new?: number;
  remarks_total?: number;
}

export interface JudgeTicketContext {
  id: number;
  ticket_code: string | null;
  tournament: string;
  platform: string;
  source: string | null;
  status: TicketStatus | "discarded";
  display_name: string | null;
  external_username: string | null;
  created_at_utc: string;
  closed_at_utc: string | null;
  messages: {
    id: number;
    direction: "in" | "out";
    author_type: "user" | "cm" | "system" | "ai";
    text: string | null;
    created_at_utc: string;
    attachments: { type: string; file_name?: string; duration?: number }[];
  }[];
}

export interface JudgeRequestDetail {
  request: JudgeRequest;
  thread: JudgeRequest[];
  events: { id: number; event: string; actor_name: string | null; at_utc: string; details: Record<string, unknown> | null }[];
  publications: { kind: string; state: string; last_error: string | null; sent_at_utc: string | null }[];
  /** null — обращение удалено по сроку хранения, история вопроса осталась. */
  ticket: JudgeTicketContext | null;
}

export interface JudgeNotification {
  id: number;
  kind: "question" | "answer" | "remark" | "clarify" | "cancelled" | "overdue";
  judge_request_id: number;
  judge_remark_id: number | null;
  ticket_id: number | null;
  ticket_code: string | null;
  tournament: string;
  question_text: string;
  created_at_utc: string;
  read_at_utc: string | null;
}

export interface TimeBreakdown {
  ticket_open: boolean;
  lifetime_seconds: number;
  judge_wait_seconds: number;
  net_seconds: number;
  open_pauses: number;
  provisional: boolean;
}

export interface JudgeSettings {
  enabled: boolean;
  telegram_enabled: boolean;
  chats: Record<string, { chat_id: string; thread_id: number | null }>;
  remark_allowlist: string[];
  overdue_minutes: number;
  overdue_notify: boolean;
  /** off | mock | live — задаётся окружением сервера, не панелью. */
  transport_mode: "off" | "mock" | "live";
  overdue_limits: [number, number];
  problems: { id: number; kind: string; state: string; ticket_code: string | null; last_error: string | null }[];
}

export type JudgeSettingsPatch = Partial<Pick<JudgeSettings,
  "enabled" | "telegram_enabled" | "chats" | "remark_allowlist" | "overdue_minutes" | "overdue_notify">>;

export type JudgeQueueView = "new" | "open" | "answered" | "remarks" | "all";

/** Ключ повтора: один на открытую форму — двойной клик даёт тот же вопрос. */
export const newIdempotencyKey = () =>
  `jq-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;

export const getTicketJudgeRequests = (ticketId: number) =>
  request<{ requests: JudgeRequest[]; enabled: boolean }>(`/api/tickets/${ticketId}/judge-requests`);

export const askJudges = (ticketId: number, question: string, idempotencyKey: string) =>
  request<{ request: JudgeRequest; created: boolean }>(`/api/tickets/${ticketId}/judge-requests`, {
    method: "POST",
    body: JSON.stringify({ question, idempotency_key: idempotencyKey }),
  });

export const clarifyJudgeRequest = (requestId: number, question: string, idempotencyKey: string) =>
  request<{ request: JudgeRequest; created: boolean }>(`/api/judge-requests/${requestId}/clarify`, {
    method: "POST",
    body: JSON.stringify({ question, idempotency_key: idempotencyKey }),
  });

export const cancelJudgeRequest = (requestId: number, reason: string) =>
  request<{ request: JudgeRequest }>(`/api/judge-requests/${requestId}/cancel`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });

export const getTicketTimeBreakdown = (ticketId: number) =>
  request<TimeBreakdown>(`/api/tickets/${ticketId}/time-breakdown`);

export const getJudgeQueue = (view: JudgeQueueView, tournament: string | null, order: "desc" | "asc") => {
  const params = new URLSearchParams({ view, order });
  if (tournament) params.set("request_tournament", tournament);
  return request<{ requests: JudgeRequest[] }>(`/api/judge-requests?${params}`);
};

export const getJudgeRequest = (id: number) => request<JudgeRequestDetail>(`/api/judge-requests/${id}`);

export const answerJudgeRequest = (id: number, answer: string) =>
  request<{ request: JudgeRequest }>(`/api/judge-requests/${id}/answer`, {
    method: "POST",
    body: JSON.stringify({ answer }),
  });

export const acknowledgeRemark = (id: number) =>
  request<{ acknowledged: boolean }>(`/api/judge-remarks/${id}/acknowledge`, { method: "POST" });

export const getJudgeNotifications = () =>
  request<{ notifications: JudgeNotification[]; unread: number }>("/api/judge-requests/notifications");

export const readJudgeNotification = (id: number) =>
  request<{ ok: boolean }>(`/api/judge-requests/notifications/${id}/read`, { method: "POST" });

export const getJudgeSettings = () => request<JudgeSettings>("/api/judge-requests/settings");

export const updateJudgeSettings = (patch: JudgeSettingsPatch) =>
  request<JudgeSettings>("/api/judge-requests/settings", { method: "PATCH", body: JSON.stringify(patch) });

export const delegateRemark = (id: number, judgeId: number, reason: string) =>
  request<{ delegated: boolean }>(`/api/judge-remarks/${id}/delegate`, {
    method: "POST",
    body: JSON.stringify({ judge_id: judgeId, reason }),
  });

export interface MockTelegramMessage {
  tournament: string;
  chat_id: string;
  message_id: string;
  thread_id: number | null;
  reply_to: string | null;
  text: string;
}

/** Только в режиме JUDGE_TELEGRAM_MODE=mock: что «ушло» в служебную группу. */
export const getMockTelegram = () =>
  request<{ sent: MockTelegramMessage[] }>("/api/judge-requests/mock/telegram");

/** Имитация реплая участника группы на сообщение бота (только mock). */
export const sendMockTelegramReply = (target: MockTelegramMessage, text: string, userId = 5001) =>
  request<{ consumed: boolean }>("/api/judge-requests/mock/telegram-update", {
    method: "POST",
    body: JSON.stringify({
      tournament: target.tournament,
      update: {
        message: {
          message_id: Date.now() % 1_000_000_000,
          from: { id: userId, is_bot: false, first_name: "Наблюдатель" },
          chat: { id: Number(target.chat_id), type: "supergroup" },
          reply_to_message: { message_id: Number(target.message_id) },
          text,
        },
      },
    }),
  });

export const retryJudgePublication = (jobId: number) =>
  request<{ ok: boolean }>(`/api/judge-requests/outbox/${jobId}/retry`, { method: "POST" });
