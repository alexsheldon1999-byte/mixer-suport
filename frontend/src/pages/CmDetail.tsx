import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, CheckCircle2, Clock, MessageSquareReply } from "lucide-react";
import { Link, useParams } from "react-router-dom";

import { CmRatingSection } from "@/components/CsatRating";
import { ReactionChart } from "@/components/ReactionChart";
import { ShiftHistory } from "@/components/ShiftHistory";
import { TicketDialog } from "@/components/TicketDialog";
import { TicketList } from "@/components/TicketList";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { getCmClosedTickets, getCmStats, type StatsRange } from "@/lib/api";
import { formatDuration, initials } from "@/lib/format";
import { slaColor, ticketReactionSeconds } from "@/lib/sla";

const RANGES: { value: StatsRange; label: string }[] = [
  { value: "day", label: "День" },
  { value: "week", label: "Неделя" },
  { value: "month", label: "Месяц" },
];

const CLOSED_RANGES: { value: "day" | "week"; label: string }[] = [
  { value: "day", label: "Сегодня" },
  { value: "week", label: "Последняя неделя" },
];

function Metric({ icon: Icon, label, value }: { icon: typeof Clock; label: string; value: string | number }) {
  return (
    <Card>
      <CardContent className="flex items-center gap-3 p-4">
        <span className="grid h-10 w-10 place-items-center rounded-lg bg-accent text-accent-foreground">
          <Icon className="h-5 w-5" />
        </span>
        <div>
          <div className="text-xl font-semibold tabular-nums">{value}</div>
          <div className="text-xs text-muted-foreground">{label}</div>
        </div>
      </CardContent>
    </Card>
  );
}

export default function CmDetail() {
  const { id } = useParams();
  const cmId = Number(id);
  const [range, setRange] = useState<StatsRange>("day");
  const [closedRange, setClosedRange] = useState<"day" | "week">("day");
  const [openId, setOpenId] = useState<number | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);

  const stats = useQuery({ queryKey: ["cm-stats", cmId, range], queryFn: () => getCmStats(cmId, range) });
  const closed = useQuery({
    queryKey: ["cm-closed", cmId, closedRange],
    queryFn: () => getCmClosedTickets(cmId, closedRange),
  });

  const cm = stats.data?.cm;

  return (
    <div className="space-y-6">
      <Button asChild variant="ghost" size="sm" className="-ml-2 w-fit text-muted-foreground">
        <Link to="/cms">
          <ArrowLeft /> К менеджерам
        </Link>
      </Button>

      <div className="flex items-center gap-3">
        <Avatar className="h-12 w-12">
          <AvatarFallback className="text-sm">{initials(cm?.display_name)}</AvatarFallback>
        </Avatar>
        <div>
          {cm ? (
            <>
              <h1 className="text-xl font-semibold tracking-tight">{cm.display_name}</h1>
              <p className="text-sm text-muted-foreground">@{cm.username}</p>
            </>
          ) : (
            <Skeleton className="h-10 w-40" />
          )}
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-3">
        <Metric icon={CheckCircle2} label="Закрыто сегодня" value={stats.data?.closed_today ?? "—"} />
        <Metric
          icon={Clock}
          label={`Среднее время реакции · ${RANGES.find((r) => r.value === range)!.label.toLowerCase()}`}
          value={formatDuration(stats.data?.avg_reaction_seconds ?? null)}
        />
        <Metric icon={MessageSquareReply} label="Первых ответов" value={stats.data?.count ?? "—"} />
      </div>

      <CmRatingSection cmId={cmId} />

      <ShiftHistory cmId={Number(id)} />

      <Card>
        <CardHeader className="flex-row items-center justify-between space-y-0">
          <CardTitle className="text-base">Время реакции</CardTitle>
          <Tabs value={range} onValueChange={(v) => setRange(v as StatsRange)}>
            <TabsList className="h-8">
              {RANGES.map((r) => (
                <TabsTrigger key={r.value} value={r.value} className="h-6 px-2.5 text-xs">
                  {r.label}
                </TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
        </CardHeader>
        <CardContent>
          {stats.isLoading ? (
            <Skeleton className="h-64 w-full" />
          ) : (
            <ReactionChart series={stats.data?.series ?? []} />
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex-row items-center justify-between space-y-0">
          <CardTitle className="text-base">Закрытые тикеты</CardTitle>
          <Tabs value={closedRange} onValueChange={(v) => setClosedRange(v as "day" | "week")}>
            <TabsList className="h-8">
              {CLOSED_RANGES.map((r) => (
                <TabsTrigger key={r.value} value={r.value} className="h-6 px-2.5 text-xs">
                  {r.label}
                </TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
        </CardHeader>
        <CardContent>
          <TicketList
            tickets={closed.data?.tickets}
            loading={closed.isLoading}
            onOpen={(tid) => {
              setOpenId(tid);
              setDialogOpen(true);
            }}
            borderColor={(t) => slaColor(ticketReactionSeconds(t))}
            emptyLabel={closedRange === "day" ? "Сегодня закрытых тикетов нет" : "За неделю закрытых тикетов нет"}
          />
        </CardContent>
      </Card>

      <TicketDialog ticketId={openId} open={dialogOpen} onOpenChange={setDialogOpen} readOnly />
    </div>
  );
}
