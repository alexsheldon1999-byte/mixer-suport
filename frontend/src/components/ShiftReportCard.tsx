import { useState } from "react";
import { createPortal } from "react-dom";
import { AlertTriangle, Check, CheckCircle2, Clock, Copy, FileDown, Inbox, Timer } from "lucide-react";
import { toast } from "sonner";

import { KpiBadge } from "@/components/KpiBadge";
import { ShiftDonut } from "@/components/ShiftDonut";
import { ShiftReportSheet } from "@/components/ShiftReportSheet";
import { Button } from "@/components/ui/button";
import type { ShiftReport } from "@/lib/api";
import { formatDuration } from "@/lib/format";
import { REACTION_COLORS, TOPIC_COLORS, reportToText } from "@/lib/shiftReport";
import { TOURNAMENTS, TOURNAMENT_IDS, type TournamentId } from "@/lib/tournaments";
import { cn } from "@/lib/utils";

// Названия с брендом, а не короткие: здесь нет логотипа рядом, а «Super Mixer»
// без него означает сразу два турнира.
const SCOPES: { value: TournamentId | "all"; label: string }[] = [
  { value: "all", label: "Все" },
  ...TOURNAMENT_IDS.map((id) => ({ value: id as TournamentId | "all", label: TOURNAMENTS[id] })),
];

/** Переключатель контура над отчётом. */
function ScopeToggle({ value, onChange }: {
  value: TournamentId | "all";
  onChange: (scope: TournamentId | "all") => void;
}) {
  return (
    <div className="flex flex-wrap gap-0.5 rounded-lg bg-muted p-0.5 print:hidden" role="tablist" aria-label="Контур">
      {SCOPES.map((scope) => (
        <button
          key={scope.value}
          role="tab"
          aria-selected={value === scope.value}
          onClick={() => onChange(scope.value)}
          className={cn(
            "whitespace-nowrap rounded-md px-2.5 py-1 text-xs font-medium transition-colors",
            value === scope.value
              ? "bg-primary text-primary-foreground shadow-sm"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          {scope.label}
        </button>
      ))}
    </div>
  );
}

function Figure({ icon: Icon, label, value }: {
  icon: typeof Inbox;
  label: string;
  value: string | number;
}) {
  return (
    <div className="rounded-lg border p-3">
      <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <Icon className="h-3.5 w-3.5" />
        {label}
      </div>
      <div className="mt-1 text-xl font-semibold tabular-nums">{value}</div>
    </div>
  );
}

/** Разбивка полосками — для источников, где важны не доли, а сам список. */
function Breakdown({ title, rows }: { title: string; rows: ShiftReport["by_source"] }) {
  if (rows.length === 0) return null;
  const max = Math.max(...rows.map((r) => r.count));
  return (
    <div className="rounded-lg border p-3">
      <p className="text-xs font-medium text-muted-foreground">{title}</p>
      <div className="mt-2 space-y-1.5">
        {rows.map((row) => (
          <div key={row.key} className="flex items-center gap-2">
            <span className="w-28 shrink-0 truncate text-sm">{row.label}</span>
            <div className="h-2 flex-1 overflow-hidden rounded-full bg-muted">
              <div className="h-full rounded-full bg-primary" style={{ width: `${(row.count / max) * 100}%` }} />
            </div>
            <span className="w-6 shrink-0 text-right text-sm tabular-nums">{row.count}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

function localTime(iso: string) {
  return new Date(iso).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
}

function localDate(iso: string) {
  return new Date(iso).toLocaleDateString("ru-RU", { day: "2-digit", month: "long", year: "numeric" });
}

/** Итог смены: цифры, диаграммы и хвосты смещику.
 *
 *  Показывается при закрытии смены и хранится в истории. Класс `print-area`
 *  на корне — по нему печать оставляет на листе только отчёт (см. index.css). */
export function ShiftReportCard({ report, cmName }: { report: ShiftReport; cmName?: string | null }) {
  const [copied, setCopied] = useState(false);
  const [scope, setScope] = useState<TournamentId | "all">("all");

  // Разбивка считается при закрытии смены; у закрытых раньше её нет, и
  // переключать тогда не на что.
  const split = report.by_tournament;
  const view = scope === "all" ? report : split?.[scope] ?? report;
  // Подпись контура нужна там, где отчёт уходит из панели — в текст и на лист.
  const scopeLabel = scope === "all" ? null : TOURNAMENTS[scope];

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(reportToText(view, cmName, scopeLabel));
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
      toast.success("Отчёт скопирован");
    } catch {
      // clipboard недоступен вне https и в старых webview — не оставляем
      // менеджера без отчёта, показываем его для ручного выделения.
      toast.error("Скопировать не вышло — выделите текст отчёта вручную");
    }
  };

  return (
    <div className="space-y-4">
      {/* Печатный лист живёт отдельным узлом прямо в body: диалог фиксирован и
          обрезан по высоте, и на бумаге от него оставалась одна шапка. */}
      {createPortal(
        <div id="shift-print-root">
          <ShiftReportSheet report={view} cmName={cmName} scopeLabel={scopeLabel} />
        </div>,
        document.body,
      )}

      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">
          {localDate(report.opened_at_utc)} · {localTime(report.opened_at_utc)} —{" "}
          {localTime(report.closed_at_utc)} · {formatDuration(report.duration_seconds)}
        </p>
        {split && <ScopeToggle value={scope} onChange={setScope} />}
      </div>

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Figure icon={Inbox} label="Взято в работу" value={view.claimed} />
        <Figure icon={CheckCircle2} label="Закрыто" value={view.closed} />
        <Figure icon={Clock} label="Средняя реакция" value={formatDuration(view.avg_reaction_seconds) || "—"} />
        {/* Худшая реакция важнее средней: одно забытое обращение в среднем не видно. */}
        <Figure icon={Timer} label="Худшая реакция" value={formatDuration(view.worst_reaction_seconds) || "—"} />
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <ShiftDonut
          title="Время реакции"
          slices={view.by_reaction}
          colors={(slice) => REACTION_COLORS[slice.key] || "oklch(var(--muted-foreground))"}
          empty="за смену не было первых ответов"
        />
        <ShiftDonut
          title="Темы обращений"
          slices={view.by_topic}
          colors={(_, i) => TOPIC_COLORS[i % TOPIC_COLORS.length]}
          empty="за смену не закрыто ни одного обращения"
        />
      </div>

      {view.kpi && (
        <div className="rounded-lg border p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-xs font-medium text-muted-foreground">
              KPI · {view.kpi.passed} из {view.kpi.total} в рамках SLA
            </p>
            <KpiBadge percent={view.kpi.percent} />
          </div>
          {view.kpi.failures.length > 0 && (
            <>
              <p className="mt-2 text-xs text-muted-foreground">
                Не уложились: {view.kpi.failed_first_response} по первой реакции,{" "}
                {view.kpi.failed_resolution} по решению к 6-й минуте
              </p>
              {/* Провалы поимённо: без них разбор смены — гадание. */}
              <ul className="mt-2 space-y-1">
                {view.kpi.failures.map((fail) => (
                  <li key={fail.ticket_id} className="flex items-center gap-2 text-xs">
                    <span className="font-medium tabular-nums">{fail.ticket_code || `#${fail.ticket_id}`}</span>
                    {/* Контур рядом с кодом: одинаковые коды из разных турниров
                        иначе читаются как одно обращение, наказанное дважды. */}
                    {fail.tournament && (
                      <span className="shrink-0 text-muted-foreground">
                        {TOURNAMENTS[fail.tournament as TournamentId] ?? fail.tournament}
                      </span>
                    )}
                    <span className={cn(fail.first_response_ok ? "text-muted-foreground" : "text-destructive")}>
                      реакция {formatDuration(fail.reaction_seconds)}
                    </span>
                    <span className={cn(fail.resolution_ok ? "text-muted-foreground" : "text-destructive")}>
                      · решение {fail.resolution_seconds != null ? formatDuration(fail.resolution_seconds) : "не отправлено"}
                    </span>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}

      <Breakdown title="По источникам" rows={view.by_source} />

      <div>
        <p className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
          {view.open_tails.length > 0 && <AlertTriangle className="h-3.5 w-3.5 text-warning-foreground" />}
          Передаётся смещику: {view.open_tails.length}
        </p>
        {view.open_tails.length > 0 && (
          <ul className="mt-2 space-y-1">
            {view.open_tails.map((tail) => (
              <li key={tail.id} className="flex items-center gap-2 rounded-md border px-2.5 py-1.5 text-sm">
                <span className="font-medium tabular-nums">{tail.ticket_code || `#${tail.id}`}</span>
                <span className="truncate text-muted-foreground">{tail.display_name || "—"}</span>
                <span className="ml-auto shrink-0 text-xs text-muted-foreground">
                  {localTime(tail.last_activity_at_utc)}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="flex flex-wrap gap-2">
        <Button variant="outline" size="sm" onClick={copy} className="gap-1.5">
          {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
          Скопировать текстом
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={() => window.print()}
          className={cn("gap-1.5")}
          title="Откроется диалог печати — выберите «Сохранить как PDF»"
        >
          <FileDown className="h-3.5 w-3.5" />
          Скачать PDF
        </Button>
      </div>
    </div>
  );
}
