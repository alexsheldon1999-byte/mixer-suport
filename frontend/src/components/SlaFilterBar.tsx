import { Check, ChevronDown, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu, DropdownMenuCheckboxItem, DropdownMenuContent, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type { SlaFilters, SlaOptions, SlaVerdict } from "@/lib/api";
import { sourceLabel } from "@/lib/sources";
import { TOPICS, type TopicId } from "@/lib/topics";
import { TOURNAMENTS, type TournamentId } from "@/lib/tournaments";
import { cn } from "@/lib/utils";

const PERIODS = [
  { value: "week", label: "Неделя" },
  { value: "month", label: "Месяц" },
  { value: "quarter", label: "Квартал" },
  { value: "custom", label: "Период" },
] as const;

/** Выпадающий список с галочками. Один компонент на все измерения —
 *  фильтров много, и каждому своя разметка не нужна. */
function MultiSelect<T extends string | number>({
  label, options, selected, onChange,
}: {
  label: string;
  options: { value: T; label: string }[];
  selected: T[];
  onChange: (values: T[]) => void;
}) {
  if (options.length === 0) return null;
  const toggle = (value: T) =>
    onChange(selected.includes(value) ? selected.filter((v) => v !== value) : [...selected, value]);

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="outline"
          size="sm"
          className={cn("h-9 gap-1.5", selected.length > 0 && "border-primary/50 bg-primary/5")}
        >
          {label}
          {selected.length > 0 && (
            <span className="rounded-full bg-primary px-1.5 text-[10px] font-semibold text-primary-foreground">
              {selected.length}
            </span>
          )}
          <ChevronDown className="h-3.5 w-3.5 opacity-60" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="max-h-80 overflow-y-auto">
        {options.map((option) => (
          <DropdownMenuCheckboxItem
            key={String(option.value)}
            checked={selected.includes(option.value)}
            onCheckedChange={() => toggle(option.value)}
            onSelect={(e) => e.preventDefault()} // список остаётся открытым: выбирают обычно несколько
          >
            {option.label}
          </DropdownMenuCheckboxItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** Трёхпозиционный флаг: неважно / да / нет. */
function TriToggle({
  label, value, onChange,
}: {
  label: string;
  value: boolean | undefined;
  onChange: (v: boolean | undefined) => void;
}) {
  const next = value === undefined ? true : value ? false : undefined;
  return (
    <Button
      variant="outline"
      size="sm"
      onClick={() => onChange(next)}
      className={cn("h-9 gap-1.5", value !== undefined && "border-primary/50 bg-primary/5")}
    >
      {label}
      {value === true && <Check className="h-3.5 w-3.5 text-success" />}
      {value === false && <X className="h-3.5 w-3.5 text-destructive" />}
    </Button>
  );
}

export function SlaFilterBar({
  filters, options, onChange, isSuper,
}: {
  filters: SlaFilters;
  options?: SlaOptions;
  onChange: (next: SlaFilters) => void;
  isSuper: boolean;
}) {
  const set = (patch: Partial<SlaFilters>) => onChange({ ...filters, ...patch });
  const dirty =
    (filters.cm_ids?.length || filters.tournaments?.length || filters.sources?.length ||
      filters.topics?.length || filters.verdicts?.length) ||
    filters.borderline !== undefined || filters.ai_handled !== undefined;

  return (
    <div className="flex flex-wrap items-center gap-2">
      <Tabs value={filters.period} onValueChange={(v) => set({ period: v as SlaFilters["period"] })}>
        <TabsList className="h-9">
          {PERIODS.map((p) => (
            <TabsTrigger key={p.value} value={p.value} className="h-7 px-3 text-xs">
              {p.label}
            </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>

      {filters.period === "custom" && (
        <div className="flex items-center gap-1.5">
          <Input
            type="date"
            className="h-9 w-[9.5rem]"
            value={filters.since || ""}
            onChange={(e) => set({ since: e.target.value })}
          />
          <span className="text-muted-foreground">—</span>
          <Input
            type="date"
            className="h-9 w-[9.5rem]"
            value={filters.until || ""}
            onChange={(e) => set({ until: e.target.value })}
          />
        </div>
      )}

      <MultiSelect
        label="Результат SLA"
        options={Object.entries(options?.verdicts || {}).map(([value, label]) => ({
          value: value as SlaVerdict, label,
        }))}
        selected={filters.verdicts || []}
        onChange={(verdicts) => set({ verdicts })}
      />

      {isSuper && (
        <MultiSelect
          label="Менеджер"
          options={(options?.cms || []).map((cm) => ({ value: cm.id, label: cm.name }))}
          selected={filters.cm_ids || []}
          onChange={(cm_ids) => set({ cm_ids })}
        />
      )}

      <MultiSelect
        label="Тема"
        options={(options?.topics || []).map((topic) => ({
          value: topic, label: TOPICS[topic as TopicId] || "Без темы",
        }))}
        selected={filters.topics || []}
        onChange={(topics) => set({ topics })}
      />

      <MultiSelect
        label="Источник"
        options={(options?.sources || []).map((source) => ({ value: source, label: sourceLabel(source) }))}
        selected={filters.sources || []}
        onChange={(sources) => set({ sources })}
      />

      <MultiSelect
        label="Турнир"
        options={(options?.tournaments || []).map((t) => ({ value: t, label: TOURNAMENTS[t as TournamentId] || t }))}
        selected={filters.tournaments || []}
        onChange={(tournaments) => set({ tournaments })}
      />

      <TriToggle
        label="Впритык"
        value={filters.borderline}
        onChange={(borderline) => set({ borderline })}
      />
      <TriToggle
        label="С участием ИИ"
        value={filters.ai_handled}
        onChange={(ai_handled) => set({ ai_handled })}
      />
      {/* Фильтра «с прошлой смены» здесь больше нет: перенесённые обращения
          в статистику времени не попадают вовсе — их ожидание не принадлежит
          ни одному менеджеру. */}

      {dirty && (
        <Button
          variant="ghost"
          size="sm"
          className="h-9 gap-1.5 text-muted-foreground"
          onClick={() => onChange({ period: filters.period, since: filters.since, until: filters.until, group: filters.group })}
        >
          <X className="h-3.5 w-3.5" />
          Сбросить
        </Button>
      )}
    </div>
  );
}
