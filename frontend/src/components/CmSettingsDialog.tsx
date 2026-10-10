import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Eye, KeyRound, Loader2, LogOut, Settings2, ShieldOff } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  ApiError, resetCmPassword, resetCmSessions, resetTotp, updateCm, type CmRosterRow,
} from "@/lib/api";
import { timeAgo } from "@/lib/format";

const MASK = "•••••••••••";

function CopyButton({ value, label }: { value: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      aria-label={`Скопировать ${label}`}
      title={`Скопировать ${label}`}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(value);
          setCopied(true);
          setTimeout(() => setCopied(false), 1500);
        } catch {
          toast.error("Буфер обмена недоступен — скопируйте вручную");
        }
      }}
    >
      {copied ? <Check className="text-success" /> : <Copy />}
    </Button>
  );
}

/** Credentials + device-slot settings for one CM. The password is stored as a
 *  hash, so it can only be shown right after it is generated — never read back. */
export function CmSettingsDialog({ cm }: { cm: CmRosterRow }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [slots, setSlots] = useState(String(cm.max_sessions));
  const [freshPassword, setFreshPassword] = useState<string | null>(null);

  // Reopening shows the stored state again, never a stale one-time password.
  useEffect(() => {
    if (open) {
      setSlots(String(cm.max_sessions));
      setFreshPassword(null);
    }
  }, [open, cm.max_sessions]);

  const refresh = () => qc.invalidateQueries({ queryKey: ["cms"] });
  const onError = (e: unknown) => toast.error(e instanceof ApiError ? e.message : "Не удалось сохранить");

  const saveSlots = useMutation({
    mutationFn: (value: number) => updateCm(cm.id, { max_sessions: value }),
    onSuccess: (updated) => {
      toast.success(
        updated.max_sessions === 0
          ? "Ограничение на устройства снято"
          : `Доступно устройств: ${updated.max_sessions}`,
      );
      refresh();
    },
    onError,
  });

  const newPassword = useMutation({
    mutationFn: () => resetCmPassword(cm.id),
    onSuccess: ({ password }) => {
      setFreshPassword(password);
      refresh();
    },
    onError,
  });

  const dropSessions = useMutation({
    mutationFn: () => resetCmSessions(cm.id),
    onSuccess: ({ dropped }) => {
      toast.success(dropped ? `Сеансов сброшено: ${dropped}` : "Активных сеансов не было");
      refresh();
    },
    onError,
  });

  const dropTotp = useMutation({
    mutationFn: () => resetTotp(cm.id),
    onSuccess: () => {
      toast.success("Привязка сброшена — при следующем входе аутентификатор привязывается заново");
      refresh();
    },
    onError,
  });

  const parsedSlots = Number.parseInt(slots, 10);
  const slotsValid = Number.isInteger(parsedSlots) && parsedSlots >= 0 && parsedSlots <= 20;
  const slotsChanged = slotsValid && parsedSlots !== cm.max_sessions;
  const limitLabel = cm.max_sessions === 0 ? "без ограничения" : cm.max_sessions;

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="ghost" size="icon" aria-label={`Настройки ${cm.display_name ?? cm.username}`}>
          <Settings2 />
        </Button>
      </DialogTrigger>

      <DialogContent>
        <DialogHeader>
          <DialogTitle>Настройки · {cm.display_name ?? cm.username}</DialogTitle>
          <DialogDescription>Доступы для входа и лимит устройств.</DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-6">
          {/* Credentials */}
          <section className="space-y-3">
            <div className="space-y-1.5">
              <Label>Логин</Label>
              <div className="flex items-center gap-1">
                <Input readOnly value={cm.username} className="font-mono" />
                <CopyButton value={cm.username} label="логин" />
              </div>
            </div>

            <div className="space-y-1.5">
              <Label>Пароль</Label>
              {freshPassword ? (
                <>
                  <div className="flex items-center gap-1">
                    <Input readOnly value={freshPassword} className="font-mono" autoFocus />
                    <CopyButton value={freshPassword} label="пароль" />
                  </div>
                  <p className="rounded-md bg-warning/15 px-3 py-2 text-xs text-warning">
                    Показывается один раз — скопируйте и передайте менеджеру. После закрытия окна
                    пароль будет не восстановить, только сгенерировать новый.
                  </p>
                </>
              ) : (
                <>
                  <div className="flex items-center gap-1">
                    <Input readOnly value={MASK} className="font-mono tracking-widest" />
                    <Button variant="ghost" size="icon" disabled aria-label="Пароль скрыт" title="Пароль хранится хэшем и не может быть показан">
                      <Eye className="opacity-40" />
                    </Button>
                  </div>
                  <p className="text-xs text-muted-foreground">
                    Пароль хранится в зашифрованном виде и не может быть показан.
                    {cm.password_set_at_utc && ` Задан ${timeAgo(cm.password_set_at_utc)}.`}
                  </p>
                </>
              )}
              <Button
                variant="outline"
                className="w-full"
                onClick={() => newPassword.mutate()}
                disabled={newPassword.isPending}
              >
                {newPassword.isPending ? <Loader2 className="animate-spin" /> : <KeyRound />}
                Сгенерировать новый пароль
              </Button>
              <p className="text-xs text-muted-foreground">
                Новый пароль завершает все активные сеансы менеджера.
              </p>
            </div>
          </section>

          {/* Device slots */}
          <section className="space-y-3 border-t pt-5">
            <div className="space-y-1.5">
              <Label htmlFor={`slots-${cm.id}`}>Доступно устройств</Label>
              <div className="flex items-center gap-2">
                <Input
                  id={`slots-${cm.id}`}
                  type="number"
                  min={0}
                  max={20}
                  value={slots}
                  onChange={(e) => setSlots(e.target.value)}
                  className="w-24"
                />
                <Button
                  variant="outline"
                  onClick={() => saveSlots.mutate(parsedSlots)}
                  disabled={!slotsChanged || saveSlots.isPending}
                >
                  {saveSlots.isPending && <Loader2 className="animate-spin" />}
                  Сохранить
                </Button>
              </div>
              <p className="text-xs text-muted-foreground">
                Сколько одновременных входов разрешено. Попытка войти сверх лимита получает отказ
                «Доступный пул устройств исчерпан». 0 — без ограничения.
              </p>
            </div>

            <div className="flex items-center justify-between rounded-lg border px-3 py-2">
              <div className="text-sm">
                <div className="font-medium tabular-nums">
                  Активных сеансов: {cm.active_sessions} из {limitLabel}
                </div>
                <p className="text-xs text-muted-foreground">
                  Сбросьте, если менеджер потерял доступ к устройству.
                </p>
              </div>
              <Button
                variant="outline"
                size="sm"
                onClick={() => dropSessions.mutate()}
                disabled={dropSessions.isPending || cm.active_sessions === 0}
              >
                {dropSessions.isPending ? <Loader2 className="animate-spin" /> : <LogOut />}
                Сбросить
              </Button>
            </div>

            {/* Второй фактор обязателен только аналитику — остальным ролям
                кнопка не нужна и только путала бы. */}
            {cm.role === "analyst" && (
              <div className="flex items-center justify-between rounded-lg border px-3 py-2">
                <div className="text-sm">
                  <div className="font-medium">Аутентификатор</div>
                  <p className="text-xs text-muted-foreground">
                    Сброс при утере телефона. Сеансы завершатся, привязка
                    начнётся заново при следующем входе.
                  </p>
                </div>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => dropTotp.mutate()}
                  disabled={dropTotp.isPending}
                >
                  {dropTotp.isPending ? <Loader2 className="animate-spin" /> : <ShieldOff />}
                  Сбросить
                </Button>
              </div>
            )}
          </section>
        </div>
      </DialogContent>
    </Dialog>
  );
}
