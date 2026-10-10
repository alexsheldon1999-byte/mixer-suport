import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";

import { CountBadge } from "@/components/CountBadge";
import { TicketDialog } from "@/components/TicketDialog";
import { TicketList } from "@/components/TicketList";
import { byTopic, type TopicFilterValue } from "@/components/TopicFilter";
import { TicketToolbar, type SourceFilterValue } from "@/components/TicketToolbar";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { listTickets, type TicketScope } from "@/lib/api";
import { mineUnread, useTicketCounters } from "@/lib/counters";
import { useTournament } from "@/lib/tournament";

const TABS: { value: TicketScope; label: string; empty: string }[] = [
  { value: "unassigned", label: "Пул", empty: "Свободных тикетов нет" },
  { value: "mine", label: "Мои", empty: "У вас нет активных тикетов" },
  { value: "all", label: "Все", empty: "Открытых тикетов нет" },
];

// Вкладка есть только там, где есть регистрация: в Mixer Cup делить обращения
// на «с авторизацией» и «без» не по чему.
const UNAUTHORIZED_TAB = {
  value: "unauthorized" as TicketScope,
  label: "Без авторизации",
  empty: "Таких обращений нет",
};

function TicketsTab({ scope, empty, onOpen }: { scope: TicketScope; empty: string; onOpen: (id: number) => void }) {
  const [topic, setTopic] = useState<TopicFilterValue>("all");
  const [source, setSource] = useState<SourceFilterValue>("all");
  const [query, setQuery] = useState("");
  // Поиск идёт на сервере: он смотрит и в переписку, которой на клиенте нет.
  // Ищем по всем открытым, а не внутри вкладки: человек ищет обращение, а не
  // «обращение в пуле», и пустой результат из-за вкладки только запутывает.
  const { data, isLoading } = useQuery({
    queryKey: ["tickets", query ? "all" : scope, query],
    queryFn: () => listTickets(query ? "all" : scope, query),
  });

  const bySource = data?.tickets.filter((t) => source === "all" || t.platform === source);
  const visible = byTopic(bySource, topic);
  const emptyLabel = query
    ? "Ничего не найдено"
    : topic !== "all"
      ? "Нет тикетов по этой теме"
      : source !== "all"
        ? "Нет тикетов по этому источнику"
        : empty;

  return (
    <div className="space-y-3">
      <TicketToolbar
        topic={topic}
        onTopicChange={setTopic}
        source={source}
        onSourceChange={setSource}
        query={query}
        onQueryChange={setQuery}
      />
      <TicketList tickets={visible} loading={isLoading} onOpen={onOpen} emptyLabel={emptyLabel} />
    </div>
  );
}

export default function Tickets() {
  const [openId, setOpenId] = useState<number | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const { data: counters } = useTicketCounters();
  const [params, setParams] = useSearchParams();

  const open = (id: number) => {
    setOpenId(id);
    setDialogOpen(true);
  };

  // Переход из уведомления: /tickets?ticket=123 сразу открывает обращение.
  // Параметр убираем, иначе он открывал бы диалог при каждом возврате назад.
  const requested = params.get("ticket");
  useEffect(() => {
    if (!requested) return;
    open(Number(requested));
    params.delete("ticket");
    setParams(params, { replace: true });
  }, [requested]);

  // Обращения незарегистрированных есть только там, где есть регистрация.
  const { scope: tournament } = useTournament();
  const tabs = tournament === "super_mixer" ? [...TABS, UNAUTHORIZED_TAB] : TABS;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Тикеты</h1>
        <p className="text-sm text-muted-foreground">Общий пул обращений — берите в работу и отвечайте.</p>
      </div>

      <Tabs defaultValue="unassigned">
        <TabsList>
          {tabs.map((t) => (
            <TabsTrigger key={t.value} value={t.value} className="gap-1.5">
              {t.label}
              {/* Сколько сообщений ждёт ответа во взятых тикетах. */}
              {t.value === "mine" && (
                <CountBadge count={mineUnread(counters, tournament)} label="новых сообщений" />
              )}
            </TabsTrigger>
          ))}
        </TabsList>
        {tabs.map((t) => (
          <TabsContent key={t.value} value={t.value}>
            <TicketsTab scope={t.value} empty={t.empty} onOpen={open} />
          </TabsContent>
        ))}
      </Tabs>

      <TicketDialog ticketId={openId} open={dialogOpen} onOpenChange={setDialogOpen} />
    </div>
  );
}
