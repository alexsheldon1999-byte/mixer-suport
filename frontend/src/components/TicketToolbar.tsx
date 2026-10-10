import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Filter, Search, X } from "lucide-react";

import { TopicFilter, type TopicFilterValue } from "@/components/TopicFilter";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export type SourceFilterValue = "all" | "telegram" | "discord";

const SOURCES: { value: SourceFilterValue; label: string }[] = [
  { value: "all", label: "Все" },
  { value: "telegram", label: "Telegram" },
  { value: "discord", label: "Discord" },
];

const EASE = { duration: 0.24, ease: [0.2, 0.6, 0.2, 1] as const };

// На широком экране панель выезжает влево от кнопок.
const SLIDE = {
  initial: { width: 0, opacity: 0 },
  animate: { width: "auto", opacity: 1 },
  exit: { width: 0, opacity: 0 },
  transition: EASE,
};

// На телефоне места слева нет: десять чипов не влезают ни в какую полосу и
// раньше обрезались посреди слова. Там панель раскрывается вниз во всю ширину.
const DROP = {
  initial: { height: 0, opacity: 0 },
  animate: { height: "auto", opacity: 1 },
  exit: { height: 0, opacity: 0 },
  transition: EASE,
};

const NARROW = "(max-width: 639px)"; // граница sm в Tailwind

function useNarrowScreen(): boolean {
  const [narrow, setNarrow] = useState(() => window.matchMedia(NARROW).matches);
  useEffect(() => {
    const query = window.matchMedia(NARROW);
    const sync = () => setNarrow(query.matches);
    query.addEventListener("change", sync);
    return () => query.removeEventListener("change", sync);
  }, []);
  return narrow;
}

/** Панель над списком: две неподвижные иконки справа, содержимое выезжает
 *  влево от них.
 *
 *  Кнопки не двигаются намеренно — по ним попадают не глядя, и если бы они
 *  ездили вслед за раскрытой панелью, второе нажатие промахивалось бы.
 *
 *  Фильтры и поиск делят одну строку и вытесняют друг друга: вдвоём они не
 *  помещаются на телефоне, а открывать оба разом всё равно незачем. */
export function TicketToolbar({
  topic,
  onTopicChange,
  source,
  onSourceChange,
  query,
  onQueryChange,
}: {
  topic: TopicFilterValue;
  onTopicChange: (v: TopicFilterValue) => void;
  source: SourceFilterValue;
  onSourceChange: (v: SourceFilterValue) => void;
  query: string;
  onQueryChange: (v: string) => void;
}) {
  const [open, setOpen] = useState<"filters" | "search" | null>(null);
  // Поле живёт своей жизнью, наверх запрос уходит с задержкой: иначе каждая
  // буква — отдельный запрос к серверу, а на мобильной сети это заметно.
  const [draft, setDraft] = useState(query);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (draft === query) return;
    const timer = window.setTimeout(() => onQueryChange(draft), 300);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft]);

  // Открыли поиск — курсор сразу в поле, иначе нужен второй клик.
  useEffect(() => {
    if (open === "search") input.current?.focus();
  }, [open]);

  const filtersActive = topic !== "all" || source !== "all";

  const toggleSearch = () => {
    if (open === "search") {
      setOpen(null);
      setDraft("");
      onQueryChange("");
    } else {
      setOpen("search");
    }
  };

  const narrow = useNarrowScreen();
  const anim = narrow ? DROP : SLIDE;

  return (
    // Телефон: кнопки строкой, панель под ними. Десктоп: всё в одну строку,
    // панель слева от кнопок — порядок задаётся order, разметка одна.
    <div className="flex flex-col items-stretch gap-2 sm:flex-row sm:items-center sm:justify-end sm:gap-1">
      {/* Кнопки не двигаются при раскрытии: по ним попадают не глядя. */}
      <div className="order-1 flex items-center justify-end gap-1 sm:order-2">
        <Button
          variant="ghost"
          size="icon"
          onClick={() => setOpen((v) => (v === "filters" ? null : "filters"))}
          aria-expanded={open === "filters"}
          aria-label="Фильтры"
          title="Фильтры"
          className={cn("relative h-11 w-11 shrink-0 sm:h-10 sm:w-10", open === "filters" && "bg-secondary")}
        >
          <Filter className="h-4 w-4" />
          {filtersActive && (
            <span className="absolute right-1.5 top-1.5 h-1.5 w-1.5 rounded-full bg-primary" />
          )}
        </Button>

        <Button
          variant="ghost"
          size="icon"
          onClick={toggleSearch}
          aria-expanded={open === "search"}
          aria-label="Поиск по тикетам"
          title="Поиск по тикетам"
          // 44px — минимальная цель нажатия по гайдлайнам Apple и Material.
          className={cn("relative h-11 w-11 shrink-0 sm:h-10 sm:w-10", open === "search" && "bg-secondary")}
        >
          <Search className="h-4 w-4" />
          {open !== "search" && query && (
            <span className="absolute right-1.5 top-1.5 h-1.5 w-1.5 rounded-full bg-primary" />
          )}
        </Button>
      </div>

      <AnimatePresence initial={false} mode="wait">
        {open === "filters" && (
          <motion.div key="filters" {...anim} className="order-2 min-w-0 overflow-hidden sm:order-1">
            {/* На телефоне чипы переносятся по строкам: видно все сразу и
                ничего не обрезано. На десктопе строка одна. */}
            <div className="flex flex-wrap items-center gap-2 sm:flex-nowrap sm:pr-1">
              {/* На всю ширину — иначе группа не сжимается и снова уезжает за край. */}
              <TopicFilter
                value={topic}
                onChange={onTopicChange}
                className="w-full flex-wrap sm:w-auto sm:flex-nowrap"
              />
              <div className="flex shrink-0 flex-wrap gap-1 rounded-lg bg-muted p-1 sm:flex-nowrap">
                {SOURCES.map((s) => (
                  <button
                    key={s.value}
                    onClick={() => onSourceChange(s.value)}
                    aria-pressed={source === s.value}
                    className={cn(
                      "flex min-h-[44px] shrink-0 items-center whitespace-nowrap rounded-md px-3",
                      "text-xs font-medium transition-colors sm:min-h-0 sm:py-1",
                      source === s.value
                        ? "bg-primary text-primary-foreground shadow-sm"
                        : "text-muted-foreground hover:text-foreground",
                    )}
                  >
                    {s.label}
                  </button>
                ))}
              </div>
            </div>
          </motion.div>
        )}

        {open === "search" && (
          <motion.div key="search" {...anim} className="order-2 min-w-0 overflow-hidden sm:order-1">
            <div className="relative sm:pr-1">
              <input
                ref={input}
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => e.key === "Escape" && toggleSearch()}
                placeholder="Слово из переписки, ник или код"
                className={cn(
                  "h-11 w-full rounded-lg border bg-background pl-3 pr-9 text-sm sm:h-9 sm:w-[min(70vw,22rem)]",
                  "placeholder:text-muted-foreground focus-visible:outline-none",
                  "focus-visible:ring-2 focus-visible:ring-ring",
                )}
              />
              {draft && (
                <button
                  type="button"
                  onClick={() => {
                    setDraft("");
                    onQueryChange("");
                    input.current?.focus();
                  }}
                  aria-label="Очистить поиск"
                  className="absolute right-3 top-1/2 -translate-y-1/2 p-1 text-muted-foreground hover:text-foreground"
                >
                  <X className="h-4 w-4" />
                </button>
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
