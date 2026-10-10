import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle, ArrowDownUp, History, Loader2, MessageSquareText, RefreshCw, RotateCcw, Star,
  ShieldOff,
} from "lucide-react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import {
  ApiError, excludeReview, getCmRating, getCmReviews, getCsatProblems, getCsatSettings,
  getMyRating, getReviewEvents, restoreReview, retryCsatArchive, retryCsatSurvey, updateCsatSettings,
  type CsatRating, type CsatReview, type CsatSettings, type CsatSettingsPatch,
} from "@/lib/api";
import { TOURNAMENTS, type TournamentId } from "@/lib/tournaments";

/** Оценки приходят в фоне, независимо от открытой вкладки. Раз в минуту на
 *  видимой странице и при возврате к ней — достаточно; WebSocket ради этого не
 *  нужен. На скрытой вкладке TanStack Query опрос сам приостанавливает. */
export const RATING_REFRESH = { refetchInterval: 60_000, refetchOnWindowFocus: true } as const;
import { cn } from "@/lib/utils";

/** Две цифры после точки — как договорились показывать рейтинг. Считается
 *  на сервере из исходных оценок; здесь только формат. */
export function formatRating(value: number | null | undefined): string {
  return value == null ? "—" : value.toFixed(2);
}

export function ratingsLabel(count: number): string {
  const mod10 = count % 10;
  const mod100 = count % 100;
  if (mod10 === 1 && mod100 !== 11) return `${count} оценка`;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return `${count} оценки`;
  return `${count} оценок`;
}

const tournamentName = (id: string) => TOURNAMENTS[id as TournamentId] ?? id;
const PLATFORM: Record<string, string> = { telegram: "Telegram", discord: "Discord" };

function dateTime(iso: string) {
  return new Date(iso).toLocaleString("ru-RU", {
    day: "2-digit", month: "2-digit", year: "2-digit", hour: "2-digit", minute: "2-digit",
  });
}

/** Пять звёзд с дробным заполнением: 4.72 — четыре полных и почти полная пятая. */
export function Stars({ value, className }: { value: number | null; className?: string }) {
  const filled = value ?? 0;
  return (
    <span
      className={cn("inline-flex items-center gap-0.5", className)}
      role="img"
      aria-label={value == null ? "Оценок нет" : `${formatRating(value)} из 5`}
    >
      {[0, 1, 2, 3, 4].map((i) => {
        const part = Math.max(0, Math.min(1, filled - i));
        return (
          <span key={i} className="relative inline-block h-[1em] w-[1em]">
            <Star className="absolute inset-0 h-full w-full text-muted-foreground/30" />
            <span className="absolute inset-0 overflow-hidden" style={{ width: `${part * 100}%` }}>
              <Star className="h-[1em] w-[1em] fill-warning text-warning" />
            </span>
          </span>
        );
      })}
    </span>
  );
}

/** Компактная метка для списка менеджеров: «★ 4.72 · 86 оценок». */
export function RatingInline({ rating }: { rating?: { average_rating: number | null; rating_count: number } }) {
  if (!rating) return null;
  if (!rating.rating_count) {
    return <span className="text-xs text-muted-foreground">Оценок пока нет</span>;
  }
  return (
    <span className="inline-flex items-center gap-1 text-xs tabular-nums" title="Рейтинг за всё время">
      <Star className="h-3.5 w-3.5 fill-warning text-warning" />
      <span className="font-semibold text-foreground">{formatRating(rating.average_rating)}</span>
      <span className="text-muted-foreground">· {ratingsLabel(rating.rating_count)}</span>
    </span>
  );
}

/** «Мой рейтинг» на дашборде менеджера. Не зависит от смены: оценки копятся
 *  за всю историю, и закрытая смена их не обнуляет. */
export function MyRatingCard({ className }: { className?: string }) {
  const { data, isLoading, isError } = useQuery({ queryKey: ["csat", "me"], queryFn: getMyRating, ...RATING_REFRESH });
  return (
    <Card className={cn("min-w-0", className)}>
      <CardContent className="flex min-w-0 items-center gap-3 p-4 sm:gap-4 sm:p-5">
        <span className="grid h-11 w-11 shrink-0 place-items-center rounded-xl bg-warning/15 text-warning">
          <Star className="h-5 w-5 fill-current" />
        </span>
        <div className="min-w-0">
          {isLoading ? (
            <Skeleton className="h-8 w-24" />
          ) : isError ? (
            <div className="text-sm text-destructive">Не удалось загрузить</div>
          ) : (
            <div className="flex flex-wrap items-baseline gap-x-2">
              <span className="text-2xl font-semibold tabular-nums">{formatRating(data?.average_rating)}</span>
              <Stars value={data?.average_rating ?? null} className="text-sm" />
            </div>
          )}
          <div className="truncate text-sm text-muted-foreground">
            Мой рейтинг
            {data && !isError && ` · ${data.rating_count ? ratingsLabel(data.rating_count) : "оценок пока нет"}`}
          </div>
        </div>
      </CardContent>
    </Card>
  );
}

function RatingSummary({ rating }: { rating: CsatRating }) {
  const max = Math.max(1, ...Object.values(rating.distribution));
  return (
    <div className="grid gap-6 sm:grid-cols-[auto,1fr] sm:items-center">
      <div className="flex flex-col items-center gap-1 sm:items-start">
        <div className="text-4xl font-semibold tabular-nums">{formatRating(rating.average_rating)}</div>
        <Stars value={rating.average_rating} className="text-xl" />
        <div className="text-sm text-muted-foreground">
          {rating.rating_count ? ratingsLabel(rating.rating_count) : "Оценок пока нет"}
        </div>
        {rating.positive_percent != null && (
          <div className="text-xs text-muted-foreground">
            4–5★: <span className="font-medium text-foreground tabular-nums">{rating.positive_percent.toFixed(2)}%</span>
          </div>
        )}
      </div>
      <div className="space-y-1.5">
        {(["5", "4", "3", "2", "1"] as const).map((score) => {
          const n = rating.distribution[score];
          return (
            <div key={score} className="flex items-center gap-2 text-sm">
              <span className="w-6 shrink-0 tabular-nums text-muted-foreground">{score}★</span>
              <div className="h-2 flex-1 overflow-hidden rounded-full bg-muted">
                <div
                  className={cn("h-full rounded-full", Number(score) >= 4 ? "bg-success" : Number(score) === 3 ? "bg-warning" : "bg-destructive")}
                  style={{ width: `${(n / max) * 100}%` }}
                />
              </div>
              <span className="w-8 shrink-0 text-right tabular-nums">{n}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

const SCORE_FILTERS = [null, 5, 4, 3, 2, 1] as const;

/** Блок пользовательского рейтинга на странице менеджера: сводка и история. */
export function CmRatingSection({ cmId }: { cmId: number }) {
  const [page, setPage] = useState(1);
  const [score, setScore] = useState<number | null>(null);
  const [tournament, setTournament] = useState<string>("");
  const [order, setOrder] = useState<"desc" | "asc">("desc");
  const [moderate, setModerate] = useState<CsatReview | null>(null);
  const [audit, setAudit] = useState<CsatReview | null>(null);

  const rating = useQuery({ queryKey: ["csat", "cm", cmId], queryFn: () => getCmRating(cmId), ...RATING_REFRESH });
  const reviews = useQuery({
    queryKey: ["csat", "reviews", cmId, page, score, tournament, order],
    queryFn: () => getCmReviews(cmId, { page, score, reviewTournament: tournament || null, order }),
    placeholderData: (prev) => prev,
    ...RATING_REFRESH,
  });
  const pages = reviews.data ? Math.max(1, Math.ceil(reviews.data.total / reviews.data.page_size)) : 1;

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="flex items-center gap-2 text-base">
          <Star className="h-4 w-4 fill-warning text-warning" /> Оценки игроков
        </CardTitle>
        <p className="text-sm text-muted-foreground">
          Среднее всех действительных оценок за всю историю, по всем турнирам. В KPI и выплаты пока не входит.
        </p>
      </CardHeader>
      <CardContent className="space-y-6">
        {rating.isLoading ? (
          <Skeleton className="h-32 w-full" />
        ) : rating.isError || !rating.data ? (
          <p className="text-sm text-destructive">Не удалось загрузить рейтинг.</p>
        ) : (
          <RatingSummary rating={rating.data} />
        )}

        <div className="space-y-3">
          <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center">
            <div className="flex flex-wrap gap-1" role="group" aria-label="Фильтр по оценке">
              {SCORE_FILTERS.map((value) => (
                <Button
                  key={value ?? "all"}
                  size="sm"
                  variant={score === value ? "default" : "outline"}
                  className="h-8 px-2.5"
                  onClick={() => { setScore(value); setPage(1); }}
                >
                  {value == null ? "Все" : `${value}★`}
                </Button>
              ))}
            </div>
            <select
              value={tournament}
              onChange={(e) => { setTournament(e.target.value); setPage(1); }}
              className="h-8 rounded-md border bg-background px-2 text-sm"
              aria-label="Турнир"
            >
              <option value="">Все турниры</option>
              {Object.entries(TOURNAMENTS).map(([id, label]) => (
                <option key={id} value={id}>{label}</option>
              ))}
            </select>
            <Button
              size="sm"
              variant="ghost"
              className="h-8 w-fit"
              onClick={() => { setOrder(order === "desc" ? "asc" : "desc"); setPage(1); }}
            >
              <ArrowDownUp /> {order === "desc" ? "Сначала новые" : "Сначала старые"}
            </Button>
          </div>

          {reviews.isLoading ? (
            <div className="space-y-2">
              {Array.from({ length: 3 }).map((_, i) => <Skeleton key={i} className="h-16 w-full" />)}
            </div>
          ) : reviews.isError ? (
            <p className="text-sm text-destructive">Не удалось загрузить отзывы.</p>
          ) : !reviews.data?.reviews.length ? (
            <div className="rounded-xl border border-dashed py-10 text-center text-sm text-muted-foreground">
              Отзывов по этим условиям нет
            </div>
          ) : (
            <ul className="divide-y rounded-xl border">
              {reviews.data.reviews.map((review) => (
                <ReviewRow key={review.id} review={review} onModerate={setModerate} onAudit={setAudit} />
              ))}
            </ul>
          )}

          {reviews.data && reviews.data.total > reviews.data.page_size && (
            <div className="flex items-center justify-between text-sm">
              <span className="text-muted-foreground tabular-nums">
                Стр. {page} из {pages} · всего {reviews.data.total}
              </span>
              <div className="flex gap-2">
                <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)}>
                  Назад
                </Button>
                <Button size="sm" variant="outline" disabled={page >= pages} onClick={() => setPage(page + 1)}>
                  Дальше
                </Button>
              </div>
            </div>
          )}
        </div>
      </CardContent>
      <ModerationDialog review={moderate} onClose={() => setModerate(null)} />
      <AuditDialog review={audit} onClose={() => setAudit(null)} />
    </Card>
  );
}

function ReviewRow({ review, onModerate, onAudit }: {
  review: CsatReview;
  onModerate: (r: CsatReview) => void;
  onAudit: (r: CsatReview) => void;
}) {
  return (
    <li className={cn("flex flex-col gap-2 p-3 sm:flex-row sm:items-start", !review.is_valid && "bg-muted/40")}>
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
          <Stars value={review.score} className={cn("text-sm", !review.is_valid && "opacity-50")} />
          <span className="text-muted-foreground tabular-nums">{dateTime(review.received_at_utc)}</span>
          <Badge variant="secondary">{PLATFORM[review.platform] ?? review.platform}</Badge>
          <Badge variant="outline">{tournamentName(review.tournament)}</Badge>
          {review.ticket_code && <span className="font-mono text-xs">{review.ticket_code}</span>}
          {!review.ticket_exists && (
            <span className="text-xs text-muted-foreground" title="Обращение удалено по сроку хранения; оценка сохранена">
              обращение удалено
            </span>
          )}
          {!review.is_valid && <Badge variant="destructive">Исключена</Badge>}
        </div>
        {review.comment ? (
          // Комментарий игрока — только как текст: React экранирует его сам.
          <p className="flex gap-1.5 whitespace-pre-wrap break-words text-sm">
            <MessageSquareText className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
            <span className="min-w-0">{review.comment}</span>
          </p>
        ) : (
          review.score < 5 && <p className="text-xs text-muted-foreground">Без комментария</p>
        )}
        {!review.is_valid && review.excluded_reason && (
          <p className="text-xs text-muted-foreground">
            Исключена{review.excluded_by_name ? ` · ${review.excluded_by_name}` : ""}: {review.excluded_reason}
          </p>
        )}
      </div>
      <div className="flex shrink-0 gap-1">
        <Button size="sm" variant="ghost" className="h-8" onClick={() => onAudit(review)} aria-label="История">
          <History />
        </Button>
        <Button size="sm" variant="outline" className="h-8" onClick={() => onModerate(review)}>
          {review.is_valid ? <><ShieldOff /> Исключить</> : <><RotateCcw /> Вернуть</>}
        </Button>
      </div>
    </li>
  );
}

function ModerationDialog({ review, onClose }: { review: CsatReview | null; onClose: () => void }) {
  const qc = useQueryClient();
  const [reason, setReason] = useState("");
  const excluding = review?.is_valid ?? true;
  const mutation = useMutation({
    mutationFn: () => (excluding ? excludeReview(review!.id, reason.trim()) : restoreReview(review!.id, reason.trim())),
    onSuccess: () => {
      toast.success(excluding ? "Оценка исключена из рейтинга" : "Оценка снова учитывается");
      qc.invalidateQueries({ queryKey: ["csat"] });
      qc.invalidateQueries({ queryKey: ["cms"] });
      setReason("");
      onClose();
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось сохранить"),
  });
  const valid = reason.trim().length >= 3;

  return (
    <Dialog open={review !== null} onOpenChange={(open) => { if (!open) { setReason(""); onClose(); } }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{excluding ? "Исключить оценку из рейтинга" : "Вернуть оценку в рейтинг"}</DialogTitle>
        </DialogHeader>
        <p className="text-sm text-muted-foreground">
          {excluding
            ? "Сама оценка не удаляется и не меняется — она перестаёт учитываться в среднем. Решение попадёт в журнал."
            : "Оценка снова начнёт учитываться в среднем. Решение попадёт в журнал."}
        </p>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="csat-reason">Причина (обязательно)</Label>
          <Textarea id="csat-reason" value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} />
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>Отмена</Button>
          <Button
            variant={excluding ? "destructive" : "default"}
            disabled={!valid || mutation.isPending}
            onClick={() => mutation.mutate()}
          >
            {mutation.isPending && <Loader2 className="animate-spin" />}
            {excluding ? "Исключить" : "Вернуть"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

const EVENT_LABEL: Record<string, string> = {
  created: "Опрос создан",
  sent: "Опрос отправлен",
  delivery_unknown: "Отправлен без подтверждения",
  delivery_failed: "Ошибка отправки",
  delivery_retry: "Повтор отправки",
  voted: "Получена оценка",
  comment: "Получен комментарий",
  comment_skipped: "Комментарий пропущен",
  comment_expired: "Срок комментария истёк",
  expired: "Срок опроса истёк",
  archived: "Тред Discord архивирован",
  archive_failed: "Ошибка архивирования",
  excluded: "Оценка исключена",
  restored: "Исключение отменено",
  cancelled: "Опрос отменён",
};

function AuditDialog({ review, onClose }: { review: CsatReview | null; onClose: () => void }) {
  const events = useQuery({
    queryKey: ["csat", "events", review?.id],
    queryFn: () => getReviewEvents(review!.id),
    enabled: review !== null,
  });
  return (
    <Dialog open={review !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Журнал оценки</DialogTitle>
        </DialogHeader>
        {events.isLoading ? (
          <Skeleton className="h-24 w-full" />
        ) : events.isError ? (
          <p className="text-sm text-destructive">Не удалось загрузить журнал.</p>
        ) : (
          <ol className="space-y-2 text-sm">
            {events.data?.events.map((e) => (
              <li key={e.id} className="flex flex-col">
                <span>
                  {EVENT_LABEL[e.event] ?? e.event}
                  {e.actor_name && <span className="text-muted-foreground"> · {e.actor_name}</span>}
                </span>
                <span className="text-xs text-muted-foreground tabular-nums">
                  {dateTime(e.at_utc)}
                  {typeof e.details?.reason === "string" && ` · ${e.details.reason}`}
                  {typeof e.details?.error === "string" && ` · ${e.details.error}`}
                </span>
              </li>
            ))}
          </ol>
        )}
      </DialogContent>
    </Dialog>
  );
}

type NumericKey = "discord_vote_minutes" | "telegram_vote_minutes" | "comment_minutes" | "comment_max_length";

const NUMERIC_FIELDS: { key: NumericKey; label: string; unit: string }[] = [
  { key: "discord_vote_minutes", label: "Ожидание оценки в Discord", unit: "мин" },
  { key: "telegram_vote_minutes", label: "Ожидание оценки в Telegram", unit: "мин" },
  { key: "comment_minutes", label: "Ожидание комментария после 1–4★", unit: "мин" },
  { key: "comment_max_length", label: "Максимальная длина комментария", unit: "симв." },
];

/** «Оценки поддержки» — раздел супервайзера на странице менеджеров. */
export function CsatSettingsCard() {
  const qc = useQueryClient();
  const settings = useQuery({ queryKey: ["csat", "settings"], queryFn: getCsatSettings });
  const problems = useQuery({ queryKey: ["csat", "problems"], queryFn: getCsatProblems, ...RATING_REFRESH });
  const [draft, setDraft] = useState<Partial<Record<NumericKey, string>>>({});

  const save = useMutation({
    mutationFn: (patch: CsatSettingsPatch) => updateCsatSettings(patch),
    onSuccess: (data) => {
      qc.setQueryData(["csat", "settings"], data);
      setDraft({});
      toast.success("Настройки оценок сохранены");
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось сохранить"),
  });
  const retry = useMutation({
    mutationFn: retryCsatSurvey,
    onSuccess: () => {
      toast.success("Опрос поставлен на повторную отправку");
      qc.invalidateQueries({ queryKey: ["csat", "problems"] });
      qc.invalidateQueries({ queryKey: ["csat", "settings"] });
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось повторить"),
  });

  const retryArchive = useMutation({
    mutationFn: retryCsatArchive,
    onSuccess: (res) => {
      toast.success(res.queued ? "Архивирование треда поставлено в очередь" : "Архивирование уже в очереди");
      qc.invalidateQueries({ queryKey: ["csat", "problems"] });
      qc.invalidateQueries({ queryKey: ["csat", "settings"] });
    },
    onError: (e) => {
      toast.error(e instanceof ApiError ? e.message : "Не удалось повторить архивирование");
      qc.invalidateQueries({ queryKey: ["csat", "problems"] });
    },
  });

  const data: CsatSettings | undefined = settings.data;
  const invalid = (key: NumericKey) => {
    const raw = draft[key];
    if (raw === undefined || !data) return false;
    const n = Number(raw);
    const [low, high] = data.limits[key];
    return !Number.isInteger(n) || n < low || n > high;
  };
  const dirty = Object.keys(draft).length > 0;
  const anyInvalid = NUMERIC_FIELDS.some((f) => invalid(f.key));

  const submit = () => {
    const patch: CsatSettingsPatch = {};
    for (const { key } of NUMERIC_FIELDS) {
      if (draft[key] !== undefined) patch[key] = Number(draft[key]);
    }
    save.mutate(patch);
  };

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="flex items-center gap-2 text-base">
          <Star className="h-4 w-4 fill-warning text-warning" /> Оценки поддержки
        </CardTitle>
        <p className="text-sm text-muted-foreground">
          После закрытия обращения игрок получает опрос 1–5★ в Telegram или в том же треде Discord.
          Выключение не трогает сохранённые оценки: неотправленные опросы отменяются, отправленные доживают свой срок.
        </p>
      </CardHeader>
      <CardContent className="space-y-4">
        {settings.isLoading ? (
          <Skeleton className="h-40 w-full" />
        ) : settings.isError || !data ? (
          <p className="text-sm text-destructive">Не удалось загрузить настройки.</p>
        ) : (
          <>
            <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap">
              <ToggleRow
                label="Отправлять опросы"
                checked={data.enabled}
                disabled={save.isPending}
                onChange={(v) => save.mutate({ enabled: v })}
              />
              <ToggleRow
                label="Комментарий при 1–4★"
                checked={data.comments_enabled}
                disabled={save.isPending}
                onChange={(v) => save.mutate({ comments_enabled: v })}
              />
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              {NUMERIC_FIELDS.map(({ key, label, unit }) => {
                const [low, high] = data.limits[key];
                return (
                  <div key={key} className="flex flex-col gap-1.5">
                    <Label htmlFor={`csat-${key}`}>{label}</Label>
                    <div className="flex items-center gap-2">
                      <Input
                        id={`csat-${key}`}
                        type="number"
                        inputMode="numeric"
                        min={low}
                        max={high}
                        value={draft[key] ?? String(data[key])}
                        onChange={(e) => setDraft({ ...draft, [key]: e.target.value })}
                        className={cn("w-28", invalid(key) && "border-destructive")}
                        aria-invalid={invalid(key)}
                      />
                      <span className="text-sm text-muted-foreground">{unit}</span>
                    </div>
                    <span className={cn("text-xs", invalid(key) ? "text-destructive" : "text-muted-foreground")}>
                      от {low} до {high} · по умолчанию {data.defaults[key]}
                    </span>
                  </div>
                );
              })}
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs text-muted-foreground tabular-nums">
                В очереди: {data.queue.queued} · ждут оценки: {data.queue.awaiting}
              </span>
              <Button onClick={submit} disabled={!dirty || anyInvalid || save.isPending}>
                {save.isPending && <Loader2 className="animate-spin" />} Сохранить сроки
              </Button>
            </div>

            {!!problems.data?.surveys.length && (
              <div className="space-y-2 rounded-lg border border-warning/40 bg-warning/5 p-3">
                <p className="flex items-center gap-2 text-sm font-medium">
                  <AlertTriangle className="h-4 w-4 text-warning" /> Проблемы доставки
                </p>
                <ul className="space-y-1.5 text-sm">
                  {problems.data.surveys.map((s) => (
                    <li key={s.id} className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs">{s.ticket_code ?? `#${s.ticket_id}`}</span>
                      <Badge variant="secondary">{PLATFORM[s.platform] ?? s.platform}</Badge>
                      <span className="text-xs text-muted-foreground">
                        {s.delivery_state === "failed" ? "не доставлен"
                          : s.delivery_state === "unknown" ? "доставка не подтверждена — повтор не делается, чтобы не прислать дубль"
                          : "тред не архивирован"}
                        {s.last_error && ` · ${s.last_error}`}
                      </span>
                      {s.delivery_state === "failed" && s.thread_state !== "gone" && (
                        <Button size="sm" variant="outline" className="h-7"
                          disabled={retry.isPending} onClick={() => retry.mutate(s.id)}>
                          {retry.isPending && retry.variables === s.id
                            ? <Loader2 className="animate-spin" /> : <RefreshCw />}
                          Повторить отправку
                        </Button>
                      )}
                      {s.platform === "discord" && s.thread_state === "failed" && (
                        <Button size="sm" variant="outline" className="h-7"
                          disabled={retryArchive.isPending} onClick={() => retryArchive.mutate(s.id)}>
                          {retryArchive.isPending && retryArchive.variables === s.id
                            ? <Loader2 className="animate-spin" /> : <RefreshCw />}
                          Повторить архивирование
                        </Button>
                      )}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}

function ToggleRow({ label, checked, disabled, onChange }: {
  label: string; checked: boolean; disabled?: boolean; onChange: (v: boolean) => void;
}) {
  return (
    <label className="flex cursor-pointer items-center gap-2 rounded-md border px-3 py-2 text-sm">
      <input
        type="checkbox"
        className="h-4 w-4 accent-primary"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
      />
      {label}
    </label>
  );
}
