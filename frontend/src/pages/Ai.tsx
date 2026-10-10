import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Bot, Check, Coins, Loader2 } from "lucide-react";
import { toast } from "sonner";

import { AiUsageChart } from "@/components/AiUsageChart";
import { StatCard } from "@/components/StatCard";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ApiError, getAiSettings, getAiStats, updateAiSettings, type StatsRange } from "@/lib/api";
import { cn } from "@/lib/utils";

const RANGES: { value: StatsRange; label: string }[] = [
  { value: "day", label: "День" },
  { value: "week", label: "Неделя" },
  { value: "month", label: "Месяц" },
];

/** Режимы, для которых имеет смысл выбирать темы. */
const NEEDS_TOPICS = "auto";

export default function Ai() {
  const qc = useQueryClient();
  const [range, setRange] = useState<StatsRange>("day");

  const settings = useQuery({ queryKey: ["ai-settings"], queryFn: getAiSettings });
  const stats = useQuery({
    queryKey: ["ai-stats", range],
    queryFn: () => getAiStats(range),
    refetchInterval: 15000,
  });

  // Локальный черновик настроек: применяются кнопкой, а не по каждому клику.
  const [mode, setMode] = useState<string>("classify");
  const [topics, setTopics] = useState<string[]>([]);
  useEffect(() => {
    if (settings.data) {
      setMode(settings.data.mode);
      setTopics(settings.data.auto_topics);
    }
  }, [settings.data]);

  const save = useMutation({
    mutationFn: () => updateAiSettings(mode, topics),
    onSuccess: () => {
      toast.success("Режим сохранён");
      qc.invalidateQueries({ queryKey: ["ai-settings"] });
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось сохранить"),
  });

  const drafts = stats.data?.drafts ?? {};
  const decided = (drafts.accepted ?? 0) + (drafts.edited ?? 0) + (drafts.rejected ?? 0);
  const draftAccuracy = decided
    ? `${Math.round(((drafts.accepted ?? 0) / decided) * 100)}% (${drafts.accepted ?? 0} из ${decided})`
    : "—";

  const data = settings.data;
  const dirty = !!data && (mode !== data.mode || topics.join() !== data.auto_topics.join());
  const selectedMode = data?.modes.find((m) => m.id === mode);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Искусственный интеллект</h1>
        <p className="text-sm text-muted-foreground">
          Сколько обращений обработал ИИ и в каком режиме он работает.
        </p>
      </div>

      {data && !data.provider_ready && (
        <div className="flex items-start gap-2 rounded-xl border border-warning/40 bg-warning/10 px-4 py-3 text-sm">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
          <div>
            <p className="font-medium">ИИ не подключён</p>
            <p className="text-muted-foreground">
              В окружении нет ключа или выключен рубильник <code>AI_ENABLED</code>. Режим ниже
              сохранится, но обращения обрабатываться не будут.
            </p>
          </div>
        </div>
      )}

      {/* Показатели */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          icon={Bot}
          label={`Обработано ИИ · ${RANGES.find((r) => r.value === range)!.label.toLowerCase()}`}
          value={stats.data?.total ?? 0}
        />
        <StatCard
          icon={Coins}
          label="Токены (вход / выход)"
          value={`${stats.data?.tokens_in ?? 0} / ${stats.data?.tokens_out ?? 0}`}
        />
        <StatCard
          icon={Coins}
          label="Стоимость за период"
          value={`$${(stats.data?.cost_usd ?? 0).toFixed(4)}`}
        />
        <StatCard icon={Check} label="Черновиков принято без правок" value={draftAccuracy} />
      </div>

      {/* График */}
      <Card>
        <CardContent className="p-4">
          <div className="mb-3 flex items-center justify-between">
            <span className="text-sm font-medium">Обработано сообщений</span>
            <Tabs value={range} onValueChange={(v) => setRange(v as StatsRange)}>
              <TabsList className="h-8">
                {RANGES.map((r) => (
                  <TabsTrigger key={r.value} value={r.value} className="h-6 px-2.5 text-xs">
                    {r.label}
                  </TabsTrigger>
                ))}
              </TabsList>
            </Tabs>
          </div>
          {stats.isLoading ? (
            <Skeleton className="h-[220px] w-full rounded-lg" />
          ) : (
            <AiUsageChart series={stats.data?.series ?? []} />
          )}
        </CardContent>
      </Card>

      {/* Режим работы */}
      <Card>
        <CardContent className="space-y-4 p-4">
          <div className="flex items-center justify-between">
            <span className="text-sm font-medium">Режим работы</span>
            {data && <span className="text-xs text-muted-foreground">Модель: {data.model}</span>}
          </div>

          {settings.isLoading ? (
            <div className="space-y-2">
              {Array.from({ length: 4 }).map((_, i) => (
                <Skeleton key={i} className="h-14 w-full rounded-lg" />
              ))}
            </div>
          ) : (
            <div className="space-y-2">
              {data?.modes.map((m) => (
                <button
                  key={m.id}
                  onClick={() => setMode(m.id)}
                  className={cn(
                    "flex w-full items-center gap-3 rounded-lg border px-3 py-2.5 text-left transition-colors",
                    mode === m.id ? "border-primary bg-accent/50" : "hover:bg-accent/30",
                  )}
                >
                  <span
                    className={cn(
                      "grid h-4 w-4 shrink-0 place-items-center rounded-full border",
                      mode === m.id && "border-primary bg-primary text-primary-foreground",
                    )}
                  >
                    {mode === m.id && <Check className="h-3 w-3" />}
                  </span>
                  <span className="flex-1 text-sm">{m.label}</span>
                  {!m.implemented && (
                    <span className="rounded-full bg-muted px-2 py-0.5 text-[10px] text-muted-foreground">
                      в разработке
                    </span>
                  )}
                </button>
              ))}
            </div>
          )}

          {selectedMode && !selectedMode.implemented && (
            <p className="rounded-md bg-warning/10 px-3 py-2 text-xs text-warning">
              Этот режим ещё не реализован — выбор сохранится, но пока ИИ продолжит только
              определять темы. Ответы пользователям он не пишет.
            </p>
          )}

          {mode === NEEDS_TOPICS && (
            <div className="space-y-2">
              <p className="text-sm font-medium">Темы, на которые ИИ отвечает сам</p>
              <div className="flex flex-wrap gap-2">
                {data?.topics.map((t) => {
                  const on = topics.includes(t.id);
                  return (
                    <button
                      key={t.id}
                      onClick={() =>
                        setTopics(on ? topics.filter((x) => x !== t.id) : [...topics, t.id])
                      }
                      className={cn(
                        "rounded-full border px-3 py-1 text-xs transition-colors",
                        on ? "border-primary bg-primary/10 text-foreground" : "text-muted-foreground hover:bg-accent",
                      )}
                    >
                      {t.label}
                    </button>
                  );
                })}
              </div>
              <p className="text-xs text-muted-foreground">
                Невыбранные темы всегда уходят менеджеру.
              </p>
              {topics.some((t) => data?.sensitive_topics.includes(t)) && (
                <p className="rounded-md bg-destructive/10 px-3 py-2 text-xs text-destructive">
                  Выбраны темы про деньги или доступ к аккаунту. Ошибка модели здесь стоит
                  реальных денег игрока — обычно это оставляют человеку.
                </p>
              )}
            </div>
          )}

          <div className="flex justify-end">
            <Button onClick={() => save.mutate()} disabled={!dirty || save.isPending}>
              {save.isPending && <Loader2 className="animate-spin" />}
              Сохранить
            </Button>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
