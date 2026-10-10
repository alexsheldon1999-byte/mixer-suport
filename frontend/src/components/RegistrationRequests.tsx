import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import { Check, List, UserPlus, X } from "lucide-react";
import { toast } from "sonner";

import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  approveRegistration,
  listRegistrations,
  rejectRegistration,
  type RegistrationDecision,
  type RegistrationRequest,
  type RegistrationStatus,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { initials, timeAgo } from "@/lib/format";

function RequestRow({ req }: { req: RegistrationRequest }) {
  const qc = useQueryClient();
  const { user } = useAuth();
  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["registrations"] });
    qc.invalidateQueries({ queryKey: ["tickets"] });
  };
  // If another CM reacted first, the backend keeps their decision and tells us so.
  const collided = (d: RegistrationDecision) => d.already_decided && d.decided_by_cm_id !== user?.user_id;

  const approve = useMutation({
    mutationFn: () => approveRegistration(req.id),
    onSuccess: (d) => {
      if (collided(d)) toast("Заявку уже обработал другой менеджер");
      else toast.success(`${req.display_name || "Пользователь"} добавлен`);
      invalidate();
    },
  });
  const reject = useMutation({
    mutationFn: () => rejectRegistration(req.id),
    onSuccess: (d) => {
      if (collided(d)) toast("Заявку уже обработал другой менеджер");
      invalidate();
    },
  });
  const busy = approve.isPending || reject.isPending;
  // Решение уже принято — строка из журнала: показываем итог, а не кнопки.
  const decided = req.status !== "pending";

  return (
    <motion.div
      layout
      initial={{ opacity: 0, y: -8, scale: 0.98 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      exit={{ opacity: 0, x: 24, transition: { duration: 0.18 } }}
      transition={{ duration: 0.25, ease: [0.2, 0.6, 0.2, 1] }}
      className="flex flex-wrap items-center gap-3 rounded-lg border bg-background/40 p-3"
    >
      <Avatar>
        <AvatarFallback>{initials(req.display_name)}</AvatarFallback>
      </Avatar>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <span className="truncate font-medium">{req.display_name || "Без имени"}</span>
          <Badge variant="secondary" className="shrink-0 capitalize">
            {req.platform}
          </Badge>
        </div>
        <p className="truncate text-sm text-muted-foreground">
          {req.external_username ? `@${req.external_username}` : `id ${req.external_user_id}`}
          {" · "}
          {timeAgo(req.created_at_utc)}
        </p>
      </div>
      {decided ? (
        <div className="shrink-0 text-right">
          <Badge variant={req.status === "approved" ? "default" : "secondary"}>
            {req.status === "approved" ? "Добавлен" : "Отказано"}
          </Badge>
          <p className="mt-1 text-xs text-muted-foreground">
            {req.decided_by || "—"}
            {req.decided_at_utc ? ` · ${timeAgo(req.decided_at_utc)}` : ""}
          </p>
        </div>
      ) : (
        <div className="flex w-full shrink-0 gap-2 sm:w-auto">
          <Button size="sm" className="flex-1 sm:flex-none" onClick={() => approve.mutate()} disabled={busy}>
            <Check /> Добавить
          </Button>
          <Button size="sm" variant="outline" className="flex-1 sm:flex-none" onClick={() => reject.mutate()} disabled={busy}>
            <X /> Отказать
          </Button>
        </div>
      )}
    </motion.div>
  );
}

const TABS: { value: RegistrationStatus; label: string }[] = [
  { value: "pending", label: "Ожидают" },
  { value: "approved", label: "Одобрены" },
  { value: "rejected", label: "Отклонены" },
];

function AllRequestsDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (v: boolean) => void }) {
  const [tab, setTab] = useState<RegistrationStatus>("pending");
  // Ключ совпадает с ключом карточки, поэтому вкладка «Ожидают» и очередь на
  // дашборде — это один и тот же кэш: решение в диалоге сразу видно в карточке.
  const { data, isLoading } = useQuery({
    queryKey: ["registrations", tab],
    queryFn: () => listRegistrations(tab),
    enabled: open,
  });
  const requests = data?.requests ?? [];

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Все заявки на регистрацию</DialogTitle>
        </DialogHeader>
        <Tabs value={tab} onValueChange={(v) => setTab(v as RegistrationStatus)}>
          <TabsList className="w-full">
            {TABS.map((t) => (
              <TabsTrigger key={t.value} value={t.value} className="flex-1">
                {t.label}
              </TabsTrigger>
            ))}
          </TabsList>
          {/* Список один: рисуем только активную вкладку, лишних запросов нет. */}
          <TabsContent value={tab} className="max-h-[60vh] space-y-2 overflow-y-auto">
            {isLoading ? (
              <Skeleton className="h-[68px] w-full rounded-lg" />
            ) : requests.length ? (
              <AnimatePresence initial={false} mode="popLayout">
                {requests.map((req) => (
                  <RequestRow key={req.id} req={req} />
                ))}
              </AnimatePresence>
            ) : (
              <div className="flex min-h-[120px] items-center justify-center rounded-lg border border-dashed text-sm text-muted-foreground">
                Пусто
              </div>
            )}
          </TabsContent>
        </Tabs>
      </DialogContent>
    </Dialog>
  );
}

export function RegistrationRequests() {
  const [showAll, setShowAll] = useState(false);
  const { data, isLoading } = useQuery({
    queryKey: ["registrations", "pending"],
    queryFn: () => listRegistrations("pending"),
  });
  const requests = data?.requests ?? [];
  const current = requests[0]; // one at a time — the next appears after a decision
  const queued = requests.length - 1;

  return (
    <Card className="flex h-full flex-col">
      <CardHeader className="flex-row items-center justify-between space-y-0">
        <CardTitle className="flex items-center gap-2 text-base">
          <UserPlus className="h-4 w-4" /> Заявки на регистрацию
        </CardTitle>
        <div className="flex items-center gap-2">
          {requests.length > 0 && <Badge>{requests.length}</Badge>}
          <Button size="sm" variant="ghost" onClick={() => setShowAll(true)}>
            <List /> Все заявки
          </Button>
        </div>
      </CardHeader>
      <AllRequestsDialog open={showAll} onOpenChange={setShowAll} />
      <CardContent className="flex-1 space-y-2 overflow-y-auto">
        {isLoading ? (
          <Skeleton className="h-[68px] w-full rounded-lg" />
        ) : current ? (
          <>
            <AnimatePresence initial={false} mode="popLayout">
              <RequestRow key={current.id} req={current} />
            </AnimatePresence>
            {queued > 0 && (
              <p className="pt-1 text-center text-xs text-muted-foreground">
                Ещё {queued} в очереди
              </p>
            )}
          </>
        ) : (
          <div className="flex h-full min-h-[120px] items-center justify-center rounded-lg border border-dashed text-sm text-muted-foreground">
            Новых заявок нет
          </div>
        )}
      </CardContent>
    </Card>
  );
}
