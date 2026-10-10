import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Clock, Copy, Download, Loader2, Plus, Send, Ticket } from "lucide-react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import {
  ApiError, createInvitesBulk, getInviteSummary, inviteCouponUrl, inviteExportUrl,
  listInviteRegistrations, listInvites, setInviteActive, takeNextInvite,
  type Invite, type InviteStatus,
} from "@/lib/api";
import { cn } from "@/lib/utils";

const STATUS_LABELS: Record<string, string> = {
  pending: "на рассмотрении",
  approved: "одобрен",
  rejected: "отклонён",
};

function date(iso: string) {
  return new Date(iso).toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit", year: "2-digit" });
}

/** Копирование купона картинкой.
 *
 *  Браузер разрешает класть в буфер только PNG и только по действию человека,
 *  поэтому картинку тянем сами и кладём как файл. Где буфер недоступен
 *  (Safari, http без сертификата) — предлагаем скачивание: пустая кнопка хуже
 *  кнопки, которая делает соседнее полезное действие. */
async function copyCoupon(invite: Invite): Promise<"copied" | "downloaded"> {
  const response = await fetch(inviteCouponUrl(invite.id), { credentials: "include" });
  if (!response.ok) throw new Error("не удалось получить купон");
  const blob = await response.blob();

  if (navigator.clipboard && "write" in navigator.clipboard && typeof ClipboardItem !== "undefined") {
    try {
      await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
      return "copied";
    } catch {
      // ниже — скачивание
    }
  }
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `coupon-${invite.code}.png`;
  link.click();
  URL.revokeObjectURL(url);
  return "downloaded";
}

function Tile({ icon: Icon, value, label, hint }: {
  icon: typeof Ticket;
  value: number | string;
  label: string;
  hint?: string;
}) {
  return (
    <Card>
      <CardContent className="flex items-start gap-3 p-4">
        <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-accent text-accent-foreground">
          <Icon className="h-4 w-4" />
        </span>
        <div className="min-w-0">
          <div className="text-xl font-semibold tabular-nums">{value}</div>
          <div className="text-xs text-muted-foreground">{label}</div>
          {hint && <div className="mt-0.5 text-[11px] text-muted-foreground/80">{hint}</div>}
        </div>
      </CardContent>
    </Card>
  );
}

/** Пульт: выдать следующий купон и завести новую пачку кодов. */
function ControlPanel({ free }: { free: number }) {
  const [count, setCount] = useState("10");
  const [note, setNote] = useState("");
  const [taking, setTaking] = useState(false);
  const qc = useQueryClient();

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["invites"] });
    qc.invalidateQueries({ queryKey: ["invite-summary"] });
  };

  const takeAndCopy = async () => {
    setTaking(true);
    try {
      const invite = await takeNextInvite();
      const how = await copyCoupon(invite);
      toast.success(
        how === "copied"
          ? `Купон ${invite.code} скопирован — вставьте в чат`
          : `Купон ${invite.code} скачан`,
      );
      refresh();
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : "Не удалось выдать купон");
    } finally {
      setTaking(false);
    }
  };

  const bulk = useMutation({
    mutationFn: () => createInvitesBulk(Math.max(1, Number(count) || 1), note.trim() || undefined),
    onSuccess: (res) => {
      toast.success(`Создано кодов: ${res.created}`);
      setNote("");
      refresh();
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось создать коды"),
  });

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">Выдать приглашение</CardTitle>
      </CardHeader>
      <CardContent className="space-y-5">
        <div className="flex flex-wrap items-center gap-3">
          <Button size="lg" className="gap-2" onClick={takeAndCopy} disabled={taking || free === 0}>
            {taking ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
            Скопировать купон
          </Button>
          <p className="text-sm text-muted-foreground">
            {free > 0 ? (
              <>
                Возьмёт следующий свободный код и положит билет в буфер обмена.
                Свободных: <b className="text-foreground tabular-nums">{free}</b>
              </>
            ) : (
              "Свободных кодов не осталось — заведите пачку ниже."
            )}
          </p>
        </div>

        <div className="flex flex-wrap items-end gap-3 border-t pt-4">
          <div className="w-28 space-y-1.5">
            <Label htmlFor="bulk-count">Сколько кодов</Label>
            <Input
              id="bulk-count"
              type="number"
              min={1}
              max={200}
              value={count}
              onChange={(e) => setCount(e.target.value)}
            />
          </div>
          <div className="min-w-[14rem] flex-1 space-y-1.5">
            <Label htmlFor="bulk-note">Пометка</Label>
            <Input
              id="bulk-note"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="Где раздаётся: ролик, пост, стрим"
              autoComplete="off"
            />
          </div>
          <Button variant="outline" onClick={() => bulk.mutate()} disabled={bulk.isPending}>
            {bulk.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />}
            Создать пачку
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

function InviteRow({ invite }: { invite: Invite }) {
  const [open, setOpen] = useState(false);
  const [copying, setCopying] = useState(false);
  const qc = useQueryClient();

  const redeemed = !!invite.redeemed_at_utc;
  const handedOut = !!invite.handed_out_at_utc && !redeemed;

  const copy = async () => {
    setCopying(true);
    try {
      const how = await copyCoupon(invite);
      toast.success(how === "copied" ? "Купон скопирован" : "Купон скачан");
    } catch {
      toast.error("Не удалось получить купон");
    } finally {
      setCopying(false);
    }
  };

  const toggle = useMutation({
    mutationFn: () => setInviteActive(invite.id, !invite.is_active),
    onSuccess: () => {
      toast.success(invite.is_active ? "Код выключен" : "Код включён");
      qc.invalidateQueries({ queryKey: ["invites"] });
      qc.invalidateQueries({ queryKey: ["invite-summary"] });
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось изменить"),
  });

  const people = useQuery({
    queryKey: ["invite-registrations", invite.id],
    queryFn: () => listInviteRegistrations(invite.id),
    enabled: open,
  });

  return (
    <div className={cn("rounded-lg border px-3 py-2", (redeemed || !invite.is_active) && "opacity-60")}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-sm font-semibold tracking-wide">{invite.code}</span>
        {redeemed ? (
          <Badge variant="secondary">применён</Badge>
        ) : !invite.is_active ? (
          <Badge variant="secondary">выключен</Badge>
        ) : handedOut ? (
          <Badge variant="warning">выдан</Badge>
        ) : (
          <Badge variant="success">свободен</Badge>
        )}
        {invite.note && <span className="truncate text-xs text-muted-foreground">{invite.note}</span>}

        <span className="ml-auto flex items-center gap-1">
          {redeemed ? (
            <Button variant="ghost" size="sm" onClick={() => setOpen((v) => !v)}>
              {open ? "Скрыть" : "Кто пришёл"}
            </Button>
          ) : (
            <>
              <Button variant="ghost" size="sm" onClick={copy} disabled={copying}>
                {copying ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Copy className="h-3.5 w-3.5" />}
                Купон
              </Button>
              <Button variant="ghost" size="sm" onClick={() => toggle.mutate()} disabled={toggle.isPending}>
                {invite.is_active ? "Выключить" : "Включить"}
              </Button>
            </>
          )}
          <span className="w-16 text-right text-xs text-muted-foreground">
            {date(invite.created_at_utc)}
          </span>
        </span>
      </div>

      {redeemed && invite.guest_name && (
        <p className="mt-1 text-xs text-muted-foreground">
          применил <b className="text-foreground">{invite.guest_name}</b>
          {invite.guest_status && ` · ${STATUS_LABELS[invite.guest_status] || invite.guest_status}`}
        </p>
      )}

      {open && (
        <div className="mt-2 space-y-1 border-t pt-2">
          {people.isLoading && <Skeleton className="h-4 w-40" />}
          {people.data?.registrations.map((r) => (
            <div key={r.id} className="flex items-center gap-2 text-sm">
              <span className="truncate">{r.display_name || r.external_username || "без имени"}</span>
              {r.external_username && (
                <span className="text-xs text-muted-foreground">@{r.external_username}</span>
              )}
              <span className="ml-auto text-xs text-muted-foreground">
                {STATUS_LABELS[r.status] || r.status} · {date(r.registered_at_utc)}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export default function Invites() {
  const summary = useQuery({
    queryKey: ["invite-summary"],
    queryFn: getInviteSummary,
    refetchInterval: 30_000,
  });
  const [status, setStatus] = useState<InviteStatus>("");
  const invites = useQuery({
    queryKey: ["invites", status],
    queryFn: () => listInvites(status),
  });
  const [showAll, setShowAll] = useState(false);

  // Счётчики берём из сводки: она считает по тем же правилам, что и фильтр,
  // поэтому цифра на кнопке всегда сходится с длиной списка.
  const counts: Record<InviteStatus, number | undefined> = {
    "": summary.data?.total,
    free: summary.data?.free,
    handed_out: summary.data?.handed_out,
    redeemed: summary.data?.redeemed,
    disabled: summary.data?.disabled,
  };
  const FILTERS: { key: InviteStatus; label: string }[] = [
    { key: "", label: "Все" },
    { key: "free", label: "Свободные" },
    { key: "handed_out", label: "Выданные" },
    { key: "redeemed", label: "Применённые" },
    { key: "disabled", label: "Выключенные" },
  ];

  const rows = invites.data?.invites ?? [];
  const visible = showAll ? rows : rows.slice(0, 10);

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold">Инвайты</h1>
        <p className="text-sm text-muted-foreground">
          Одноразовые промокоды для регистрации в Winline Super Mixer. Игрок присылает код боту —
          заявка уходит в поддержку, а код гаснет.
        </p>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {summary.isLoading ? (
          Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="h-[74px]" />)
        ) : (
          <>
            <Tile
              icon={Ticket}
              value={summary.data?.free ?? 0}
              label="Свободных кодов"
              hint="ещё никому не отправлены"
            />
            <Tile
              icon={Send}
              value={summary.data?.handed_out ?? 0}
              label="Выдано"
              hint="отправлены, но не применены"
            />
            <Tile
              icon={CheckCircle2}
              value={summary.data?.redeemed ?? 0}
              label="Применено"
              hint="по ним пришли игроки"
            />
            <Tile
              icon={Clock}
              value={summary.data?.pending ?? 0}
              label="Заявок на рассмотрении"
              hint="ждут решения поддержки"
            />
          </>
        )}
      </div>

      <ControlPanel free={summary.data?.free ?? 0} />

      <Card>
        <CardHeader className="gap-3 pb-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <CardTitle className="text-base">Коды</CardTitle>
            {/* Ссылка, а не кнопка с запросом: файл собирает сервер, и браузер
                сам сохранит его под понятным именем. */}
            <a
              href={inviteExportUrl(status)}
              download
              className="inline-flex h-8 items-center gap-1.5 rounded-md border px-3 text-sm transition-colors hover:bg-accent"
            >
              <Download className="h-3.5 w-3.5" />
              Скачать .txt
            </a>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {FILTERS.map((filter) => (
              <button
                key={filter.key}
                type="button"
                onClick={() => { setStatus(filter.key); setShowAll(false); }}
                className={cn(
                  "rounded-md border px-2.5 py-1 text-xs transition-colors",
                  status === filter.key ? "border-primary bg-primary/10" : "hover:bg-accent",
                )}
              >
                {filter.label}
                {counts[filter.key] !== undefined && (
                  <span className="ml-1 tabular-nums text-muted-foreground">
                    {counts[filter.key]}
                  </span>
                )}
              </button>
            ))}
          </div>
        </CardHeader>
        <CardContent className="space-y-2">
          {invites.isLoading && <Skeleton className="h-16 w-full" />}
          {rows.length === 0 && !invites.isLoading && (
            <p className="py-6 text-center text-sm text-muted-foreground">
              {status ? "В этом состоянии кодов нет." : "Кодов пока нет — заведите первую пачку выше."}
            </p>
          )}
          {visible.map((invite) => <InviteRow key={invite.id} invite={invite} />)}
          {rows.length > visible.length && (
            <Button variant="ghost" className="w-full" onClick={() => setShowAll(true)}>
              Показать все ({rows.length})
            </Button>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
