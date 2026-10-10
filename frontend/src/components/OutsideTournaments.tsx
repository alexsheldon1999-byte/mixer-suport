import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { UserSearch } from "lucide-react";

import { KycIdentityCard } from "@/components/KycIdentityCard";
import { VerificationBadge } from "@/components/VerificationBadge";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { getKycOutside } from "@/lib/api";

/** Проверенные, которых нет ни в одном доступном составе.
 *
 *  Зачем отдельный список: API турниров отдаёт только идущие, а завершённые
 *  скрывает. Человек прошёл верификацию, турнир кончился — и в панели он
 *  пропадал совсем: в таблице игроков его нет, а искать по нику нечего.
 *
 *  Открывается по кнопке, а не грузится сразу: обход составов у платформы
 *  небыстрый, и платить за него при каждом заходе на страницу незачем.
 */
export function OutsideTournaments() {
  const [open, setOpen] = useState(false);
  const [card, setCard] = useState<string | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ["kyc", "outside"],
    queryFn: getKycOutside,
    enabled: open,
  });

  const rows = data?.players ?? [];
  const live = rows.filter((r) => !r.archived).length;

  return (
    <>
      <Button variant="outline" size="sm" className="gap-2" onClick={() => setOpen(true)}>
        <UserSearch className="h-4 w-4" />
        Не в турнире
      </Button>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-3xl">
          <DialogHeader>
            <DialogTitle>Проверены, но не в турнире</DialogTitle>
          </DialogHeader>

          <p className="text-sm text-muted-foreground">
            Люди с пройденной проверкой, которых нет ни в одном доступном составе.
            Список турниров платформы не включает завершённые — поэтому участник
            прошлого турнира выглядит пропавшим, хотя проверку проходил.
          </p>

          {isLoading ? (
            <Skeleton className="h-40 w-full" />
          ) : rows.length === 0 ? (
            <p className="py-6 text-center text-sm text-muted-foreground">
              Таких нет: все проверенные есть в составах.
            </p>
          ) : (
            <>
              <p className="text-xs text-muted-foreground">
                Всего {rows.length} · проверок в системе {live} · из архива {rows.length - live}
              </p>
              <div className="space-y-1.5">
                {rows.map((row) => (
                  <button
                    key={row.applicant_id}
                    onClick={() => setCard(row.applicant_id)}
                    className="flex w-full items-center gap-3 rounded-lg border px-3 py-2 text-left transition-colors hover:border-primary/40 hover:bg-accent/40"
                  >
                    <span className="min-w-0 flex-1">
                      <span className="block truncate font-mono text-sm">{row.steam_id64}</span>
                      <span className="text-xs text-muted-foreground">
                        {row.created_at?.slice(0, 10) || "—"}
                      </span>
                    </span>
                    <VerificationBadge status={row.status} />
                  </button>
                ))}
              </div>
            </>
          )}
        </DialogContent>
      </Dialog>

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
