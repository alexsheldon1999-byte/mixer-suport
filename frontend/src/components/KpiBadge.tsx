import { cn } from "@/lib/utils";

/** Оттенки ступеней — от лучшей к худшей.
 *
 *  Цвет текста берётся из самого токена, а не из его *-foreground: последний
 *  рассчитан на заливку в полную силу и на светлой подложке оказывается белым
 *  по светлому. */
const TONES = [
  "bg-success/15 text-success border-success/30",
  "bg-primary/10 text-foreground border-primary/30",
  "bg-warning/20 text-warning-foreground border-warning/40",
];
const WORST = "bg-destructive/15 text-destructive border-destructive/30";

/** Шкала выплаты по умолчанию — значения регламента §8.3. Реальную задаёт
 *  супервайзер в настройках, и тогда она приходит сюда параметром. */
const DEFAULT_TIERS = [
  { percent: 92, share: 1 },
  { percent: 88, share: 0.75 },
  { percent: 80, share: 0.5 },
];

export type KpiScale = { percent: number; share: number }[];

export function kpiTier(percent: number | null | undefined, scale: KpiScale = DEFAULT_TIERS) {
  if (percent == null) return null;
  const sorted = [...scale].sort((a, b) => b.percent - a.percent);
  const index = sorted.findIndex((tier) => percent >= tier.percent);
  if (index === -1) {
    return { from: 0, label: "нарушение SLA", tone: WORST };
  }
  const tier = sorted[index];
  return {
    from: tier.percent,
    label: `${Math.round(tier.share * 100)}% смены`,
    tone: TONES[Math.min(index, TONES.length - 1)],
  };
}

/** KPI с подписью, во что он превращается по деньгам.
 *
 *  Голая цифра ничего не значит: 88% и 91% выглядят почти одинаково, а
 *  выплата за них различается на четверть смены. */
export function KpiBadge({
  percent,
  withLabel = true,
  className,
  scale,
}: {
  percent: number | null | undefined;
  withLabel?: boolean;
  className?: string;
  /** Настроенная шкала выплаты. Не передали — берутся значения регламента. */
  scale?: KpiScale;
}) {
  const tier = kpiTier(percent, scale);
  if (!tier) {
    return (
      <span className={cn("text-sm text-muted-foreground", className)} title="за смену не было обращений">
        —
      </span>
    );
  }
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs font-medium",
        tier.tone,
        className,
      )}
    >
      <span className="tabular-nums">{percent!.toFixed(1)}%</span>
      {withLabel && <span className="opacity-70">· {tier.label}</span>}
    </span>
  );
}
