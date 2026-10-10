import { useEffect, useMemo, useState } from "react";
import { keepPreviousData, useInfiniteQuery } from "@tanstack/react-query";
import { Loader2, Search, Tag, X } from "lucide-react";

import { TicketDialog } from "@/components/TicketDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { searchHistory, type HistoryTicket } from "@/lib/api";
import { TICKET_CATEGORIES, categoryOptionLabel } from "@/lib/categories";
import { durationSeconds } from "@/lib/format";
import { slaColor } from "@/lib/sla";
import { useTournament } from "@/lib/tournament";
import { TOURNAMENTS, type TournamentId } from "@/lib/tournaments";
import { cn } from "@/lib/utils";

const PAGE = 50; // keep in sync with _HISTORY_PAGE on the backend

const PLATFORMS = [
  { value: "", label: "Все источники" },
  { value: "telegram", label: "Telegram" },
  { value: "discord", label: "Discord" },
];

const selectClass =
  "h-9 rounded-md border border-input bg-background px-2.5 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

function fmtDate(iso: string | null): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("ru-RU", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function Row({ t, onOpen, showTournament }: { t: HistoryTicket; onOpen: (id: number) => void; showTournament: boolean }) {
  const reaction = durationSeconds(t.created_at_utc, t.first_response_at_utc);
  return (
    <button
      onClick={() => onOpen(t.id)}
      className="flex w-full items-center gap-3 rounded-xl border bg-card p-3 text-left transition-colors hover:border-primary/40 hover:bg-accent/40"
    >
      <span
        className="h-2 w-2 shrink-0 rounded-full"
        style={{ background: slaColor(reaction) }}
        title="Время реакции"
      />
      <div className="min-w-0 flex-1">
        {/* Переносится: на телефоне код, бейджи и ник в одну строку не влезают,
            а `shrink-0` не давал им сжаться — строка распирала карточку, и вся
            страница уезжала вбок. */}
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="shrink-0 font-medium tabular-nums">{t.ticket_code || `#${t.id}`}</span>
          {showTournament && (
            <Badge className="shrink-0">{TOURNAMENTS[t.tournament as TournamentId] ?? t.tournament}</Badge>
          )}
          <Badge variant="secondary" className="shrink-0 capitalize">{t.platform}</Badge>
          {t.category && (
            <Badge variant="outline" className="shrink-0 gap-1">
              <Tag className="h-3 w-3" />
              {t.category}
            </Badge>
          )}
          {/* Ник — единственное здесь непредсказуемой длины, поэтому сжимается
              и обрезается именно он, а не коды и бейджи. */}
          <span className="min-w-0 max-w-full truncate text-xs text-muted-foreground">
            {t.external_username ? `@${t.external_username}` : t.display_name || "—"}
          </span>
        </div>
        <p className="truncate text-sm text-muted-foreground">{t.first_text || "—"}</p>
      </div>
      <span className="shrink-0 text-xs text-muted-foreground">{fmtDate(t.closed_at_utc)}</span>
    </button>
  );
}

export default function History() {
  const { scope: tournament } = useTournament();
  const [q, setQ] = useState("");
  const [debouncedQ, setDebouncedQ] = useState("");
  const [category, setCategory] = useState("");
  const [platform, setPlatform] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [openId, setOpenId] = useState<number | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);

  // Debounce the search box so typing doesn't fire a request per keystroke.
  useEffect(() => {
    const timer = setTimeout(() => setDebouncedQ(q.trim()), 300);
    return () => clearTimeout(timer);
  }, [q]);

  const filters = useMemo(
    () => ({ q: debouncedQ, category, platform, date_from: dateFrom, date_to: dateTo }),
    [debouncedQ, category, platform, dateFrom, dateTo],
  );

  const query = useInfiniteQuery({
    queryKey: ["history", filters],
    queryFn: ({ pageParam }) => searchHistory({ ...filters, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => (last.has_more ? pages.length * PAGE : undefined),
    placeholderData: keepPreviousData,
  });

  const items = query.data?.pages.flatMap((p) => p.tickets) ?? [];
  const hasFilters = Boolean(debouncedQ || category || platform || dateFrom || dateTo);

  const reset = () => {
    setQ("");
    setCategory("");
    setPlatform("");
    setDateFrom("");
    setDateTo("");
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">История</h1>
        <p className="text-sm text-muted-foreground">
          Архив закрытых тикетов за полгода — поиск по коду и содержанию, фильтры по теме, источнику и датам.
        </p>
      </div>

      <Card>
        <CardContent className="space-y-3 p-4">
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="Поиск по коду заявки или тексту сообщений…"
              className="pl-9"
            />
            {q && (
              <button
                onClick={() => setQ("")}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
                aria-label="Очистить"
              >
                <X className="h-4 w-4" />
              </button>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <select className={selectClass} value={category} onChange={(e) => setCategory(e.target.value)}>
              <option value="">Все темы</option>
              {TICKET_CATEGORIES.map((c) => (
                <option key={c} value={c}>{categoryOptionLabel(c)}</option>
              ))}
            </select>
            <select className={selectClass} value={platform} onChange={(e) => setPlatform(e.target.value)}>
              {PLATFORMS.map((p) => (
                <option key={p.value} value={p.value}>{p.label}</option>
              ))}
            </select>
            <label className="flex items-center gap-1.5 text-sm text-muted-foreground">
              с
              <input type="date" className={selectClass} value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
            </label>
            <label className="flex items-center gap-1.5 text-sm text-muted-foreground">
              по
              <input type="date" className={selectClass} value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
            </label>
            {hasFilters && (
              <Button variant="ghost" size="sm" onClick={reset}>
                <X /> Сбросить
              </Button>
            )}
          </div>
        </CardContent>
      </Card>

      {query.isLoading ? (
        <p className="py-10 text-center text-sm text-muted-foreground">Загрузка…</p>
      ) : items.length === 0 ? (
        <div className="flex flex-col items-center gap-2 rounded-xl border border-dashed py-16 text-center text-muted-foreground">
          <Search className="h-6 w-6 opacity-60" />
          <p className="text-sm">{hasFilters ? "Ничего не найдено по фильтрам" : "Закрытых тикетов пока нет"}</p>
        </div>
      ) : (
        <div className={cn("space-y-2", query.isFetching && !query.isFetchingNextPage && "opacity-60")}>
          {items.map((t) => (
            <Row
              key={t.id}
              t={t}
              showTournament={tournament === "all"}
              onOpen={(id) => { setOpenId(id); setDialogOpen(true); }}
            />
          ))}
          {query.hasNextPage && (
            <div className="pt-2 text-center">
              <Button variant="outline" onClick={() => query.fetchNextPage()} disabled={query.isFetchingNextPage}>
                {query.isFetchingNextPage ? <Loader2 className="animate-spin" /> : null}
                Показать ещё
              </Button>
            </div>
          )}
        </div>
      )}

      <TicketDialog ticketId={openId} open={dialogOpen} onOpenChange={setDialogOpen} readOnly />
    </div>
  );
}
