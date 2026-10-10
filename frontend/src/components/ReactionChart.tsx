import {
  Area,
  AreaChart,
  CartesianGrid,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import type { ReactionBucket } from "@/lib/api";
import { formatDuration } from "@/lib/format";
import { SLA_TARGET, slaColor, slaLabel } from "@/lib/sla";

/** Reaction time per bucket with a 3-minute SLA line and points coloured by threshold. */
export function ReactionChart({ series }: { series: ReactionBucket[] }) {
  const hasData = series.some((b) => b.count > 0);

  // Build a horizontal gradient so the line migrates between neighbouring
  // points' SLA colours. One stop per data point at its x-fraction.
  const points = series
    .map((b, i) => ({ i, v: b.avg_reaction_seconds }))
    .filter((p): p is { i: number; v: number } => p.v != null);
  const first = points[0]?.i ?? 0;
  const span = (points[points.length - 1]?.i ?? 0) - first || 1;
  const strokeColor =
    points.length > 1
      ? "url(#reactionStroke)"
      : points.length === 1
        ? slaColor(points[0].v)
        : "oklch(var(--muted-foreground))";

  const renderDot = (props: {
    cx?: number;
    cy?: number;
    index?: number;
    payload?: ReactionBucket;
  }) => {
    const { cx, cy, index, payload } = props;
    const v = payload?.avg_reaction_seconds ?? null;
    if (v == null || cx == null || cy == null) return <g key={`d-${index}`} />;
    return (
      <circle
        key={`d-${index}`}
        cx={cx}
        cy={cy}
        r={4}
        fill={slaColor(v)}
        stroke="oklch(var(--card))"
        strokeWidth={1.5}
      />
    );
  };

  return (
    <div className="space-y-3">
      <div className="h-64 w-full">
        {!hasData ? (
          <div className="flex h-full items-center justify-center rounded-lg border border-dashed text-sm text-muted-foreground">
            Нет данных за период
          </div>
        ) : (
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={series} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
              <defs>
                <linearGradient id="reactionFill" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="oklch(var(--muted-foreground))" stopOpacity={0.14} />
                  <stop offset="100%" stopColor="oklch(var(--muted-foreground))" stopOpacity={0.01} />
                </linearGradient>
                {points.length > 1 && (
                  <linearGradient id="reactionStroke" x1="0" y1="0" x2="1" y2="0">
                    {points.map((p) => (
                      <stop
                        key={p.i}
                        offset={`${((p.i - first) / span) * 100}%`}
                        stopColor={slaColor(p.v)}
                      />
                    ))}
                  </linearGradient>
                )}
              </defs>
              <CartesianGrid vertical={false} stroke="oklch(var(--border))" strokeDasharray="3 3" />
              <XAxis
                dataKey="bucket"
                tick={{ fill: "oklch(var(--muted-foreground))", fontSize: 11 }}
                tickLine={false}
                axisLine={{ stroke: "oklch(var(--border))" }}
                interval="preserveStartEnd"
                minTickGap={16}
              />
              <YAxis
                tick={{ fill: "oklch(var(--muted-foreground))", fontSize: 11 }}
                tickLine={false}
                axisLine={false}
                width={44}
                domain={[0, (max: number) => Math.max(Math.ceil(max * 1.15), 240)]}
                tickFormatter={(v) => formatDuration(v)}
              />
              <ReferenceLine
                y={SLA_TARGET}
                stroke="oklch(var(--success))"
                strokeDasharray="5 4"
                strokeWidth={1.5}
                label={{
                  value: "эталон 3 мин",
                  position: "insideTopRight",
                  fill: "oklch(var(--success))",
                  fontSize: 11,
                  fontWeight: 600,
                }}
              />
              <Tooltip
                cursor={{ stroke: "oklch(var(--border))", strokeWidth: 1 }}
                content={({ active, payload, label }) => {
                  if (!active || !payload?.length) return null;
                  const b = payload[0].payload as ReactionBucket;
                  return (
                    <div className="rounded-lg border bg-popover px-3 py-2 text-xs shadow-lg">
                      <div className="font-medium text-popover-foreground">{label}</div>
                      <div className="mt-1 flex items-center gap-1.5">
                        <span
                          className="h-2 w-2 rounded-full"
                          style={{ background: slaColor(b.avg_reaction_seconds) }}
                        />
                        <span className="text-muted-foreground">
                          {formatDuration(b.avg_reaction_seconds)} · {slaLabel(b.avg_reaction_seconds)}
                        </span>
                      </div>
                      <div className="text-muted-foreground">Ответов: {b.count}</div>
                    </div>
                  );
                }}
              />
              <Area
                type="monotone"
                dataKey="avg_reaction_seconds"
                connectNulls
                stroke={strokeColor}
                strokeWidth={2.5}
                fill="url(#reactionFill)"
                dot={renderDot}
                activeDot={renderDot}
              />
            </AreaChart>
          </ResponsiveContainer>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
        <span className="inline-flex items-center gap-1.5">
          <span className="h-2 w-2 rounded-full bg-success" /> ≤ 3 мин
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="h-2 w-2 rounded-full bg-warning" /> 3–5 мин
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="h-2 w-2 rounded-full bg-destructive" /> &gt; 5 мин
        </span>
      </div>
    </div>
  );
}
