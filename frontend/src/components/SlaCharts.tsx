import {
  Bar, BarChart, CartesianGrid, Cell, Line, LineChart, ReferenceLine,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { SlaStats } from "@/lib/api";
import { cn } from "@/lib/utils";

const AXIS = { fontSize: 11, fill: "oklch(var(--muted-foreground))" };

function Frame({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">{title}</CardTitle>
        {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
      </CardHeader>
      <CardContent>{children}</CardContent>
    </Card>
  );
}

/** Динамика KPI по дням с порогами регламента.
 *
 *  Пороги нарисованы линиями, а не подписаны в легенде: смысл графика в том,
 *  выше или ниже них идёт кривая. */
export function KpiTrend({ series, tiers = [] }: {
  series: SlaStats["series"];
  /** Настроенная шкала выплаты: по ней рисуются линии и подпись. */
  tiers?: { percent: number; share: number }[];
}) {
  const points = series.filter((p) => p.kpi_percent !== null);
  const lines = [...tiers].sort((a, b) => b.percent - a.percent).slice(0, 3);
  const strokes = ["var(--success)", "var(--warning)", "var(--destructive)"];
  return (
    <Frame
      title="Динамика KPI"
      hint={lines.length ? `Пороги выплаты: ${lines.map((t) => `${t.percent}%`).join(", ")}` : undefined}
    >
      {points.length === 0 ? (
        <p className="py-8 text-center text-sm text-muted-foreground">Данных за период нет</p>
      ) : (
        <ResponsiveContainer width="100%" height={220}>
          <LineChart data={points} margin={{ top: 8, right: 8, bottom: 0, left: -20 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="oklch(var(--border))" vertical={false} />
            <XAxis
              dataKey="date"
              tick={AXIS}
              tickFormatter={(d: string) => d.slice(8) + "." + d.slice(5, 7)}
              tickLine={false}
            />
            <YAxis domain={[0, 100]} tick={AXIS} tickLine={false} axisLine={false} />
            {lines.map((tier, i) => (
              <ReferenceLine
                key={tier.percent}
                y={tier.percent}
                stroke={`oklch(${strokes[Math.min(i, strokes.length - 1)]})`}
                strokeDasharray="4 4"
              />
            ))}
            <Tooltip
              contentStyle={{ fontSize: 12, borderRadius: 8 }}
              // Типы recharts здесь неудобны (значение может быть массивом);
              // подпись всегда простая, поэтому приводим руками.
              formatter={((value: number, _name: string, item: { payload?: { count?: number } }) =>
                [`${value}% · ${item?.payload?.count ?? 0} обращений`, "KPI"]) as never}
            />
            <Line
              type="monotone"
              dataKey="kpi_percent"
              stroke="oklch(var(--chart-1))"
              strokeWidth={2}
              dot={{ r: 3 }}
            />
          </LineChart>
        </ResponsiveContainer>
      )}
    </Frame>
  );
}

/** Распределение времени первой реакции. Столбики за границей SLA — красные. */
export function ReactionHistogram({ bars, thresholdSeconds }: {
  bars: SlaStats["histogram"];
  /** Настроенный порог первой реакции — он же в подписи. */
  thresholdSeconds?: number;
}) {
  const empty = bars.every((b) => b.count === 0);
  const limit = thresholdSeconds
    ? `${Math.round(thresholdSeconds / 60) || 1} мин`
    : "порога";
  return (
    <Frame title="Время первой реакции" hint={`Красное — позже ${limit}, вне SLA`}>
      {empty ? (
        <p className="py-8 text-center text-sm text-muted-foreground">Данных за период нет</p>
      ) : (
        <ResponsiveContainer width="100%" height={220}>
          <BarChart data={bars} margin={{ top: 8, right: 8, bottom: 0, left: -20 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="oklch(var(--border))" vertical={false} />
            <XAxis dataKey="label" tick={AXIS} tickLine={false} interval={0} />
            <YAxis tick={AXIS} tickLine={false} axisLine={false} allowDecimals={false} />
            <Tooltip contentStyle={{ fontSize: 12, borderRadius: 8 }} formatter={((v: number) => [v, "обращений"]) as never} />
            <Bar dataKey="count" radius={[4, 4, 0, 0]}>
              {bars.map((bar, i) => (
                <Cell key={i} fill={bar.over_sla ? "oklch(var(--destructive))" : "oklch(var(--success))"} />
              ))}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      )}
    </Frame>
  );
}

const HOURS = Array.from({ length: 24 }, (_, h) => h);
const WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];

/** Тепловая карта «час × день недели».
 *
 *  Показывает не качество людей, а дыры в расписании: если провалы собраны в
 *  одном углу, вопрос к числу слотов, а не к менеджерам. Своя вёрстка вместо
 *  библиотеки — это обычная сетка из 168 ячеек. */
export function LoadHeatmap({ cells }: { cells: SlaStats["heatmap"] }) {
  const map = new Map(cells.map((c) => [`${c.weekday}:${c.hour}`, c]));
  const max = Math.max(1, ...cells.map((c) => c.count));

  return (
    <Frame title="Нагрузка по часам" hint="Насыщенность — число обращений, красная точка — KPI ниже 80%">
      <div className="overflow-x-auto">
        <div className="min-w-[34rem]">
          <div className="flex gap-[2px] pl-7">
            {HOURS.map((h) => (
              <span key={h} className="w-4 text-center text-[9px] tabular-nums text-muted-foreground">
                {h % 3 === 0 ? h : ""}
              </span>
            ))}
          </div>
          {WEEKDAYS.map((label, weekday) => (
            <div key={label} className="mt-[2px] flex items-center gap-[2px]">
              <span className="w-7 text-[10px] text-muted-foreground">{label}</span>
              {HOURS.map((hour) => {
                const cell = map.get(`${weekday}:${hour}`);
                const share = cell ? cell.count / max : 0;
                const bad = cell?.kpi_percent != null && cell.kpi_percent < 80;
                return (
                  <span
                    key={hour}
                    title={
                      cell
                        ? `${label} ${hour}:00 — ${cell.count} обращений${cell.kpi_percent != null ? `, KPI ${cell.kpi_percent}%` : ""}`
                        : `${label} ${hour}:00 — пусто`
                    }
                    className={cn(
                      "relative h-4 w-4 rounded-[3px]",
                      share === 0 ? "bg-muted" : "bg-primary",
                    )}
                    style={share > 0 ? { opacity: 0.25 + share * 0.75 } : undefined}
                  >
                    {bad && (
                      <span className="absolute -right-px -top-px h-1.5 w-1.5 rounded-full bg-destructive" />
                    )}
                  </span>
                );
              })}
            </div>
          ))}
        </div>
      </div>
    </Frame>
  );
}
