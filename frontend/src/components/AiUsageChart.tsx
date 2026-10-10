import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import type { AiStats } from "@/lib/api";

/** Сколько сообщений обработал ИИ за бакет. Те же бакеты, что у графика КМ:
 *  день — по часам, неделя и месяц — по дням. */
export function AiUsageChart({ series }: { series: AiStats["series"] }) {
  const hasData = series.some((b) => b.count > 0);

  if (!hasData) {
    return (
      <div className="flex h-[220px] items-center justify-center rounded-lg border border-dashed text-sm text-muted-foreground">
        За этот период ИИ ничего не обрабатывал
      </div>
    );
  }

  return (
    <ResponsiveContainer width="100%" height={220}>
      <AreaChart data={series} margin={{ top: 8, right: 8, bottom: 0, left: -20 }}>
        <defs>
          <linearGradient id="aiUsageFill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="oklch(var(--primary))" stopOpacity={0.35} />
            <stop offset="100%" stopColor="oklch(var(--primary))" stopOpacity={0.02} />
          </linearGradient>
        </defs>
        <CartesianGrid strokeDasharray="3 3" stroke="oklch(var(--border))" vertical={false} />
        <XAxis
          dataKey="bucket"
          tick={{ fontSize: 11, fill: "oklch(var(--muted-foreground))" }}
          tickLine={false}
          axisLine={false}
          interval="preserveStartEnd"
          minTickGap={24}
        />
        <YAxis
          allowDecimals={false}
          tick={{ fontSize: 11, fill: "oklch(var(--muted-foreground))" }}
          tickLine={false}
          axisLine={false}
          width={40}
        />
        <Tooltip
          cursor={{ stroke: "oklch(var(--border))", strokeWidth: 1 }}
          content={({ active, payload, label }) => {
            if (!active || !payload?.length) return null;
            const bucket = payload[0].payload as AiStats["series"][number];
            return (
              <div className="rounded-lg border bg-popover px-3 py-2 text-xs shadow-lg">
                <div className="font-medium text-popover-foreground">{label}</div>
                <div className="text-muted-foreground">Обработано: {bucket.count}</div>
              </div>
            );
          }}
        />
        <Area
          type="monotone"
          dataKey="count"
          stroke="oklch(var(--primary))"
          strokeWidth={2}
          fill="url(#aiUsageFill)"
        />
      </AreaChart>
    </ResponsiveContainer>
  );
}
