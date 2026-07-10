import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import Layout from "../components/Layout";
import TicketModal from "../components/TicketModal";
import { closeTicket, getTickets, type Ticket } from "../lib/api";
import { age, fmtDate, sourceLabels, statusLabels } from "../lib/format";

type Filter = "all" | "new" | "reacted" | "answered";

// status → dot colour (restrained: colour lives in a 6px dot)
const dotColor: Record<string, string> = {
  new: "bg-amber",
  reacted: "bg-azure",
  answered: "bg-brand",
};

function StatusDot({ status }: { status: string }) {
  return (
    <span
      className={`inline-flex h-2 w-2 rounded-full ${dotColor[status] || "bg-muted"}`}
      title={statusLabels[status] || status}
    />
  );
}

/** Lightweight CSS tooltip (no deps). */
function InfoTooltip({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <span className="group/tt relative inline-flex">
      {children}
      <span className="pointer-events-none absolute bottom-full left-1/2 z-20 mb-1.5 -translate-x-1/2 whitespace-nowrap rounded-md border border-line bg-surface-2 px-2 py-1 text-2xs text-muted opacity-0 shadow-pop transition-opacity group-hover/tt:opacity-100">
        {label}
      </span>
    </span>
  );
}

function ClockBadge() {
  return (
    <InfoTooltip label="Создан больше 24 часов назад">
      <span className="grid h-5 w-5 place-items-center text-amber/80" aria-label="Создан больше 24 часов назад">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none">
          <circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="2" />
          <path d="M12 7v5l3 2" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </span>
    </InfoTooltip>
  );
}

function Segment({
  label,
  count,
  active,
  onClick,
  tone = "text-muted",
}: {
  label: string;
  count: number;
  active: boolean;
  onClick: () => void;
  tone?: string;
}) {
  return (
    <button
      onClick={onClick}
      className={
        "flex shrink-0 snap-start items-center gap-1.5 rounded-md px-2.5 py-1 text-[13px] transition-colors " +
        (active ? "bg-surface-2 text-ink" : "text-muted hover:bg-surface/70 hover:text-ink")
      }
    >
      <span>{label}</span>
      <span className={`tnum rounded px-1 text-2xs ${active ? tone : "text-faint"}`}>{count}</span>
    </button>
  );
}

function SkeletonRows() {
  return (
    <div>
      {Array.from({ length: 6 }).map((_, i) => (
        <div key={i} className="flex items-center gap-3 border-t border-line-soft px-4 py-3 first:border-t-0">
          <div className="skel h-2 w-2 rounded-full" />
          <div className="skel h-3.5 w-12" />
          <div className="skel h-3.5 flex-1" />
          <div className="skel h-3.5 w-16" />
        </div>
      ))}
    </div>
  );
}

export default function Tickets() {
  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [updated, setUpdated] = useState("");
  const [query, setQuery] = useState("");
  const [source, setSource] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [openId, setOpenId] = useState<number | null>(null);
  const [closing, setClosing] = useState<Set<number>>(new Set());
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [bulkClosing, setBulkClosing] = useState(false);
  const busyRef = useRef(false);
  const selectAllRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    if (busyRef.current) return;
    setLoading(true);
    setError("");
    try {
      const data = await getTickets();
      setTickets(data.tickets);
      setUpdated(new Date().toLocaleTimeString("ru-RU"));
    } catch (e: any) {
      setError(e?.message || "Ошибка загрузки");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const m = useMemo(
    () => ({
      total: tickets.length,
      new: tickets.filter((t) => t.status === "new").length,
      reacted: tickets.filter((t) => t.status === "reacted").length,
      answered: tickets.filter((t) => t.status === "answered").length,
    }),
    [tickets]
  );

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return tickets.filter((t) => {
      if (filter !== "all" && t.status !== filter) return false;
      if (source && t.source_type !== source) return false;
      if (!q) return true;
      return [t.ticket_code, t.display_name, t.username, t.user_id, t.user_message_text].some((v) =>
        String(v ?? "").toLowerCase().includes(q)
      );
    });
  }, [tickets, query, source, filter]);

  const selectionActive = selected.size > 0;
  const visibleIds = useMemo(() => visible.map((t) => t.id), [visible]);
  const allVisibleSelected = visibleIds.length > 0 && visibleIds.every((id) => selected.has(id));
  const someVisibleSelected = visibleIds.some((id) => selected.has(id));

  useEffect(() => {
    if (selectAllRef.current) selectAllRef.current.indeterminate = someVisibleSelected && !allVisibleSelected;
  }, [someVisibleSelected, allVisibleSelected]);

  function toggle(f: Filter) {
    setFilter((cur) => (cur === f ? "all" : f));
  }

  function toggleSelect(id: number) {
    setSelected((s) => {
      const n = new Set(s);
      n.has(id) ? n.delete(id) : n.add(id);
      return n;
    });
  }

  function toggleSelectAll() {
    setSelected((s) => {
      const n = new Set(s);
      if (allVisibleSelected) visibleIds.forEach((id) => n.delete(id));
      else visibleIds.forEach((id) => n.add(id));
      return n;
    });
  }

  function clearSelection() {
    setSelected(new Set());
  }

  async function onClose(id: number) {
    if (!confirm(`Закрыть тикет #${id}?`)) return;
    if (closing.has(id)) return;
    busyRef.current = true;
    setClosing((s) => new Set(s).add(id));
    try {
      await closeTicket(id);
      setTickets((list) => list.filter((t) => t.id !== id));
    } catch (e: any) {
      alert(`Тикет #${id}: ${e?.message || e}`);
    } finally {
      setClosing((s) => {
        const n = new Set(s);
        n.delete(id);
        return n;
      });
      busyRef.current = false;
    }
  }

  async function closeSelected() {
    const ids = [...selected];
    if (!ids.length) return;
    if (!confirm(`Закрыть ${ids.length} ${plural(ids.length)}?`)) return;
    setBulkClosing(true);
    busyRef.current = true;
    const failed: number[] = [];
    for (const id of ids) {
      try {
        await closeTicket(id);
        setTickets((list) => list.filter((t) => t.id !== id));
        setSelected((s) => {
          const n = new Set(s);
          n.delete(id);
          return n;
        });
      } catch {
        failed.push(id);
      }
    }
    setBulkClosing(false);
    busyRef.current = false;
    if (failed.length) alert(`Не удалось закрыть: ${failed.map((i) => "#" + i).join(", ")}`);
  }

  return (
    <Layout>
      {/* Toolbar */}
      <div className="mb-3 flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center">
        <div className="flex items-baseline gap-2">
          <h1 className="text-[15px] font-semibold">Тикеты</h1>
          <span className="tnum text-[13px] text-faint">{m.total}</span>
        </div>
        <div className="flex w-full flex-wrap items-center gap-2 sm:ml-auto sm:w-auto">
          <div className="relative min-w-0 flex-1 sm:flex-none">
            <svg className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-faint" width="14" height="14" viewBox="0 0 24 24" fill="none">
              <circle cx="11" cy="11" r="7" stroke="currentColor" strokeWidth="2" />
              <path d="m20 20-3-3" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
            </svg>
            <input
              className="h-8 w-full rounded-md border border-line-soft bg-surface/60 pl-8 pr-3 text-[13px] text-ink outline-none transition-colors placeholder:text-faint focus:border-line focus:bg-surface sm:w-[clamp(180px,26vw,320px)]"
              placeholder="Поиск"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
          <select
            className="h-8 min-w-[132px] flex-1 rounded-md border border-line-soft bg-surface/60 px-2 text-[13px] text-muted outline-none focus:border-line sm:flex-none"
            value={source}
            onChange={(e) => setSource(e.target.value)}
          >
            <option value="">Источник: все</option>
            <option value="direct">Директ</option>
            <option value="comment">Комментарии</option>
          </select>
          <button
            className="grid h-8 w-8 place-items-center rounded-md border border-line-soft text-muted transition-colors hover:bg-surface hover:text-ink disabled:opacity-50"
            onClick={load}
            disabled={loading}
            title={updated ? `Обновлено в ${updated}` : "Обновить"}
          >
            <svg className={loading ? "animate-spin" : ""} width="14" height="14" viewBox="0 0 24 24" fill="none">
              <path d="M21 12a9 9 0 1 1-2.64-6.36M21 3v4h-4" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>
        </div>
      </div>

      {/* Filter segments with inline counts */}
      <div className="-mx-3 mb-3 flex snap-x items-center gap-1 overflow-x-auto border-b border-line-soft px-3 pb-2 sm:mx-0 sm:flex-wrap sm:overflow-visible sm:px-0">
        <Segment label="Все" count={m.total} active={filter === "all"} onClick={() => setFilter("all")} tone="text-ink" />
        <Segment label="Ждёт реакции" count={m.new} active={filter === "new"} onClick={() => toggle("new")} tone="text-amber" />
        <Segment label="В работе" count={m.reacted} active={filter === "reacted"} onClick={() => toggle("reacted")} tone="text-azure" />
        <Segment label="Ждёт закрытия" count={m.answered} active={filter === "answered"} onClick={() => toggle("answered")} tone="text-brand" />
      </div>

      {/* List */}
      <div className="overflow-hidden rounded-lg border border-line-soft bg-surface/40">
        {/* header strip with select-all */}
        {visible.length > 0 && (
          <div className="flex items-center gap-3 border-b border-line-soft px-3 py-2 sm:px-4">
            <input
              ref={selectAllRef}
              type="checkbox"
              className="h-3.5 w-3.5 cursor-pointer accent-brand"
              checked={allVisibleSelected}
              onChange={toggleSelectAll}
              title="Выбрать все"
            />
            <span className="text-2xs text-faint">
              {selectionActive ? `Выбрано ${selected.size}` : `${visible.length} ${plural(visible.length)}`}
            </span>
          </div>
        )}

        {error ? (
          <div className="px-4 py-16 text-center text-[13px] text-coral">{error}</div>
        ) : loading && !tickets.length ? (
          <SkeletonRows />
        ) : !visible.length ? (
          <div className="px-4 py-20 text-center text-[13px] text-muted">Тикетов не найдено</div>
        ) : (
          <ul>
            {visible.map((t) => {
              const sel = selected.has(t.id);
              const showCheckbox = sel || selectionActive;
              return (
                <li
                  key={t.id}
                  onClick={() => setOpenId(t.id)}
                  className={
                    "group flex cursor-pointer items-start gap-3 border-t border-line-soft px-3 py-3 transition-colors first:border-t-0 sm:items-center sm:px-4 sm:py-2.5 " +
                    (sel ? "bg-brand/[.06]" : "hover:bg-surface-2/50")
                  }
                >
                  {/* leading slot: status dot ↔ checkbox */}
                  <label className="relative grid w-4 shrink-0 place-items-center" onClick={(e) => e.stopPropagation()}>
                    <span
                      className={
                        "col-start-1 row-start-1 transition-opacity " +
                        (showCheckbox ? "opacity-0" : "opacity-100 group-hover:opacity-0")
                      }
                    >
                      <StatusDot status={t.status} />
                    </span>
                    <input
                      type="checkbox"
                      checked={sel}
                      onChange={() => toggleSelect(t.id)}
                      className={
                        "col-start-1 row-start-1 h-3.5 w-3.5 cursor-pointer accent-brand transition-opacity " +
                        (showCheckbox ? "opacity-100" : "opacity-0 group-hover:opacity-100")
                      }
                    />
                  </label>

                  <div className="min-w-0 flex-1 sm:flex sm:items-center sm:gap-3">
                    <div className="mb-1 flex min-w-0 items-center gap-2 sm:mb-0 sm:w-14 sm:shrink-0">
                      <span className="tnum truncate font-mono text-xs text-faint">{t.ticket_code || "#" + t.id}</span>
                      <span className="sm:hidden"><StatusDot status={t.status} /></span>
                      {t.is_overdue && <ClockBadge />}
                    </div>
                    <div className="min-w-0 truncate text-[13px] leading-5 text-ink/90 sm:flex-1">
                      {t.user_message_text || <span className="text-faint">Без текста</span>}
                    </div>
                    <div className="mt-1 flex min-w-0 items-center gap-2 text-2xs text-faint sm:hidden">
                      <span className="truncate text-muted">{t.display_name}</span>
                      <span>·</span>
                      <span className="uppercase">{sourceLabels[t.source_type] || t.source_type}</span>
                      <span>·</span>
                      <span className="tnum" title={fmtDate(t.received_at_utc)}>{age(t.received_at_utc)}</span>
                    </div>
                  </div>

                  <span className="hidden w-32 shrink-0 truncate text-right text-xs text-muted md:block">{t.display_name}</span>
                  <span className="hidden w-20 shrink-0 text-right text-2xs uppercase text-faint lg:block">
                    {sourceLabels[t.source_type] || t.source_type}
                  </span>
                  <span className="tnum w-16 shrink-0 text-right text-xs text-faint" title={fmtDate(t.received_at_utc)}>
                    {age(t.received_at_utc)}
                  </span>

                  {/* quiet single-row actions */}
                  <span
                    className="flex shrink-0 items-center gap-1 opacity-100 transition-opacity sm:opacity-0 sm:group-hover:opacity-100 sm:focus-within:opacity-100"
                    onClick={(e) => e.stopPropagation()}
                  >
                    {t.support_url && (
                      <a
                        className="grid h-7 w-7 place-items-center rounded-md border border-line-soft text-[11px] font-semibold text-muted hover:bg-surface hover:text-ink"
                        href={t.support_url}
                        target="_blank"
                        rel="noreferrer"
                        title="Открыть в Telegram"
                      >
                        TG
                      </a>
                    )}
                    <button
                      className="grid h-7 w-7 place-items-center rounded-md border border-line-soft text-muted transition-colors hover:border-coral/40 hover:text-coral disabled:opacity-50"
                      onClick={() => onClose(t.id)}
                      disabled={closing.has(t.id)}
                      title="Закрыть тикет"
                    >
                      {closing.has(t.id) ? (
                        <span className="text-[11px]">…</span>
                      ) : (
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none">
                          <path d="M18 6 6 18M6 6l12 12" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
                        </svg>
                      )}
                    </button>
                  </span>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <div className="mt-2 px-1 text-2xs text-faint">
        {loading ? "Загрузка…" : `${visible.length} из ${m.total} · обновлено в ${updated}`}
      </div>

      {/* Bulk action bar */}
      <AnimatePresence>
        {selectionActive && (
          <motion.div
            initial={{ opacity: 0, y: 16 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 16 }}
            transition={{ type: "spring", stiffness: 360, damping: 30 }}
            className="fixed inset-x-0 bottom-4 z-40 flex justify-center px-3 sm:bottom-6 sm:px-4"
          >
            <div className="flex w-full max-w-[420px] items-center gap-2 rounded-xl border border-line bg-surface-2/95 px-3 py-2 shadow-pop backdrop-blur sm:w-auto sm:max-w-none sm:gap-3">
              <span className="tnum pl-1 text-[13px] font-medium text-ink">
                Выбрано {selected.size}
              </span>
              <span className="h-5 w-px bg-line" />
              <button
                className="rounded-md px-2.5 py-1.5 text-[13px] font-medium text-muted transition-colors hover:text-ink"
                onClick={clearSelection}
                disabled={bulkClosing}
              >
                Снять
              </button>
              <button
                className="ml-auto flex items-center gap-1.5 rounded-md border border-coral/30 bg-coral/10 px-3 py-1.5 text-[13px] font-semibold text-coral transition-colors hover:bg-coral/20 disabled:opacity-50 sm:ml-0"
                onClick={closeSelected}
                disabled={bulkClosing}
              >
                {bulkClosing ? (
                  "Закрываю…"
                ) : (
                  <>
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none">
                      <path d="M18 6 6 18M6 6l12 12" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
                    </svg>
                    Закрыть выбранные
                  </>
                )}
              </button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      <AnimatePresence>
        {openId !== null && <TicketModal id={openId} onClose={() => setOpenId(null)} />}
      </AnimatePresence>
    </Layout>
  );
}

function plural(n: number): string {
  const mod10 = n % 10;
  const mod100 = n % 100;
  if (mod10 === 1 && mod100 !== 11) return "тикет";
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 10 || mod100 >= 20)) return "тикета";
  return "тикетов";
}
