import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, Clock, Inbox, UserCheck } from "lucide-react";

import { CountBadge } from "@/components/CountBadge";
import { MyRatingCard } from "@/components/CsatRating";
import { RegistrationRequests } from "@/components/RegistrationRequests";
import { StatCard } from "@/components/StatCard";
import { TicketDialog } from "@/components/TicketDialog";
import { TicketList } from "@/components/TicketList";
import { byTopic, type TopicFilterValue } from "@/components/TopicFilter";
import { TicketToolbar, type SourceFilterValue } from "@/components/TicketToolbar";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { getMyStats, listTickets, type TicketScope } from "@/lib/api";
import { mineUnread, useTicketCounters } from "@/lib/counters";
import { formatDuration } from "@/lib/format";
import { useTournament } from "@/lib/tournament";
import { hasRegistration } from "@/lib/tournaments";
import { cn } from "@/lib/utils";

type Scope = Extract<TicketScope, "unassigned" | "mine">;

export default function Dashboard() {
  const { scope: tournament } = useTournament();
  const showRegistrations = hasRegistration(tournament);
  const [scope, setScope] = useState<Scope>("unassigned");
  const [source, setSource] = useState<SourceFilterValue>("all");
  const [query, setQuery] = useState("");
  const [topic, setTopic] = useState<TopicFilterValue>("all");
  const { data: counters } = useTicketCounters();
  const [openId, setOpenId] = useState<number | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);

  const pool = useQuery({ queryKey: ["tickets", "unassigned"], queryFn: () => listTickets("unassigned") });
  const stats = useQuery({ queryKey: ["my-stats"], queryFn: getMyStats });
  // Поиск идёт на сервере: он смотрит и в переписку, которой на клиенте нет.
  // По всем открытым, а не внутри вкладки: иначе тикет «пропадает» только
  // потому, что он в другом списке.
  const list = useQuery({
    queryKey: ["tickets", query ? "all" : scope, query],
    queryFn: () => listTickets(query ? "all" : scope, query),
  });

  const bySource = list.data?.tickets.filter((t) => source === "all" || t.platform === source);
  const filtered = byTopic(bySource, topic);

  const open = (id: number) => {
    setOpenId(id);
    setDialogOpen(true);
  };

  const emptyLabel = query
    ? "Ничего не найдено"
    : topic !== "all"
      ? "Нет тикетов по этой теме"
      : source !== "all"
        ? "Нет тикетов по этому источнику"
        : scope === "unassigned"
          ? "Свободных тикетов нет"
          : "У вас нет тикетов в работе";

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Дашборд</h1>
        <p className="text-sm text-muted-foreground">
          {stats.data && !stats.data.shift_open
            ? "Смена не открыта — обращения доступны только для просмотра."
            : "Ваша нагрузка за смену и заявки на регистрацию."}
        </p>
      </div>

      <div className={cn("grid min-w-0 gap-4", showRegistrations && "lg:grid-cols-5")}>
        <div
          className={cn(
            "grid min-w-0 grid-cols-2 gap-3 sm:gap-4 lg:content-start",
            showRegistrations ? "lg:col-span-2" : "lg:grid-cols-4",
          )}
        >
          <StatCard icon={Inbox} label="В общем пуле" value={pool.data?.tickets.length} loading={pool.isLoading} accent />
          <StatCard icon={UserCheck} label="Мои в работе" value={stats.data?.open_count} loading={stats.isLoading} />
          {/* Счётчики идут от момента открытия смены: пока она не открыта,
              считать нечего, и показывать чужие цифры было бы враньём. */}
          <StatCard
            icon={CheckCircle2}
            label="Закрыто за смену"
            value={stats.data?.shift_open ? stats.data.closed_shift : "—"}
            loading={stats.isLoading}
          />
          <StatCard
            icon={Clock}
            label="Реакция за смену"
            value={stats.data?.shift_open ? formatDuration(stats.data.avg_reaction_shift_seconds) : "—"}
            loading={stats.isLoading}
          />
          {/* Рейтинг — за всю историю, а не за смену: виден и при закрытой. */}
          <MyRatingCard className="col-span-2" />
        </div>

        {showRegistrations && (
          <div className="min-w-0 lg:col-span-3">
            <RegistrationRequests />
          </div>
        )}
      </div>

      <Card>
        <CardHeader className="flex-col items-stretch gap-3 sm:flex-row sm:items-center sm:justify-between sm:space-y-0">
          <Tabs value={scope} onValueChange={(v) => setScope(v as Scope)}>
            <TabsList>
              <TabsTrigger value="unassigned">
                Свободные
                {pool.data && <span className="ml-1.5 tabular-nums opacity-70">{pool.data.tickets.length}</span>}
              </TabsTrigger>
              <TabsTrigger value="mine" className="gap-1.5">
                Мои
                {/* Сколько сообщений ждёт ответа во взятых тикетах. */}
                <CountBadge count={mineUnread(counters, tournament)} label="новых сообщений" />
              </TabsTrigger>
            </TabsList>
          </Tabs>

          <TicketToolbar
            topic={topic}
            onTopicChange={setTopic}
            source={source}
            onSourceChange={setSource}
            query={query}
            onQueryChange={setQuery}
          />
        </CardHeader>
        <CardContent>
          <TicketList tickets={filtered} loading={list.isLoading} onOpen={open} emptyLabel={emptyLabel} />
        </CardContent>
      </Card>

      <TicketDialog ticketId={openId} open={dialogOpen} onOpenChange={setDialogOpen} />
    </div>
  );
}
