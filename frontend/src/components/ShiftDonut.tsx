import { Cell, Pie, PieChart, ResponsiveContainer } from "recharts";

type Slice = { key: string; label: string; count: number };

/** Круговая диаграмма доли с легендой.
 *
 *  Кольцо, а не сплошной круг: в центре стоит итог, и «9 из 12» читается
 *  без пересчёта долей глазами. Легенда рядом обязательна — на печати цвета
 *  могут поехать, а подписи с числами останутся. */
export function ShiftDonut({
  title,
  slices,
  colors,
  empty = "нет данных",
}: {
  title: string;
  slices: Slice[];
  colors: (slice: Slice, index: number) => string;
  empty?: string;
}) {
  const total = slices.reduce((sum, s) => sum + s.count, 0);

  return (
    <div className="rounded-lg border p-3">
      <p className="text-xs font-medium text-muted-foreground">{title}</p>
      {total === 0 ? (
        <p className="mt-6 text-center text-sm text-muted-foreground">{empty}</p>
      ) : (
        <div className="mt-2 flex items-center gap-3">
          <div className="relative h-28 w-28 shrink-0">
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie
                  data={slices}
                  dataKey="count"
                  nameKey="label"
                  innerRadius="58%"
                  outerRadius="100%"
                  paddingAngle={slices.length > 1 ? 2 : 0}
                  stroke="none"
                  isAnimationActive={false}
                >
                  {slices.map((slice, i) => (
                    <Cell key={slice.key} fill={colors(slice, i)} />
                  ))}
                </Pie>
              </PieChart>
            </ResponsiveContainer>
            <span className="pointer-events-none absolute inset-0 flex items-center justify-center text-lg font-semibold tabular-nums">
              {total}
            </span>
          </div>

          {/* Подписи переносятся, а не обрезаются: «Крит…» вместо «Критично»
              делает легенду бесполезной именно там, где она важнее всего. */}
          <ul className="min-w-0 flex-1 space-y-1.5">
            {slices.map((slice, i) => (
              <li key={slice.key} className="flex items-start gap-2 text-xs leading-tight">
                <span
                  className="mt-0.5 h-2.5 w-2.5 shrink-0 rounded-full"
                  style={{ background: colors(slice, i) }}
                />
                <span className="min-w-0 flex-1">
                  {slice.label}
                  <span className="ml-1 whitespace-nowrap tabular-nums text-muted-foreground">
                    {slice.count} · {Math.round((slice.count / total) * 100)}%
                  </span>
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
