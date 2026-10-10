import { useQuery } from "@tanstack/react-query";

import { getTopicsEnabled, type Ticket } from "@/lib/api";
import { TOPICS, type TopicId } from "@/lib/topics";
import { cn } from "@/lib/utils";

export type TopicFilterValue = TopicId | "all";

// Порядок кнопок — тот же, что и порядок приоритетов в очереди.
const ORDER: TopicId[] = ["finance", "authorization", "gameplay", "other"];

/** Фильтр очереди по теме обращения.
 *
 *  Показывается, когда у ИИ включён режим определения тем: набор кнопок тогда
 *  постоянный, и менеджер не гадает, куда делся фильтр. Привязка к настройке, а
 *  не к содержимому списка — иначе кнопки скакали бы при каждом обновлении. */
export function TopicFilter({
  value,
  onChange,
  className,
}: {
  value: TopicFilterValue;
  onChange: (v: TopicFilterValue) => void;
  className?: string;
}) {
  const { data } = useQuery({
    queryKey: ["ai-topics-enabled"],
    queryFn: getTopicsEnabled,
    staleTime: 60_000, // режим меняют редко — незачем спрашивать на каждом обновлении списка
  });

  if (!data?.enabled) return null;

  const options: { value: TopicFilterValue; label: string }[] = [
    { value: "all", label: "Все темы" },
    ...ORDER.map((id) => ({ value: id as TopicFilterValue, label: TOPICS[id] })),
  ];

  return (
    <div className={cn("flex shrink-0 gap-1 rounded-lg bg-muted p-1", className)}
         role="group" aria-label="Фильтр по теме обращения">
      {options.map((o) => (
        <button
          key={o.value}
          onClick={() => onChange(o.value)}
          aria-pressed={value === o.value}
          className={cn(
            "flex shrink-0 items-center whitespace-nowrap rounded-md px-3 py-1 text-xs font-medium transition-colors",
            "min-h-[44px] sm:min-h-0",
            value === o.value
              ? "bg-primary text-primary-foreground shadow-sm"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** Отбор по выбранной теме. Вынесено сюда, чтобы страницы не повторяли условие. */
export function byTopic(tickets: Ticket[] | undefined, topic: TopicFilterValue): Ticket[] | undefined {
  if (!tickets || topic === "all") return tickets;
  return tickets.filter((t) => t.topic === topic);
}
