import { CountBadge } from "@/components/CountBadge";
import { useAuth } from "@/lib/auth";
import { pendingActions, useTicketCounters } from "@/lib/counters";
import { useTournament } from "@/lib/tournament";
import {
  ALL_TOURNAMENTS, CAMPAIGN_TOURNAMENTS, SHORT_LABEL, canSelectWholeCampaign,
  type TournamentId,
} from "@/lib/tournaments";
import { cn } from "@/lib/utils";

/** Турниры внутри выбранной кампании. Бренд называет логотип рядом, поэтому
 *  здесь короткие имена.
 *
 *  У кампании с единственным турниром выбирать нечего — тумблер не рисуется
 *  вовсе, и шапка остаётся чистой. Он же исчезает в надзорном режиме «все
 *  кампании»: сузить до одного турнира там означало бы выйти из режима. */
export function TournamentToggle({ full = false }: { full?: boolean }) {
  const { user } = useAuth();
  const { campaign, tournament, setTournament } = useTournament();
  const { data: counters } = useTicketCounters();
  if (!user || campaign === ALL_TOURNAMENTS) return null;

  const ids = CAMPAIGN_TOURNAMENTS[campaign];
  if (ids.length < 2) return null;

  // Правило одно на всю панель: по нему же выбирается значение по умолчанию
  // при входе и при смене кампании (см. lib/tournaments.ts).
  const canSeeBoth = canSelectWholeCampaign(user.role);
  const options: { value: TournamentId | null; label: string }[] = [
    ...(canSeeBoth ? [{ value: null, label: "Оба" }] : []),
    ...ids.map((id) => ({ value: id as TournamentId | null, label: SHORT_LABEL[id] })),
  ];

  return (
    <div
      className={cn("flex gap-0.5 rounded-lg bg-muted p-0.5", full && "w-full")}
      role="tablist"
      aria-label="Турнир"
    >
      {options.map((o) => (
        <button
          key={o.value ?? "campaign"}
          role="tab"
          aria-selected={tournament === o.value}
          onClick={() => setTournament(o.value)}
          className={cn(
            "flex items-center justify-center whitespace-nowrap rounded-md px-2.5 text-xs font-medium transition-colors",
            full ? "min-h-[44px] flex-1" : "py-1",
            tournament === o.value
              ? "bg-primary text-primary-foreground shadow-sm"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          {o.label}
          {/* New tickets + unseen messages waiting in that contour. */}
          <CountBadge
            count={pendingActions(counters, o.value ?? campaign)}
            label="действий требует внимания"
            tone={tournament === o.value ? "onAccent" : "primary"}
            className="ml-1.5"
          />
        </button>
      ))}
    </div>
  );
}
