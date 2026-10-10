import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { HelpCircle, TriangleAlert, UserX } from "lucide-react";

import { KycIdentityCard } from "@/components/KycIdentityCard";
import { VerificationBadge } from "@/components/VerificationBadge";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { getSteamMismatch, type SteamMismatchReason, type SteamMismatchRow } from "@/lib/api";
import { useTournament } from "@/lib/tournament";
import { cn } from "@/lib/utils";

/** Причины, по которым проверку не привязать к игроку.
 *
 *  Разделены не ради красоты: чинятся они по-разному. У первых двух ошибка на
 *  стороне человека и правится привязкой, третья — спорная, и прежде чем что-то
 *  делать, надо выяснить, не доигран ли просто турнир. */
const REASON: Record<SteamMismatchReason, {
  label: string; hint: string; icon: typeof UserX; className: string;
}> = {
  missing: {
    label: "Steam ID не указан",
    hint: "Человек прошёл проверку по ссылке, в которой Steam ID не было. Опознать его можно по кошельку.",
    icon: UserX,
    className: "border-amber-500/60 text-amber-700 dark:text-amber-400",
  },
  malformed: {
    label: "Steam ID введён неверно",
    hint: "Указан, но это не SteamID64: опечатка, потерянная цифра или вовсе не идентификатор.",
    icon: TriangleAlert,
    className: "border-rose-500/60 text-rose-700 dark:text-rose-400",
  },
  unknown: {
    label: "Нет на платформе",
    hint: "Похож на настоящий, но такого игрока в составах нет. Либо другой аккаунт Steam, либо турнир уже завершён — завершённые составы платформа не отдаёт.",
    icon: HelpCircle,
    className: "border-slate-400/60 text-slate-600 dark:text-slate-400",
  },
};

const ORDER: SteamMismatchReason[] = ["missing", "malformed", "unknown"];

function ReasonBadge({ reason }: { reason: SteamMismatchReason }) {
  const spec = REASON[reason];
  const Icon = spec.icon;
  return (
    <Badge variant="outline" className={cn("gap-1 whitespace-nowrap", spec.className)}>
      <Icon className="h-3.5 w-3.5" />
      {spec.label}
    </Badge>
  );
}

/** Проверки, которые не привязать к игроку из-за Steam ID.
 *
 *  Рабочий список аналитика: человек верификацию прошёл, а в панели он числится
 *  непроверенным, потому что Steam ID в проверке и на платформе не сходятся.
 *  Именно отсюда шли жалобы «показывает, что не проходил, но это не так».
 *
 *  Только пройденные проверки. Отказ с кривым Steam ID — тоже плохие данные, но
 *  привязка его не изменит, и в рабочем списке ему делать нечего. */
export default function SteamMismatch() {
  const { scope } = useTournament();
  const [filter, setFilter] = useState<SteamMismatchReason | "all">("all");
  const [card, setCard] = useState<string | null>(null);

  const { data, isLoading, isError } = useQuery({
    queryKey: ["kyc", "steam-mismatch", scope],
    queryFn: () => getSteamMismatch(),
  });

  const rows: SteamMismatchRow[] = data?.rows ?? [];
  const counts = data?.counts;
  const shown = filter === "all" ? rows : rows.filter((r) => r.reason === filter);

  return (
    <div className="mx-auto w-full max-w-5xl space-y-5 p-4">
      <div>
        <h1 className="text-xl font-semibold">Проверка есть, Steam ID не сходится</h1>
        <p className="text-sm text-muted-foreground">
          Эти люди верификацию прошли, но привязать её к игроку не удалось. В
          таблице игроков они выглядят непроверенными. Нажмите на строку, чтобы
          открыть карточку — каждое открытие записывается.
        </p>
      </div>

      {isError ? (
        <Card className="border-dashed">
          <CardContent className="pt-6 text-sm text-muted-foreground">
            Не удалось получить список: платформа или проверки недоступны.
          </CardContent>
        </Card>
      ) : isLoading ? (
        <Skeleton className="h-64 w-full" />
      ) : (
        <>
          <div className="flex flex-wrap gap-1.5">
            <button
              onClick={() => setFilter("all")}
              className={cn(
                "rounded-lg px-3 py-1.5 text-sm font-medium transition-colors",
                filter === "all" ? "bg-primary text-primary-foreground" : "bg-muted hover:bg-accent",
              )}
            >
              Все {rows.length}
            </button>
            {ORDER.map((reason) => (
              <button
                key={reason}
                onClick={() => setFilter(reason)}
                title={REASON[reason].hint}
                className={cn(
                  "rounded-lg px-3 py-1.5 text-sm font-medium transition-colors",
                  filter === reason ? "bg-primary text-primary-foreground" : "bg-muted hover:bg-accent",
                )}
              >
                {REASON[reason].label} {counts?.[reason] ?? 0}
              </button>
            ))}
          </div>

          {filter !== "all" && (
            <p className="text-sm text-muted-foreground">{REASON[filter].hint}</p>
          )}

          {shown.length === 0 ? (
            <Card className="border-dashed">
              <CardContent className="pt-6 text-sm text-muted-foreground">
                Таких нет — все пройденные проверки привязаны к игрокам.
              </CardContent>
            </Card>
          ) : (
            <div className="space-y-1.5">
              {shown.map((row) => (
                <button
                  key={`${row.source}:${row.id}`}
                  onClick={() => setCard(row.id)}
                  className="flex w-full items-center gap-3 rounded-lg border px-3 py-2 text-left transition-colors hover:border-primary/40 hover:bg-accent/40"
                >
                  <span className="min-w-0 flex-1">
                    {/* Кошелёк первым: по нему человека и опознают — Steam ID
                        тут как раз тот, которому верить нельзя. */}
                    <span className="block truncate font-mono text-sm">
                      {row.wallet || <span className="text-muted-foreground">кошелёк не указан</span>}
                    </span>
                    <span className="block truncate text-xs text-muted-foreground">
                      Steam ID: {row.steam_raw || "—"} · {row.created_at?.slice(0, 10) || "—"}
                    </span>
                  </span>
                  <ReasonBadge reason={row.reason} />
                  <VerificationBadge status={row.status} />
                </button>
              ))}
            </div>
          )}
        </>
      )}

      <Dialog open={card !== null} onOpenChange={(v) => !v && setCard(null)}>
        <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>Карточка</DialogTitle>
          </DialogHeader>
          {card && <KycIdentityCard applicantId={card} />}
        </DialogContent>
      </Dialog>
    </div>
  );
}
