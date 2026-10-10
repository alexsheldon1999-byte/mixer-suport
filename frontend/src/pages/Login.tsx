import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Navigate, useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { Eye, Loader2, Users } from "lucide-react";

import { BrandMark } from "@/components/BrandMark";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError, getShiftSlots } from "@/lib/api";
import { useAuth, homeFor } from "@/lib/auth";

/** Сколько мест осталось на смене — видно до входа, чтобы менеджер не узнавал
 *  о роли наблюдателя уже внутри панели. */
function ShiftSlotsNotice() {
  const { data } = useQuery({ queryKey: ["shift-slots"], queryFn: getShiftSlots, refetchInterval: 30_000 });
  if (!data || data.free === null) return null; // без ограничения — говорить не о чем

  if (data.free > 0) {
    return (
      <p className="mt-4 flex items-center gap-2 rounded-md bg-muted px-3 py-2 text-sm text-muted-foreground">
        <Users className="h-4 w-4 shrink-0" />
        Свободных мест на смену: <span className="font-medium tabular-nums text-foreground">{data.free}</span> из{" "}
        <span className="tabular-nums">{data.total}</span> — смена открывается в панели
      </p>
    );
  }
  return (
    <p className="mt-4 flex items-start gap-2 rounded-md bg-warning/15 px-3 py-2 text-sm text-warning-foreground">
      <Eye className="mt-0.5 h-4 w-4 shrink-0" />
      <span>
        Все места на смене заняты ({data.taken} из {data.total}). Войти можно, но открыть смену
        не получится: обращения будут доступны только для просмотра.
      </span>
    </p>
  );
}

export default function Login() {
  const { user, loading, login } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  // Сервер отвечает 428, когда пароль подошёл, но роли нужен второй фактор.
  // Отдельный код ответа избавляет от разбора текста ошибки.
  const [needsCode, setNeedsCode] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  if (!loading && user) return <Navigate to={homeFor(user.role)} replace />;

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const u = await login(username, password, needsCode ? code : undefined);
      if (u.observer) {
        toast.info("Не забудьте открыть смену — без неё отвечать нельзя", { duration: 8000 });
      }
      navigate(homeFor(u.role), { replace: true });
    } catch (err) {
      const needsCodeNow = err instanceof ApiError && err.status === 428;
      // Первое приглашение ввести код — не ошибка, и красным оно пугает зря.
      // Ошибкой становится только неверный код, то есть повторный отказ.
      const firstPrompt = needsCodeNow && !needsCode;
      if (needsCodeNow) {
        setNeedsCode(true);
        setCode("");
      }
      setError(firstPrompt ? null : err instanceof ApiError ? err.message : "Ошибка входа");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="grid min-h-screen lg:grid-cols-2">
      {/* Form panel */}
      <div className="flex flex-col justify-center px-6 py-10 sm:px-10 lg:px-16">
        <div className="mx-auto w-full max-w-sm animate-fade-up">
          <div className="flex items-center gap-2">
            <BrandMark className="h-7 w-7 text-primary" aria-hidden />
            <span className="text-xl font-semibold tracking-tight">Поддержка</span>
          </div>

          <h1 className="mt-8 text-2xl font-semibold tracking-tight">Вход в панель</h1>
          <p className="mt-2 text-sm text-muted-foreground">
            Введите свои данные, чтобы продолжить.
          </p>

          <ShiftSlotsNotice />

          <form onSubmit={onSubmit} className="mt-8 space-y-4">
            <div className="space-y-2">
              <Label htmlFor="username">Имя пользователя</Label>
              <Input
                id="username"
                autoComplete="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                autoFocus
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="password">Пароль</Label>
              <Input
                id="password"
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </div>

            {needsCode && (
              <div className="space-y-2">
                <Label htmlFor="code">Код из приложения</Label>
                <Input
                  id="code"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  placeholder="000000"
                  className="tracking-[0.4em]"
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  autoFocus
                />
                <p className="text-xs text-muted-foreground">
                  Шесть цифр из приложения-аутентификатора. Код действует один
                  раз и меняется каждые 30 секунд. Нет доступа к приложению —
                  супервайзер сбросит привязку, и вы настроите её заново.
                </p>
              </div>
            )}

            {error && (
              <p className="rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>
            )}

            <Button
              type="submit"
              className="w-full"
              disabled={submitting || !username || !password || (needsCode && code.trim().length < 6)}
            >
              {submitting && <Loader2 className="animate-spin" />}
              {needsCode ? "Подтвердить" : "Войти"}
            </Button>
          </form>
        </div>
      </div>

      {/* Brand art panel */}
      <div className="relative hidden overflow-hidden bg-accent lg:block">
        <div
          className="absolute inset-0 opacity-[0.12]"
          style={{
            backgroundImage: "radial-gradient(oklch(var(--foreground)) 0.6px, transparent 0.6px)",
            backgroundSize: "24px 24px",
          }}
        />
        <div className="absolute inset-0 bg-gradient-to-tr from-accent via-transparent to-secondary/50" />
        <div className="relative flex h-full flex-col justify-between p-14">
          <BrandMark className="h-12 w-12 text-primary" aria-hidden />
          <div>
            <p className="text-4xl font-semibold leading-tight tracking-tight text-foreground">
              Одно место для всей поддержки сообщества.
            </p>
            <p className="mt-4 max-w-md text-muted-foreground">
              Telegram и Discord, тикеты, ответы и аналитика команды — в единой панели.
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
