import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Loader2, Megaphone, Send, Ticket } from "lucide-react";
import { toast } from "sonner";

import { ShiftDonut } from "@/components/ShiftDonut";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import {
  ApiError, getBroadcast, listBroadcasts, previewBroadcast, sendBroadcast,
  type Broadcast, type BroadcastPreview,
} from "@/lib/api";

// Зелёный — дошло, красный — нет. Других состояний у рассылки не бывает.
const DONUT_COLORS = ["#16a34a", "#dc2626"];

function dateTime(iso: string) {
  return new Date(iso).toLocaleString("ru-RU", {
    day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
  });
}

function StatusBadge({ row }: { row: Broadcast }) {
  if (row.status === "sending") return <Badge variant="warning">идёт</Badge>;
  if (row.failed > 0) return <Badge variant="secondary">с ошибками</Badge>;
  return <Badge variant="success">отправлена</Badge>;
}

/** Разбор одной рассылки: доли на диаграмме и поимённый список неудач. */
function BroadcastCard({ row }: { row: Broadcast }) {
  const [open, setOpen] = useState(false);
  const details = useQuery({
    queryKey: ["broadcast", row.id],
    queryFn: () => getBroadcast(row.id),
    enabled: open,
  });

  return (
    <div className="space-y-3 rounded-lg border px-3 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge row={row} />
        {row.kind === "invite" && <Badge variant="secondary">приглашения</Badge>}
        <span className="text-sm tabular-nums">
          {row.sent} из {row.total}
          {row.failed > 0 && <span className="text-destructive"> · не дошло {row.failed}</span>}
        </span>
        <span className="ml-auto text-xs text-muted-foreground">
          {row.author_name} · {dateTime(row.created_at_utc)}
        </span>
      </div>

      <p className="whitespace-pre-wrap text-sm">{row.text}</p>

      <div className="grid gap-3 sm:grid-cols-2">
        <ShiftDonut
          title="Доставка"
          slices={[
            { key: "sent", label: "дошло", count: row.sent },
            { key: "failed", label: "не дошло", count: row.failed },
          ]}
          colors={(_slice, index) => DONUT_COLORS[index]}
          empty="ещё ничего не отправлено"
        />
        <div className="flex flex-col justify-center gap-1 rounded-lg border p-3 text-sm">
          <span className="text-xs font-medium text-muted-foreground">Итог</span>
          <span>
            получателей <b className="tabular-nums">{row.total}</b>
          </span>
          <span className="text-success">
            дошло <b className="tabular-nums">{row.sent}</b>
            {row.total > 0 && ` · ${Math.round((row.sent / row.total) * 100)}%`}
          </span>
          {row.failed > 0 && (
            <>
              <span className="text-destructive">
                не дошло <b className="tabular-nums">{row.failed}</b>
              </span>
              <Button
                variant="ghost"
                size="sm"
                className="mt-1 self-start px-0"
                onClick={() => setOpen((v) => !v)}
              >
                {open ? "Скрыть" : "Кому не дошло"}
              </Button>
            </>
          )}
        </div>
      </div>

      {open && (
        <div className="space-y-1 border-t pt-2">
          {details.isLoading && <Skeleton className="h-4 w-40" />}
          {details.data?.failures?.map((f) => (
            <div key={f.id} className="flex items-center gap-2 text-xs">
              <span className="truncate">
                {f.external_username ? `@${f.external_username}` : f.display_name || f.external_user_id}
              </span>
              <span className="ml-auto truncate text-muted-foreground">{f.error}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export default function Broadcasts() {
  const [text, setText] = useState("");
  const [usernames, setUsernames] = useState("");
  // Приглашение уходит купоном: у каждого получателя свой одноразовый код.
  const [kind, setKind] = useState<"text" | "invite">("text");
  const [confirm, setConfirm] = useState(false);
  const qc = useQueryClient();

  const history = useQuery({
    queryKey: ["broadcasts"],
    queryFn: listBroadcasts,
    // Пока рассылка идёт, панель должна показывать ход, а не молчать до конца.
    refetchInterval: (query) =>
      query.state.data?.broadcasts.some((b) => b.status === "sending") ? 2000 : 30_000,
  });

  const preview = useMutation<BroadcastPreview, unknown, "text" | "invite">({
    mutationFn: (mode) => previewBroadcast(text, usernames, mode),
    onSuccess: () => setConfirm(true),
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось разобрать список"),
  });

  const send = useMutation({
    mutationFn: () => sendBroadcast(text, usernames, kind),
    onSuccess: (created) => {
      toast.success(`Рассылка пошла: получателей ${created.total}`);
      setText("");
      setUsernames("");
      setConfirm(false);
      qc.invalidateQueries({ queryKey: ["broadcasts"] });
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось отправить"),
  });

  const startPreview = (mode: "text" | "invite") => {
    setKind(mode);
    preview.mutate(mode);
  };

  const rows = history.data?.broadcasts ?? [];
  const ready = text.trim().length > 0 && usernames.trim().length > 0;

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold">Рассылки</h1>
        <p className="text-sm text-muted-foreground">
          Сообщение уходит в сообщения сообщества — туда же, где игрок писал вам.
          Списком ников: по одному в строке или через запятую.
        </p>
      </div>

      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-base">Новая рассылка</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 lg:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="usernames">Кому</Label>
              <Textarea
                id="usernames"
                rows={6}
                value={usernames}
                onChange={(e) => setUsernames(e.target.value)}
                placeholder={"@player_one\n@player_two\n@player_three"}
                className="font-mono text-sm"
              />
              <p className="text-xs text-muted-foreground">
                Собачка не обязательна, регистр не важен, повторы уберутся сами.
              </p>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="broadcast-text">Сообщение</Label>
              <Textarea
                id="broadcast-text"
                rows={6}
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder="Например: в субботу в 19:00 стартует новый сезон."
              />
              <p className="text-xs text-muted-foreground">
                Для приглашения этот текст станет подписью под купоном. Промокод
                подставится в картинку — писать его не нужно.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap gap-2">
            <Button onClick={() => startPreview("text")} disabled={!ready || preview.isPending}>
              {preview.isPending && preview.variables === "text"
                ? <Loader2 className="h-4 w-4 animate-spin" />
                : <Send className="h-4 w-4" />}
              Отправить сообщение
            </Button>
            <Button
              variant="outline"
              onClick={() => startPreview("invite")}
              disabled={!ready || preview.isPending}
            >
              {preview.isPending && preview.variables === "invite"
                ? <Loader2 className="h-4 w-4 animate-spin" />
                : <Ticket className="h-4 w-4" />}
              Отправить приглашение
            </Button>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-base">История</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          {history.isLoading && <Skeleton className="h-16 w-full" />}
          {rows.length === 0 && !history.isLoading && (
            <p className="flex items-center justify-center gap-2 py-6 text-sm text-muted-foreground">
              <Megaphone className="h-4 w-4" />
              Рассылок ещё не было.
            </p>
          )}
          {rows.map((row) => <BroadcastCard key={row.id} row={row} />)}
        </CardContent>
      </Card>

      {/* Подтверждение с разбором списка: отозвать рассылку нельзя. */}
      <Dialog open={confirm} onOpenChange={setConfirm}>
        <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-md">
          <DialogHeader>
            <DialogTitle>
              {kind === "invite" ? "Разослать приглашения?" : "Отправить рассылку?"}
            </DialogTitle>
          </DialogHeader>
          <div className="space-y-3 text-sm">
            <div className="flex items-start gap-2 rounded-md border border-warning/40 bg-warning/10 px-3 py-2">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning-foreground" />
              <span>
                Из <b className="tabular-nums">{preview.data?.total ?? 0}</b> ников написать можно{" "}
                <b className="tabular-nums">{preview.data?.found ?? 0}</b>. Отменить отправку
                после запуска нельзя.
              </span>
            </div>

            {kind === "invite" && (
              <p className="text-xs text-muted-foreground">
                Свободных купонов {preview.data?.free_codes ?? 0}
                {(preview.data?.codes_to_create ?? 0) > 0 && (
                  <>, ещё <b className="tabular-nums">{preview.data?.codes_to_create}</b> будут созданы
                  под эту рассылку</>
                )}.
              </p>
            )}

            {(preview.data?.missing?.length ?? 0) > 0 && (
              <div className="rounded-md border px-3 py-2">
                <p className="text-xs font-medium">
                  Не писали в сообщения сообщества — писать некуда ({preview.data?.missing.length}):
                </p>
                <p className="mt-1 max-h-24 overflow-y-auto break-words font-mono text-xs text-muted-foreground">
                  {preview.data?.missing.map((n) => `@${n}`).join(", ")}
                </p>
              </div>
            )}

            <blockquote className="max-h-32 overflow-y-auto whitespace-pre-wrap rounded-md border-l-2 border-border bg-muted px-3 py-2">
              {text}
            </blockquote>
          </div>
          <DialogFooter className="gap-2 sm:gap-2">
            <Button variant="ghost" onClick={() => setConfirm(false)} disabled={send.isPending}>
              Отмена
            </Button>
            <Button
              onClick={() => send.mutate()}
              disabled={send.isPending || (preview.data?.found ?? 0) === 0}
            >
              {send.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
              Отправить
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
