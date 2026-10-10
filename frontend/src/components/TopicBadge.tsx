import { PRIORITY_STYLE, topicLabel } from "@/lib/topics";
import { cn } from "@/lib/utils";

/** Topic determined by AI, coloured by the priority it implies. Renders nothing
 *  until the ticket is classified — an "unknown" chip would be pure noise. */
export function TopicBadge({
  topic,
  priority,
  className,
}: {
  topic: string | null | undefined;
  priority: number | undefined;
  className?: string;
}) {
  const label = topicLabel(topic);
  if (!label) return null;
  const style = PRIORITY_STYLE[priority ?? 4] ?? PRIORITY_STYLE[4];
  return (
    <span
      title={`Приоритет: ${style.label.toLowerCase()}`}
      className={cn(
        "inline-flex h-4 items-center rounded-full px-1.5 text-[10px] font-medium leading-none",
        style.className,
        className,
      )}
    >
      {label}
    </span>
  );
}
