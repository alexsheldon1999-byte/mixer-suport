import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Check, Copy, Loader2, ShieldCheck, TriangleAlert } from "lucide-react";
import { toast } from "sonner";

import { BrandMark } from "@/components/BrandMark";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError, confirmTotp, setupTotp } from "@/lib/api";
import { useAuth } from "@/lib/auth";

function Step({ n, title, children }: { n: number; title: string; children?: React.ReactNode }) {
  return (
    <li className="flex gap-3">
      <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-primary/15 text-xs font-semibold text-primary">
        {n}
      </span>
      <div className="min-w-0 flex-1 space-y-2 pt-0.5">
        <p className="text-sm font-medium leading-snug">{title}</p>
        {children}
      </div>
    </li>
  );
}

/** Ключ привязки с кнопкой копирования.
 *
 *  Копирование нужно не для красоты: ключ длинный, вводится на телефоне руками,
 *  и опечатка в нём выглядит как «приложение выдаёт неверные коды». */
function SecretKey({ secret }: { secret: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex items-center gap-2">
      <code className="min-w-0 flex-1 break-all rounded bg-muted px-2 py-1.5 font-mono text-xs tracking-wider">
        {secret}
      </code>
      <Button
        type="button"
        variant="outline"
        size="icon"
        aria-label="Скопировать ключ"
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(secret);
            setCopied(true);
            setTimeout(() => setCopied(false), 2000);
          } catch {
            toast.error("Буфер обмена недоступен — введите ключ вручную");
          }
        }}
      >
        {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
      </Button>
    </div>
  );
}

/** Привязка приложения-аутентификатора: ключ и пошаговая инструкция.
 *
 *  Показывается вместо всей панели, пока роль, которой второй фактор обязателен,
 *  его не привязала. Не баннер с напоминанием: до привязки данные всё равно
 *  закрыты сервером, и мигать пустыми экранами с ошибками незачем.
 *
 *  Ключ показывается **только здесь и только владельцу учётки**. Администратор
 *  его не видит и видеть не должен: знающий ключ может выпускать коды, и второй
 *  фактор перестаёт быть вторым. */
export function TotpEnrollment() {
  const { user, logout, refresh } = useAuth();
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const setup = useQuery({
    queryKey: ["totp-setup"],
    queryFn: setupTotp,
    // Секрет выдаётся один раз за привязку — перезапрашивать его нельзя.
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
  });

  async function onSubmit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await confirmTotp(code.trim());
      toast.success("Приложение привязано");
      await refresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось подтвердить");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="flex min-h-screen flex-col items-center justify-center px-6 py-10">
      <div className="w-full max-w-lg space-y-6">
        <div className="flex items-center gap-2">
          <BrandMark className="h-7 w-7 text-primary" aria-hidden />
          <span className="text-xl font-semibold tracking-tight">Поддержка</span>
        </div>

        <div>
          <h1 className="flex items-center gap-2 text-2xl font-semibold tracking-tight">
            <ShieldCheck className="h-6 w-6 text-primary" />
            Настройте вход по коду
          </h1>
          <p className="mt-2 text-sm text-muted-foreground">
            Раздел работает с паспортными данными под NDA, поэтому одного пароля
            мало. Настройка занимает минуту и делается один раз.
          </p>
        </div>

        {setup.isPending && (
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" /> Готовим ключ…
          </div>
        )}
        {setup.isError && (
          <p className="rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive">
            {(setup.error as ApiError).message}
          </p>
        )}

        {setup.data && (
          <ol className="space-y-5">
            <Step n={1} title="Установите приложение для кодов">
              <p className="text-sm text-muted-foreground">
                Google Authenticator из App Store или Google Play. Подойдёт любое
                другое — Authy, 1Password, Яндекс Ключ: они работают по одному
                стандарту.
              </p>
            </Step>

            <Step n={2} title="Добавьте в него эту учётную запись">
              {setup.data.qr && (
                <img
                  src={setup.data.qr}
                  alt="QR-код для привязки"
                  className="h-44 w-44 rounded-lg bg-white p-2"
                />
              )}
              <p className="text-sm text-muted-foreground">
                {setup.data.qr
                  ? "В приложении нажмите «＋» и отсканируйте код. Если камера не берёт — выберите «Ввести ключ вручную» и введите:"
                  : "В приложении нажмите «＋» → «Ввести ключ вручную» и введите:"}
              </p>
              <SecretKey secret={setup.data.secret} />
              <p className="flex items-start gap-1.5 text-xs text-muted-foreground">
                <TriangleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>
                  Ключ показывается один раз и только вам. Никому его не
                  передавайте — знающий ключ сможет входить вместо вас. Даже
                  супервайзер его не видит: он может только сбросить привязку.
                </span>
              </p>
            </Step>

            <Step n={3} title="Введите код, который показало приложение">
              <form onSubmit={onSubmit} className="space-y-3">
                <div className="space-y-2">
                  <Label htmlFor="totp" className="sr-only">
                    Код из приложения
                  </Label>
                  <Input
                    id="totp"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    placeholder="000000"
                    className="max-w-[12rem] tracking-[0.4em]"
                    value={code}
                    onChange={(event) => setCode(event.target.value)}
                    autoFocus
                  />
                  <p className="text-xs text-muted-foreground">
                    Шесть цифр, меняются каждые 30 секунд. Не успели — введите
                    следующий.
                  </p>
                </div>

                {error && (
                  <p className="rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive">
                    {error}
                  </p>
                )}

                <Button type="submit" disabled={submitting || code.trim().length < 6}>
                  {submitting && <Loader2 className="animate-spin" />}
                  Завершить настройку
                </Button>
              </form>
            </Step>
          </ol>
        )}

        <div className="space-y-1 border-t pt-4 text-xs text-muted-foreground">
          <p>
            Дальше при каждом входе панель будет спрашивать код из приложения —
            после логина и пароля.
          </p>
          <p>
            Потеряли телефон или не довели настройку до конца — обратитесь к
            супервайзеру: он сбросит привязку, и вы начнёте заново с новым ключом.
          </p>
          <p className="pt-1">
            Вошли как {user?.display_name}.{" "}
            <button type="button" className="underline" onClick={() => logout()}>
              Выйти
            </button>
          </p>
        </div>
      </div>
    </div>
  );
}
