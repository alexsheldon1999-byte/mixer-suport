import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Plus, UserPlus } from "lucide-react";
import { Link } from "react-router-dom";
import { toast } from "sonner";

import { CmSettingsDialog } from "@/components/CmSettingsDialog";
import { CsatSettingsCard, RATING_REFRESH, RatingInline } from "@/components/CsatRating";
import { JudgeSettingsCard } from "@/components/JudgeSettingsCard";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, createCm, getShiftRoster, listCms, setShiftSlots, updateCm } from "@/lib/api";
import { cn } from "@/lib/utils";
import { formatDuration, initials } from "@/lib/format";

const CREATED_LABEL: Record<string, string> = {
  cm: "Менеджер создан",
  manager: "Менеджер инвайтов создан",
  analyst: "Аналитик данных создан",
  judge: "Судья создан",
};

function CreateCmDialog() {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<"cm" | "manager" | "analyst" | "judge">("cm");
  const [error, setError] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: () => createCm(username, password, displayName, role),
    onSuccess: () => {
      toast.success(CREATED_LABEL[role]);
      qc.invalidateQueries({ queryKey: ["cms"] });
      setOpen(false);
      setUsername("");
      setDisplayName("");
      setPassword("");
      setRole("cm");
      setError(null);
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : "Ошибка создания"),
  });

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>
          {/* «Сотрудник», а не «менеджер»: через эту форму заводят три разные
              роли, и две из них к поддержке отношения не имеют. */}
          <Plus /> Новый сотрудник
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Новый сотрудник</DialogTitle>
        </DialogHeader>
        <div className="flex flex-col gap-4">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="dn">Имя</Label>
            <Input id="dn" value={displayName} onChange={(e) => setDisplayName(e.target.value)} />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="un">Логин</Label>
            <Input id="un" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="off" />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label>Роль</Label>
            {/* Роли в ряд на телефоне не помещаются — там колонкой. По двое в
                ряд с планшета: вчетвером они не читаются даже на ноутбуке. */}
            <div className="grid gap-2 sm:grid-cols-2">
              {([
                ["cm", "Поддержка", "обращения и смены"],
                ["manager", "Менеджер инвайтов", "промокоды"],
                ["analyst", "Аналитик данных", "сверка верификации"],
                ["judge", "Судья", "проверка игроков и вопросы КМ"],
              ] as const).map(([value, label, hint]) => (
                <button
                  key={value}
                  type="button"
                  onClick={() => setRole(value)}
                  className={cn(
                    "flex-1 rounded-md border px-3 py-2 text-left text-sm transition-colors",
                    role === value ? "border-primary bg-primary/10" : "hover:bg-accent",
                  )}
                >
                  <span className="block font-medium">{label}</span>
                  <span className="block text-xs text-muted-foreground">{hint}</span>
                </button>
              ))}
            </div>
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="pw">Пароль</Label>
            <Input id="pw" type="text" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="off" />
          </div>
          {error && <p className="rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}
          <Button
            onClick={() => mutation.mutate()}
            disabled={mutation.isPending || username.length < 3 || password.length < 8 || !displayName}
          >
            {mutation.isPending ? <Loader2 className="animate-spin" /> : <UserPlus />}
            Создать
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}


/** Сколько менеджеров работает в одну смену.
 *
 *  Уменьшение лимита никого не снимает со смены: выкинуть человека из
 *  разговора с игроком настройкой — худшее, что она могла бы сделать. Новое
 *  число начинает действовать со следующего входа. */
function ShiftSlotsCard() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["shift-roster"], queryFn: getShiftRoster, refetchInterval: 30_000 });
  const [draft, setDraft] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: (total: number) => setShiftSlots(total),
    onSuccess: () => {
      toast.success("Слоты смены обновлены");
      qc.invalidateQueries({ queryKey: ["shift-roster"] });
      setDraft(null);
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось сохранить"),
  });

  const total = data?.slots.total ?? 0;
  const value = draft ?? String(total);
  const parsed = Number(value);
  const valid = Number.isInteger(parsed) && parsed >= 0 && parsed <= 50;

  return (
    <Card>
      <CardContent className="flex flex-col gap-4 p-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0">
          <p className="font-medium">Слоты на смену</p>
          <p className="text-sm text-muted-foreground">
            Сколько смен может быть открыто одновременно. Когда мест нет, менеджер входит в
            панель, но открыть смену не может — только просмотр. 0 — без ограничения;
            супервайзер смену не открывает.
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {data && (
            <span className="text-sm tabular-nums text-muted-foreground">
              открыто смен: {data.slots.taken}
            </span>
          )}
          <Input
            type="number"
            min={0}
            max={50}
            inputMode="numeric"
            value={value}
            onChange={(e) => setDraft(e.target.value)}
            className="w-20"
            aria-label="Слотов на смену"
          />
          <Button
            onClick={() => mutation.mutate(parsed)}
            disabled={!valid || mutation.isPending || parsed === total}
          >
            {mutation.isPending ? <Loader2 className="animate-spin" /> : null}
            Сохранить
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

export default function Cms() {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({ queryKey: ["cms"], queryFn: listCms, ...RATING_REFRESH });

  const toggle = useMutation({
    mutationFn: ({ id, is_active }: { id: number; is_active: boolean }) => updateCm(id, { is_active }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["cms"] }),
  });

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Менеджеры</h1>
          <p className="text-sm text-muted-foreground">Аккаунты команды поддержки.</p>
        </div>
        <CreateCmDialog />
      </div>

      <ShiftSlotsCard />

      <CsatSettingsCard />

      <JudgeSettingsCard />

      {isLoading ? (
        <div className="space-y-2">
          {Array.from({ length: 3 }).map((_, i) => (
            <Skeleton key={i} className="h-[76px] w-full rounded-xl" />
          ))}
        </div>
      ) : (
        <div className="space-y-2">
          {data?.cms.map((cm) => (
            <Card key={cm.id} className="transition-colors hover:border-primary/40">
              <CardContent className="flex items-center gap-3 p-4">
                <Link to={`/cms/${cm.id}`} className="flex min-w-0 flex-1 items-center gap-3">
                  <Avatar>
                    <AvatarFallback>{initials(cm.display_name)}</AvatarFallback>
                  </Avatar>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="truncate font-medium">{cm.display_name}</span>
                      {cm.is_active ? (
                        <Badge variant="success">Активен</Badge>
                      ) : (
                        <Badge variant="secondary">Отключён</Badge>
                      )}
                      {cm.role === "manager" && <Badge variant="secondary">Инвайты</Badge>}
                      {cm.role === "analyst" && <Badge variant="secondary">Аналитик</Badge>}
                      {cm.role === "judge" && <Badge variant="secondary">Судья</Badge>}
                    </div>
                    <p className="text-sm text-muted-foreground">@{cm.username}</p>
                    {/* Рейтинг под логином, а не в колонке метрик: колонки на
                        телефоне скрыты, а оценку видно должно быть везде. */}
                    {cm.role === "cm" && <RatingInline rating={cm.rating} />}
                  </div>
                </Link>

                {/* Ни у менеджера инвайтов, ни у аналитика нет ни обращений,
                    ни смен — показывать им три нуля значит врать, что они
                    ничего не делают. Метрики только у поддержки. */}
                {cm.role === "cm" && (
                  <div className="hidden gap-6 sm:flex">
                    <Metric label="В работе" value={cm.open_count} />
                    <Metric label="Закрыто сегодня" value={cm.closed_today} />
                    <Metric label="Реакция" value={formatDuration(cm.avg_reaction_today_seconds)} />
                  </div>
                )}

                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => toggle.mutate({ id: cm.id, is_active: !cm.is_active })}
                  disabled={toggle.isPending}
                >
                  {cm.is_active ? "Отключить" : "Включить"}
                </Button>
                <CmSettingsDialog cm={cm} />
              </CardContent>
            </Card>
          ))}
          {!data?.cms.length && (
            <div className="rounded-xl border border-dashed py-16 text-center text-sm text-muted-foreground">
              Менеджеров пока нет — создайте первого.
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function Metric({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="text-right">
      <div className="text-sm font-semibold tabular-nums">{value}</div>
      <div className="text-[11px] text-muted-foreground">{label}</div>
    </div>
  );
}
