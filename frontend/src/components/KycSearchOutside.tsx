import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { KycIdentityCard } from "@/components/KycIdentityCard";
import { VerificationBadge } from "@/components/VerificationBadge";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { findKyc } from "@/lib/api";

/** Найденные по кошельку или Steam ID вне текущих составов.
 *
 *  Таблица выше показывает только участников идущих турниров — завершённые
 *  платформа не отдаёт. Поэтому человека из прошлого сезона в ней не найти
 *  никаким запросом, и без этого блока поиск по кошельку был бы наполовину бесполезен:
 *  чаще всего ищут как раз того, кто уже отыграл.
 *
 *  Показывается только когда в таблице ничего не нашлось: если участник есть
 *  в составе, он и так виден строкой, и дублировать его незачем.
 */
export function KycSearchOutside({ query }: { query: string }) {
  const [card, setCard] = useState<string | null>(null);
  const needle = query.trim();

  const { data, isFetching } = useQuery({
    queryKey: ["kyc", "find", needle],
    queryFn: () => findKyc(needle),
    // Три символа — минимум и на сервере: по двум буквам совпадёт половина
    // кошельков, и список ничего не объяснит.
    enabled: needle.length >= 3,
  });

  const rows = (data?.players ?? []).filter((row) => !row.in_tournament);
  if (needle.length < 3) return null;
  if (isFetching && rows.length === 0) return <Skeleton className="h-16 w-full" />;
  if (rows.length === 0) return null;

  return (
    <>
      <div className="space-y-2 rounded-xl border border-dashed p-3">
        <p className="text-sm font-medium">
          Найдены вне турниров
          <span className="ml-2 font-normal text-muted-foreground">{rows.length}</span>
        </p>
        <p className="text-xs text-muted-foreground">
          Проверка есть, но в текущих составах этих людей нет: список турниров
          платформы не включает завершённые.
        </p>
        <div className="space-y-1.5">
          {rows.map((row) => (
            <button
              key={row.applicant_id}
              onClick={() => setCard(row.applicant_id)}
              className="flex w-full items-center gap-3 rounded-lg border px-3 py-2 text-left transition-colors hover:border-primary/40 hover:bg-accent/40"
            >
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium">
                  {row.wallet || row.steam_id64 || "—"}
                </span>
                <span className="block truncate font-mono text-xs text-muted-foreground">
                  {row.steam_id64 || "без Steam ID"}
                </span>
              </span>
              <VerificationBadge status={row.status} />
            </button>
          ))}
        </div>
      </div>

      <Dialog open={card !== null} onOpenChange={(v) => !v && setCard(null)}>
        <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>Карточка</DialogTitle>
          </DialogHeader>
          {card && <KycIdentityCard applicantId={card} />}
        </DialogContent>
      </Dialog>
    </>
  );
}

