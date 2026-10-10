import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { setActiveTournament } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import {
  ALL_TOURNAMENTS, CAMPAIGN_STORAGE_KEY, CAMPAIGN_TOURNAMENTS, TOURNAMENT_STORAGE_KEY,
  campaignOf, canSelectWholeCampaign, isCampaign, isTournament,
  type CampaignId, type TournamentId, type TournamentScope,
} from "@/lib/tournaments";

/** Ось контуров в двух уровнях: кампания выбирается логотипом, турнир внутри
 *  неё — тумблером рядом. В запрос уходит одно значение (`scope`): турнир, если
 *  он выбран, иначе кампания целиком. Разворачивает её обратно в набор сервер. */
interface TournamentCtx {
  /** Что уходит в `?tournament=`. */
  scope: TournamentScope;
  /** Положение логотипа. "all" — надзорный взгляд поверх кампаний. */
  campaign: CampaignId | "all";
  /** Выбранный турнир внутри кампании; null — вся кампания. */
  tournament: TournamentId | null;
  setCampaign: (c: CampaignId | "all") => void;
  setTournament: (t: TournamentId | null) => void;
}

const DEFAULT_CAMPAIGN: CampaignId = "winline";

const Ctx = createContext<TournamentCtx>({
  scope: DEFAULT_CAMPAIGN,
  campaign: DEFAULT_CAMPAIGN,
  tournament: null,
  setCampaign: () => {},
  setTournament: () => {},
});

function storedCampaign(): CampaignId | "all" | null {
  const value = localStorage.getItem(CAMPAIGN_STORAGE_KEY);
  if (value === ALL_TOURNAMENTS || (value && isCampaign(value))) return value;
  // До появления кампаний в браузере лежал только турнир. Выводим кампанию из
  // него, иначе первый вход после обновления молча перебрасывал бы менеджера
  // Mixer Cup на чужой контур.
  const legacy = localStorage.getItem(TOURNAMENT_STORAGE_KEY);
  if (legacy === ALL_TOURNAMENTS) return ALL_TOURNAMENTS;
  return legacy ? campaignOf(legacy) : null;
}

function storedTournament(): TournamentId | null {
  const value = localStorage.getItem(TOURNAMENT_STORAGE_KEY);
  return value && isTournament(value) ? value : null;
}

export function TournamentProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  const qc = useQueryClient();
  const [campaign, setC] = useState<CampaignId | "all">(() => storedCampaign() || DEFAULT_CAMPAIGN);
  const [tournament, setT] = useState<TournamentId | null>(storedTournament);

  const scope: TournamentScope =
    campaign === ALL_TOURNAMENTS ? ALL_TOURNAMENTS : (tournament ?? campaign);

  const apply = (nextCampaign: CampaignId | "all", nextTournament: TournamentId | null) => {
    // Турнир из чужой кампании не переживает переключение логотипа: иначе
    // шапка показывала бы PARI, а список — винлайновские обращения.
    const kept =
      nextCampaign !== ALL_TOURNAMENTS &&
      nextTournament &&
      CAMPAIGN_TOURNAMENTS[nextCampaign].includes(nextTournament)
        ? nextTournament
        : null;
    // Пустого выбора быть не должно. Вариант «Оба» есть не у всех ролей, и без
    // него `null` означал не «вся кампания», а «в тумблере не подсвечено
    // ничего»: менеджер видел оба контура сразу, не понимая, какой открыт.
    // Поэтому там, где свода нет, подставляем первый турнир кампании —
    // для PARI это Mixer Cup.
    const valid =
      kept ??
      (nextCampaign !== ALL_TOURNAMENTS && !canSelectWholeCampaign(user?.role)
        ? CAMPAIGN_TOURNAMENTS[nextCampaign][0]
        : null);
    const next: TournamentScope =
      nextCampaign === ALL_TOURNAMENTS ? ALL_TOURNAMENTS : (valid ?? nextCampaign);
    setActiveTournament(next);
    localStorage.setItem(CAMPAIGN_STORAGE_KEY, nextCampaign);
    if (valid) localStorage.setItem(TOURNAMENT_STORAGE_KEY, valid);
    else localStorage.removeItem(TOURNAMENT_STORAGE_KEY);
    setC(nextCampaign);
    setT(valid);
    qc.invalidateQueries(); // every screen is scoped by tournament → refetch on switch
  };

  // Цвет системы задаёт кампания, а выбранный турнир может его перебить —
  // правила лежат в index.css на :root[data-campaign] и :root[data-tournament].
  // Оба атрибута ставятся здесь; надзорный режим «все» не ставит ни одного и
  // остаётся синим. Класс с переходом вешаем только на время перекраски.
  const first = useRef(true);
  useEffect(() => {
    const root = document.documentElement;
    const animate = !first.current;
    first.current = false;
    if (animate) root.classList.add("tournament-shift");
    if (campaign === ALL_TOURNAMENTS) root.removeAttribute("data-campaign");
    else root.setAttribute("data-campaign", campaign);
    if (tournament) root.setAttribute("data-tournament", tournament);
    else root.removeAttribute("data-tournament");
    if (!animate) return;
    const timer = window.setTimeout(() => root.classList.remove("tournament-shift"), 300);
    return () => window.clearTimeout(timer);
  }, [campaign, tournament]);

  // Pick a sensible default per role on login; a CM can't use the combined view.
  useEffect(() => {
    if (!user) return;
    const saved = storedCampaign();
    if (!saved) apply(user.role === "superuser" ? ALL_TOURNAMENTS : DEFAULT_CAMPAIGN, null);
    else if (user.role === "cm" && saved === ALL_TOURNAMENTS) apply(DEFAULT_CAMPAIGN, null);
    else apply(saved, storedTournament());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user]);

  return (
    <Ctx.Provider
      value={{
        scope,
        campaign,
        tournament,
        setCampaign: (c) => apply(c, c === ALL_TOURNAMENTS ? null : tournament),
        setTournament: (t) => apply(t ? (campaignOf(t) ?? campaign) : campaign, t),
      }}
    >
      {children}
    </Ctx.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export const useTournament = () => useContext(Ctx);
