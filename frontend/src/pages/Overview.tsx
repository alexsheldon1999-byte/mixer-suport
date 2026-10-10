import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, Clock, Inbox, Layers } from "lucide-react";

import { StatCard } from "@/components/StatCard";
import { TicketDialog } from "@/components/TicketDialog";
import { TicketList } from "@/components/TicketList";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { getOverviewStats, listTickets } from "@/lib/api";
import { formatDuration } from "@/lib/format";

export default function Overview() {
  const [openId, setOpenId] = useState<number | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);

  const stats = useQuery({ queryKey: ["overview-stats"], queryFn: getOverviewStats });
  const tickets = useQuery({ queryKey: ["tickets", "all"], queryFn: () => listTickets("all") });

  const open = (id: number) => {
    setOpenId(id);
    setDialogOpen(true);
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Обзор</h1>
        <p className="text-sm text-muted-foreground">Состояние поддержки в реальном времени.</p>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard icon={Inbox} label="Открытых тикетов" value={stats.data?.open} loading={stats.isLoading} accent />
        <StatCard icon={Layers} label="Свободных в пуле" value={stats.data?.unassigned} loading={stats.isLoading} />
        <StatCard icon={CheckCircle2} label="Закрыто за смену" value={stats.data?.closed_today} loading={stats.isLoading} />
        <StatCard
          icon={Clock}
          label="Реакция за смену"
          value={stats.data ? formatDuration(stats.data.avg_reaction_today_seconds) : undefined}
          loading={stats.isLoading}
        />
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Все открытые тикеты</CardTitle>
        </CardHeader>
        <CardContent>
          <TicketList
            tickets={tickets.data?.tickets}
            loading={tickets.isLoading}
            onOpen={open}
            emptyLabel="Открытых тикетов нет"
          />
        </CardContent>
      </Card>

      <TicketDialog ticketId={openId} open={dialogOpen} onOpenChange={setDialogOpen} readOnly />
    </div>
  );
}
