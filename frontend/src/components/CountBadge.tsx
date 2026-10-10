import { cn } from "@/lib/utils";

/** Small numeric pill for "how many things want attention". Renders nothing at
 *  zero — an empty badge is noise. */
export function CountBadge({
  count,
  className,
  tone = "primary",
  label,
}: {
  count: number | undefined;
  className?: string;
  // onAccent — для значка, лежащего на заливке основного цвета: там обычный
  // вариант слился бы с фоном, поэтому цвета меняются местами.
  tone?: "primary" | "warning" | "onAccent";
  label?: string; // screen-reader wording, e.g. "новых тикетов"
}) {
  if (!count) return null;
  const tones = {
    primary: "bg-primary text-primary-foreground",
    warning: "bg-warning text-warning-foreground",
    onAccent: "bg-primary-foreground text-primary",
  };
  return (
    <span
      aria-label={label ? `${count} ${label}` : undefined}
      className={cn(
        "inline-flex h-4 min-w-4 items-center justify-center rounded-full px-1 text-[10px] font-semibold leading-none tabular-nums",
        tones[tone],
        className,
      )}
    >
      {count > 99 ? "99+" : count}
    </span>
  );
}
