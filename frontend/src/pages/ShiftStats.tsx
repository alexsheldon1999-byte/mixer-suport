import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle, ArrowDown, ArrowUp, Banknote, BellRing, CalendarClock, Download, Flame,
  Loader2, RefreshCw, Settings2, Target, Timer,
} from "lucide-react";
import { toast } from "sonner";

import { KpiBadge } from "@/components/KpiBadge";
import { ShiftDonut } from "@/components/ShiftDonut";
import { ShiftReportCard } from "@/components/ShiftReportCard";
import { KpiTrend, LoadHeatmap, ReactionHistogram } from "@/components/SlaCharts";
import { SlaFilterBar } from "@/components/SlaFilterBar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  ApiError, getEngagementStats, getShiftHistory, getShiftStats, getSlaOptions, getSlaStats,
  getSlaTickets, rebuildSlaLedger, setPayrollSettings, slaExportUrl,
  type PayoutTier, type PayrollSettings, type ShiftReport, type ShiftStatsRow, type SlaFilters,
  type StatsPeriod,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { formatDuration } from "@/lib/format";
import { TOPIC_COLORS } from "@/lib/shiftReport";
import { cn } from "@/lib/utils";

const rub = (value: number) => `${Math.round(value).toLocaleString("ru-RU")} ₽`;

/** Значения регламента §8 — пока настройки не подгрузились. */
const REGULATION_RULES = {
  first_response_seconds: 180,
  resolution_seconds: 360,
  borderline_seconds: 30,
  breach_percent: 80,
  payout_tiers: [
    { percent: 92, share: 1 },
    { percent: 88, share: 0.75 },
    { percent: 80, share: 0.5 },
  ],
};

const GROUPS = [
  { value: "topic", label: "Темам" },
  { value: "source", label: "Источникам" },
  { value: "cm_id", label: "Менеджерам" },
  { value: "tournament", label: "Турнирам" },
  { value: "verdict", label: "Результату" },
  { value: "priority", label: "Приоритету" },
];

const VERDICT_COLORS: Record<string, string> = {
  passed: "#16a34a",
  failed_first: "#dc2626",
  failed_resolution: "#d97706",
  failed_both: "#991b1b",
  unanswered: "#64748b",
};

function dateTime(iso: string) {
  return new Date(iso).toLocaleString("ru-RU", {
    day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
  });
}

/** Показатель со сравнением к предыдущему периоду такой же длины.
 *
 *  Стрелка обязана считаться от той же величины, что показана рядом: дельта
 *  среднего под медианой означала бы совсем другое число. */
function Metric({ icon: Icon, label, value, hint, delta, goodWhenUp = true }: {
  icon: typeof Target;
  label: string;
  value: string | number;
  hint?: string;
  delta?: number | null;
  goodWhenUp?: boolean;
}) {
  const good = delta != null && delta !== 0 && delta > 0 === goodWhenUp;
  return (
    <Card>
      <CardContent className="flex items-start gap-3 p-4">
        <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-accent text-accent-foreground">
          <Icon className="h-4 w-4" />
        </span>
        <div className="min-w-0">
          <div className="flex items-center gap-1.5">
            <span className="text-xl font-semibold tabular-nums">{value}</span>
            {delta != null && delta !== 0 && (
              <span
                className={cn(
                  "flex items-center text-xs font-medium tabular-nums",
                  good ? "text-success" : "text-destructive",
                )}
                title="по сравнению с предыдущим периодом такой же длины"
              >
                {delta > 0 ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />}
                {Math.abs(delta)}
              </span>
            )}
          </div>
          <div className="text-xs text-muted-foreground">{label}</div>
          {hint && <div className="mt-0.5 text-[11px] text-muted-foreground/80">{hint}</div>}
        </div>
      </CardContent>
    </Card>
  );
}

/** Секунды в человеческую подпись: «180 с» само по себе ни о чём не говорит. */
const asMinutes = (seconds: number) =>
  seconds % 60 === 0 ? `${seconds / 60} мин` : `${Math.floor(seconds / 60)} мин ${seconds % 60} с`;

/** Пустое поле не должно превращаться в NaN: сервер отвергает такой запрос
 *  целиком, и вместе со ступенью не сохраняются и пороги SLA. */
const parseNumberInput = (value: string) => {
  const parsed = Number(value.replace(",", "."));
  return Number.isFinite(parsed) ? parsed : 0;
};

function PayrollSettingsDialog({ current }: { current: PayrollSettings }) {
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState(current);
  const qc = useQueryClient();

  const save = useMutation({
    mutationFn: () => setPayrollSettings(form),
    onSuccess: (saved) => {
      // Пересборку показываем числом: смена порогов меняет уже выставленные
      // оценки, и человек должен видеть, что это произошло.
      toast.success(
        saved.rebuilt_rows
          ? `Сохранено. Журнал пересчитан: ${saved.rebuilt_rows} обращений`
          : "Сохранено",
      );
      qc.invalidateQueries({ queryKey: ["shift-stats"] });
      qc.invalidateQueries({ queryKey: ["sla-stats"] });
      qc.invalidateQueries({ queryKey: ["sla-tickets"] });
      setOpen(false);
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось сохранить"),
  });

  const field = (
    key: "rate_rub" | "bonus_rub" | "high_load_tickets" | "below_share" |
         "first_response_seconds" | "resolution_seconds" | "borderline_seconds" | "breach_percent" |
         "engagement_target_seconds",
    label: string,
    hint: string,
    step = "1",
  ) => (
    <div className="space-y-1.5">
      <Label htmlFor={key}>{label}</Label>
      <Input
        id={key}
        type="number"
        step={step}
        value={form[key]}
        onChange={(e) => setForm({ ...form, [key]: parseNumberInput(e.target.value) })}
      />
      <p className="text-xs text-muted-foreground">{hint}</p>
    </div>
  );

  const setTier = (index: number, patch: Partial<PayoutTier>) =>
    setForm({
      ...form,
      payout_tiers: form.payout_tiers.map((tier, i) => (i === index ? { ...tier, ...patch } : tier)),
    });

  return (
    <>
      <Button variant="outline" size="sm" className="h-9 gap-1.5" onClick={() => { setForm(current); setOpen(true); }}>
        <Settings2 className="h-3.5 w-3.5" />
        Правила
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Правила SLA и выплаты</DialogTitle>
          </DialogHeader>

          <div className="space-y-5">
            <section className="space-y-4">
              <h3 className="text-sm font-medium">Пороги SLA</h3>
              {field(
                "first_response_seconds",
                "Первая реакция, секунд",
                `Сейчас ${asMinutes(form.first_response_seconds)}. Изменение пересчитает уже выставленные оценки`,
                "10",
              )}
              {field(
                "resolution_seconds",
                "Решение или статус, секунд",
                `Сейчас ${asMinutes(form.resolution_seconds)}. Второй ответ менеджера или закрытие обращения`,
                "10",
              )}
              {field(
                "borderline_seconds",
                "Запас «впритык», секунд",
                "За сколько до порога обращение считается пройденным на честном слове. Должен быть меньше порога реакции",
                "5",
              )}
            </section>

            <section className="space-y-4">
              <h3 className="text-sm font-medium">Деньги за смену</h3>
              {field("rate_rub", "Ставка за смену, ₽", "Полная выплата — по верхней ступени шкалы")}
              {field("bonus_rub", "Доплата за высокую нагрузку, ₽", "Начисляется независимо от KPI")}
              {field("high_load_tickets", "Порог высокой нагрузки, обращений", "От скольких обращений смена считается высоконагруженной")}
              {field("below_share", "Доля выплаты ниже нижней ступени", "0 — смена не оплачивается. Регламент этой доли не называет", "0.05")}
              {field("breach_percent", "KPI, ниже которого смена — нарушение, %", "По нему считаются предупреждения за смены подряд", "1")}
              {field(
                "engagement_target_seconds",
                "Эталон отклика на проверку вовлечённости, секунд",
                `Сейчас ${asMinutes(form.engagement_target_seconds)}. Дольше — показатель краснеет`,
                "10",
              )}
            </section>

            <section className="space-y-2">
              <h3 className="text-sm font-medium">Шкала выплаты</h3>
              <p className="text-xs text-muted-foreground">
                Доля берётся по первому подошедшему порогу, сверху вниз.
              </p>
              {form.payout_tiers.map((tier, index) => (
                <div key={index} className="flex items-end gap-2">
                  <div className="flex-1 space-y-1">
                    <Label className="text-xs text-muted-foreground">KPI от, %</Label>
                    <Input
                      type="number"
                      step="1"
                      value={tier.percent}
                      onChange={(e) => setTier(index, { percent: parseNumberInput(e.target.value) })}
                    />
                  </div>
                  <div className="flex-1 space-y-1">
                    <Label className="text-xs text-muted-foreground">Доля ставки</Label>
                    <Input
                      type="number"
                      step="0.05"
                      value={tier.share}
                      onChange={(e) => setTier(index, { share: parseNumberInput(e.target.value) })}
                    />
                  </div>
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-9"
                    disabled={form.payout_tiers.length === 1}
                    onClick={() => setForm({
                      ...form,
                      payout_tiers: form.payout_tiers.filter((_, i) => i !== index),
                    })}
                  >
                    Убрать
                  </Button>
                </div>
              ))}
              <Button
                variant="outline"
                size="sm"
                onClick={() => setForm({
                  ...form,
                  payout_tiers: [...form.payout_tiers, { percent: 0, share: 0 }],
                })}
              >
                Добавить ступень
              </Button>
            </section>
          </div>

          <DialogFooter className="gap-2 sm:gap-2">
            <Button variant="ghost" onClick={() => setOpen(false)}>Отмена</Button>
            <Button onClick={() => save.mutate()} disabled={save.isPending}>
              {save.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
              Сохранить
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

function ShiftRow({ row, onOpen, showName, scale }: {
  row: ShiftStatsRow;
  onOpen: () => void;
  showName: boolean;
  scale?: { percent: number; share: number }[];
}) {
  return (
    <button
      onClick={onOpen}
      className="flex w-full flex-col gap-2 rounded-lg border px-3 py-2.5 text-left transition-colors hover:border-primary/40 hover:bg-accent/40 sm:flex-row sm:items-center sm:gap-3"
    >
      {/* Своя таблица менеджера — это список дат: имя в каждой строке одно
          и то же и только съедает место. */}
      <span className="min-w-0 sm:w-52">
        <span className="block truncate text-sm font-medium">
          {showName ? row.display_name || row.username : dateTime(row.closed_at_utc)}
        </span>
        <span className="text-xs text-muted-foreground">
          {showName && `${dateTime(row.closed_at_utc)} · `}
          {formatDuration(row.duration_seconds) || "—"}
        </span>
      </span>

      <span className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground sm:flex-1">
        <span>взято <b className="text-foreground tabular-nums">{row.claimed}</b></span>
        <span>закрыто <b className="text-foreground tabular-nums">{row.closed}</b></span>
        <span>в SLA <b className="text-foreground tabular-nums">{row.kpi_passed}/{row.kpi_total}</b></span>
        <span>реакция <b className="text-foreground">{formatDuration(row.avg_reaction_seconds) || "—"}</b></span>
      </span>

      <span className="flex items-center gap-2 sm:justify-end">
        {row.payout.high_load && (
          <Badge variant="secondary" className="gap-1">
            <Flame className="h-3 w-3" />
            нагрузка
          </Badge>
        )}
        {row.auto_closed && <Badge variant="secondary">автозакрытие</Badge>}
        <KpiBadge percent={row.kpi_percent} withLabel={false} scale={scale} />
        <span className="w-20 text-right text-sm font-medium tabular-nums">{rub(row.payout.total_rub)}</span>
      </span>
    </button>
  );
}

/** Раздел «Статистика»: гибкие срезы журнала SLA, выплаты и нарушения. */
export default function ShiftStats() {
  const { user } = useAuth();
  const isSuper = user?.role === "superuser";
  const qc = useQueryClient();
  const [filters, setFilters] = useState<SlaFilters>({ period: "week", group: "topic" });
  const [report, setReport] = useState<{ report: ShiftReport; name: string | null } | null>(null);

  const options = useQuery({ queryKey: ["sla-options"], queryFn: getSlaOptions });
  const sla = useQuery({ queryKey: ["sla", filters], queryFn: () => getSlaStats(filters) });
  const tickets = useQuery({ queryKey: ["sla-tickets", filters], queryFn: () => getSlaTickets(filters) });
  const engagement = useQuery({
    queryKey: ["engagement-stats", filters],
    queryFn: () => getEngagementStats(filters),
  });
  const shifts = useQuery({
    queryKey: ["shift-stats", filters.period],
    queryFn: () => getShiftStats((filters.period === "custom" ? "month" : filters.period) as StatsPeriod),
  });

  const rebuild = useMutation({
    mutationFn: rebuildSlaLedger,
    onSuccess: (res) => {
      toast.success(`Журнал пересобран: ${res.rows} обращений`);
      for (const key of ["sla", "sla-tickets", "sla-options"]) {
        qc.invalidateQueries({ queryKey: [key] });
      }
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось пересобрать"),
  });

  const openReport = async (row: ShiftStatsRow) => {
    const { shifts: history } = await getShiftHistory(isSuper ? row.cm_id : undefined);
    const found = history.find((s) => s.id === row.id);
    if (found?.report) setReport({ report: found.report, name: row.display_name });
    else toast.error("Отчёт по этой смене не сохранён");
  };

  const totals = sla.data?.totals;
  const comparison = sla.data?.comparison;
  const noRate = (shifts.data?.settings.rate_rub ?? 0) === 0;
  // Пояснение внизу описывает действующие правила, а не значения регламента:
  // после их изменения расхождение вводило бы менеджеров в заблуждение.
  const rules = shifts.data?.settings ?? REGULATION_RULES;
  const biggest = sla.data?.breakdown[0]?.count || 1;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Статистика</h1>
          <p className="text-sm text-muted-foreground">
            {isSuper
              ? "Обращения, KPI и выплаты по закрытым сменам."
              : "Ваши обращения и смены: KPI и расчёт выплаты."}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {isSuper && shifts.data && <PayrollSettingsDialog current={shifts.data.settings} />}
          {isSuper && (
            <Button
              variant="outline"
              size="sm"
              className="h-9 gap-1.5"
              onClick={() => rebuild.mutate()}
              disabled={rebuild.isPending}
              title="Пересобрать журнал SLA по всем закрытым сменам"
            >
              {rebuild.isPending
                ? <Loader2 className="h-3.5 w-3.5 animate-spin" />
                : <RefreshCw className="h-3.5 w-3.5" />}
              Пересобрать
            </Button>
          )}
          {/* Выгружается ровно текущий срез, а не всё подряд. */}
          <Button variant="outline" size="sm" className="h-9 gap-1.5" asChild>
            <a href={slaExportUrl(filters)} download>
              <Download className="h-3.5 w-3.5" />
              CSV
            </a>
          </Button>
        </div>
      </div>

      <SlaFilterBar filters={filters} options={options.data} onChange={setFilters} isSuper={!!isSuper} />

      {sla.data && (
        <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <CalendarClock className="h-3.5 w-3.5" />
          {dateTime(sla.data.period.since_utc)} — {dateTime(sla.data.period.until_utc)}
        </p>
      )}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {sla.isLoading || !totals ? (
          [0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-[86px] w-full" />)
        ) : (
          <>
            <Metric
              icon={Target}
              label="KPI за период"
              value={totals.kpi_percent != null ? `${totals.kpi_percent}%` : "—"}
              hint={`${totals.passed} из ${totals.answered} в SLA`}
              delta={comparison?.kpi_percent?.delta}
            />
            <Metric
              icon={Timer}
              label="Медианная реакция"
              value={formatDuration(totals.median_reaction_seconds) || "—"}
              hint={`среднее ${formatDuration(totals.avg_reaction_seconds) || "—"}`}
              delta={comparison?.median_reaction_seconds?.delta}
              goodWhenUp={false}
            />
            <Metric
              icon={AlertTriangle}
              label="Вне SLA"
              value={totals.answered - totals.passed}
              hint={`${totals.failed_first} по реакции · ${totals.failed_resolution} по решению`}
            />
            <Metric
              icon={Flame}
              label="Обращений за период"
              value={totals.tickets}
              hint={`${totals.borderline} впритык · ${totals.unanswered} без ответа`}
              delta={comparison?.tickets?.delta}
            />
          </>
        )}
      </div>

      <Tabs defaultValue="overview">
        {/* Три вкладки в строку на 360 не помещаются, а `whitespace-nowrap`
            у триггеров не даёт им сжаться — полоска уводила страницу вбок. */}
        <TabsList className="h-auto flex-wrap">
          <TabsTrigger value="overview">Сводка</TabsTrigger>
          <TabsTrigger value="tickets" className="gap-1.5">
            Обращения
            {tickets.data && (
              <span className="rounded-full bg-muted px-1.5 text-[10px] tabular-nums">
                {tickets.data.tickets.length}
              </span>
            )}
          </TabsTrigger>
          <TabsTrigger value="shifts">Смены и выплаты</TabsTrigger>
        </TabsList>

        <TabsContent value="overview" className="space-y-4">
          <div className="grid gap-4 [&>*]:min-w-0 lg:grid-cols-2">
            <ShiftDonut
              title="Результат SLA"
              slices={(sla.data?.by_verdict || []).map((s) => ({
                key: String(s.key), label: s.label, count: s.count,
              }))}
              colors={(slice) => VERDICT_COLORS[slice.key] || "#64748b"}
              empty="за период обращений нет"
            />

            <Card>
              <CardHeader className="flex-row flex-wrap items-center justify-between gap-2 space-y-0 pb-2">
                <CardTitle className="text-base">Разбивка по</CardTitle>
                <Tabs
                  value={filters.group || "topic"}
                  onValueChange={(v) => setFilters({ ...filters, group: v })}
                >
                  {/* Шесть вкладок в одну строку на телефон не влезают, а
                      нерушимая полоска распирала карточку и всю страницу.
                      Перенос, а не горизонтальный скролл: скрытую половину
                      вариантов на узком экране просто не находят. */}
                  <TabsList className="h-auto flex-wrap">
                    {GROUPS.map((g) => (
                      <TabsTrigger key={g.value} value={g.value} className="h-6 px-2 text-[11px]">
                        {g.label}
                      </TabsTrigger>
                    ))}
                  </TabsList>
                </Tabs>
              </CardHeader>
              <CardContent>
                {sla.data?.breakdown.length ? (
                  <div className="space-y-1.5">
                    {sla.data.breakdown.map((slice, i) => (
                      <div key={String(slice.key)} className="flex items-center gap-2">
                        <span className="w-28 shrink-0 truncate text-sm">{slice.label}</span>
                        <div className="h-2 flex-1 overflow-hidden rounded-full bg-muted">
                          <div
                            className="h-full rounded-full"
                            style={{
                              width: `${(slice.count / biggest) * 100}%`,
                              background: TOPIC_COLORS[i % TOPIC_COLORS.length],
                            }}
                          />
                        </div>
                        <span className="w-8 shrink-0 text-right text-sm tabular-nums">{slice.count}</span>
                        {/* KPI внутри среза важнее его размера: «Discord — 40»
                            ничего не значит, «Discord — 40 и KPI 71%» значит всё. */}
                        <KpiBadge
                          percent={slice.kpi_percent}
                          withLabel={false}
                          scale={rules.payout_tiers}
                          className="w-[4.5rem] justify-center"
                        />
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="py-6 text-center text-sm text-muted-foreground">Данных за период нет</p>
                )}
              </CardContent>
            </Card>
          </div>

          {sla.data && (
            <>
              <div className="grid gap-4 [&>*]:min-w-0 lg:grid-cols-2">
                <KpiTrend series={sla.data.series} tiers={shifts.data?.settings.payout_tiers} />
                <ReactionHistogram
                  bars={sla.data.histogram}
                  thresholdSeconds={sla.data.sla.first_response_seconds}
                />
              </div>
              <LoadHeatmap cells={sla.data.heatmap} />
            </>
          )}
        </TabsContent>

        <TabsContent value="tickets">
          <Card>
            <CardContent className="p-3">
              {tickets.isLoading ? (
                <Skeleton className="h-40 w-full" />
              ) : tickets.data?.tickets.length ? (
                <div className="space-y-1">
                  {tickets.data.tickets.map((ticket) => (
                    <div
                      key={ticket.ticket_id}
                      className="flex flex-col gap-1 rounded-lg border px-3 py-2 sm:flex-row sm:items-center sm:gap-3"
                    >
                      <span className="w-28 shrink-0 text-sm font-medium tabular-nums">
                        {ticket.ticket_code || `#${ticket.ticket_id}`}
                      </span>
                      <span className="min-w-0 flex-1 truncate text-sm text-muted-foreground">
                        {ticket.display_name || "—"}
                        {isSuper && ticket.cm_name ? ` · ${ticket.cm_name}` : ""}
                      </span>
                      <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
                        <span
                          className={cn(
                            ticket.verdict === "failed_first" || ticket.verdict === "failed_both"
                              ? "text-destructive"
                              : "text-muted-foreground",
                          )}
                        >
                          реакция {formatDuration(ticket.reaction_seconds) || "—"}
                        </span>
                        <span
                          className={cn(
                            ticket.verdict === "failed_resolution" || ticket.verdict === "failed_both"
                              ? "text-destructive"
                              : "text-muted-foreground",
                          )}
                        >
                          решение {formatDuration(ticket.resolution_seconds) || "—"}
                        </span>
                        {ticket.borderline === 1 && <Badge variant="secondary">впритык</Badge>}
                        <Badge variant="secondary" style={{ color: VERDICT_COLORS[ticket.verdict] }}>
                          {tickets.data!.verdicts[ticket.verdict]}
                        </Badge>
                      </span>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="py-8 text-center text-sm text-muted-foreground">
                  Под фильтры ничего не попало.
                </p>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="shifts" className="space-y-4">
          {isSuper && noRate && (
            <div className="flex items-start gap-2 rounded-lg border border-warning/40 bg-warning/10 px-3 py-2 text-sm">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning-foreground" />
              <span>Ставка смены не задана, выплаты считаются нулевыми. Укажите её в «Ставках».</span>
            </div>
          )}

          <div className="grid gap-4 sm:grid-cols-3">
            <Metric
              icon={Banknote}
              label="К выплате"
              value={rub(shifts.data?.totals.payout_rub ?? 0)}
              hint={`${shifts.data?.totals.shifts ?? 0} смен`}
            />
            <Metric
              icon={Flame}
              label="Высоконагруженных смен"
              value={shifts.data?.totals.high_load_shifts ?? 0}
              hint={`от ${shifts.data?.settings.high_load_tickets ?? 20} обращений`}
            />
            <Metric
              icon={AlertTriangle}
              label="Смен с нарушением SLA"
              value={shifts.data?.totals.breach_shifts ?? 0}
              hint="KPI ниже 80%"
            />
          </div>

          {isSuper && (
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-base">По менеджерам</CardTitle>
              </CardHeader>
              <CardContent>
                {shifts.data?.by_cm.length ? (
                  <div className="space-y-1.5">
                    {shifts.data.by_cm.map((cm) => (
                      <div
                        key={cm.cm_id}
                        className="flex flex-col gap-2 rounded-lg border px-3 py-2.5 sm:flex-row sm:items-center sm:gap-3"
                      >
                        <span className="min-w-0 sm:w-52">
                          <span className="block truncate text-sm font-medium">
                            {cm.display_name || cm.username}
                          </span>
                          <span className="text-xs text-muted-foreground">
                            {cm.shifts} смен · {cm.claimed} обращений
                          </span>
                        </span>
                        <span className="flex flex-wrap items-center gap-2 sm:flex-1">
                          <KpiBadge percent={cm.kpi_percent} scale={rules.payout_tiers} />
                          {cm.high_load_shifts > 0 && (
                            <Badge variant="secondary" className="gap-1">
                              <Flame className="h-3 w-3" />
                              {cm.high_load_shifts}
                            </Badge>
                          )}
                          {/* §8.4: последствия зависят от числа смен подряд ниже порога. */}
                          {cm.warning && (
                            <Badge
                              className={cn(
                                "gap-1",
                                cm.warning === "termination"
                                  ? "bg-destructive text-destructive-foreground"
                                  : "bg-warning text-warning-foreground",
                              )}
                              title={`${cm.consecutive_breaches} смены подряд с KPI ниже 80%`}
                            >
                              <AlertTriangle className="h-3 w-3" />
                              {cm.warning_label}
                            </Badge>
                          )}
                        </span>
                        <span className="text-sm font-medium tabular-nums sm:w-24 sm:text-right">
                          {rub(cm.payout_rub)}
                        </span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-sm text-muted-foreground">За этот период закрытых смен нет.</p>
                )}
              </CardContent>
            </Card>
          )}

          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-base">Смены</CardTitle>
            </CardHeader>
            <CardContent>
              {shifts.isLoading ? (
                <Skeleton className="h-40 w-full" />
              ) : shifts.data?.shifts.length ? (
                <div className="space-y-1.5">
                  {shifts.data.shifts.map((row) => (
                    <ShiftRow
                      key={row.id}
                      row={row}
                      showName={!!isSuper}
                      scale={rules.payout_tiers}
                      onOpen={() => openReport(row)}
                    />
                  ))}
                </div>
              ) : (
                <p className="text-sm text-muted-foreground">За этот период закрытых смен нет.</p>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>

      {engagement.data && engagement.data.totals.checks > 0 && (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="flex items-center gap-2 text-base">
              <BellRing className="h-4 w-4" />
              Вовлечённость
            </CardTitle>
            <p className="text-xs text-muted-foreground">
              Как быстро закрывают напоминание «проверьте открытые тикеты».
              Норма — до {Math.round(engagement.data.totals.target_seconds / 60)} минут.
            </p>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="grid gap-3 sm:grid-cols-3">
              <Metric
                icon={Timer}
                label="Средний отклик"
                value={formatDuration(engagement.data.totals.avg_seconds) || "—"}
                hint={`${engagement.data.totals.answered} из ${engagement.data.totals.checks} проверок`}
              />
              <Metric
                icon={AlertTriangle}
                label="Дольше нормы"
                value={engagement.data.totals.over_target}
                hint={`порог ${Math.round(engagement.data.totals.target_seconds / 60)} мин`}
              />
              <Metric
                icon={AlertTriangle}
                label="Без реакции"
                value={engagement.data.totals.ignored}
                hint="напоминание так и не закрыли"
              />
            </div>

            <div className="space-y-1.5">
              {engagement.data.by_cm.map((cm) => (
                <div
                  key={cm.cm_id}
                  className="flex flex-col gap-1 rounded-lg border px-3 py-2 sm:flex-row sm:items-center sm:gap-3"
                >
                  <span className="min-w-0 truncate text-sm font-medium sm:w-52">
                    {cm.display_name || cm.username}
                  </span>
                  <span className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground sm:flex-1">
                    <span>проверок <b className="text-foreground tabular-nums">{cm.checks}</b></span>
                    <span>дольше нормы <b className="text-foreground tabular-nums">{cm.over_target}</b></span>
                    {cm.ignored > 0 && (
                      <span className="text-destructive">без реакции {cm.ignored}</span>
                    )}
                    <span>худший <b className="text-foreground">{formatDuration(cm.worst_seconds) || "—"}</b></span>
                  </span>
                  {/* Красным всё, что дольше эталонных трёх минут. */}
                  <span
                    className={cn(
                      "text-sm font-semibold tabular-nums sm:w-20 sm:text-right",
                      cm.avg_seconds == null
                        ? "text-muted-foreground"
                        : cm.avg_seconds > engagement.data!.totals.target_seconds
                          ? "text-destructive"
                          : "text-success",
                    )}
                  >
                    {formatDuration(cm.avg_seconds) || "—"}
                  </span>
                </div>
              ))}
            </div>
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="flex items-center gap-2 text-base">
            <Timer className="h-4 w-4" />
            Как считается KPI
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-sm text-muted-foreground">
          <p>
            Обращение засчитывается, когда выполнены оба условия: первая реакция не позже{" "}
            {formatDuration(rules.first_response_seconds)} и к{" "}
            {formatDuration(rules.resolution_seconds)} отправлено решение, окончательный ответ или
            статус разбирательства. «Впритык» — уложились с запасом меньше{" "}
            {formatDuration(rules.borderline_seconds)}.
          </p>
          <p>
            Взятые и оставшиеся без ответа в KPI не идут: регламент меряет долю обработанных, а не
            тронутых. В таблице обращений они видны отдельно.
          </p>
          <p>
            Выплата:{" "}
            {[...rules.payout_tiers]
              .sort((a, b) => b.percent - a.percent)
              .map((tier) => `от ${tier.percent}% — ${Math.round(tier.share * 100)}% смены`)
              .join(", ")}
            . Ниже {rules.breach_percent}% — нарушение SLA: одна смена — предупреждение,
            две подряд — последнее, три — прекращение сотрудничества.
          </p>
        </CardContent>
      </Card>

      <Dialog open={report !== null} onOpenChange={(v) => !v && setReport(null)}>
        <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>Отчёт по смене{report?.name ? ` · ${report.name}` : ""}</DialogTitle>
          </DialogHeader>
          {report && <ShiftReportCard report={report.report} cmName={report.name} />}
        </DialogContent>
      </Dialog>
    </div>
  );
}
