// Mirrors app/services/tournaments.py — keep in sync.

// Кампания — компания, под эгидой которой идёт турнир. Переключается логотипом
// в шапке; турнир внутри неё — тумблером рядом.
export const CAMPAIGNS = {
  pari: "PARI",
  winline: "Winline",
} as const;

export type CampaignId = keyof typeof CAMPAIGNS;

// id → название с брендом. Два турнира зовутся «Super Mixer», и в значке на
// обращении или в уведомлении различить их можно только по кампании.
// Идентификатор `super_mixer` принадлежит Winline по историческим причинам: он
// проставлен на каждой существующей строке, и переименование стоило бы миграции.
export const TOURNAMENTS = {
  mixer_cup: "PARI Mixer Cup",
  pari_super_mixer: "PARI Super Mixer",
  super_mixer: "Winline Super Mixer",
} as const;

export type TournamentId = keyof typeof TOURNAMENTS;

// Внутри кампании бренд уже назван логотипом рядом — в тумблере он лишний шум.
export const SHORT_LABEL: Record<TournamentId, string> = {
  mixer_cup: "Mixer Cup",
  pari_super_mixer: "Super Mixer",
  super_mixer: "Super Mixer",
};

export const CAMPAIGN_TOURNAMENTS: Record<CampaignId, readonly TournamentId[]> = {
  pari: ["mixer_cup", "pari_super_mixer"],
  winline: ["super_mixer"],
};

// Что уходит в ?tournament=: турнир, кампания целиком или «все» (супервайзер).
export type TournamentScope = TournamentId | CampaignId | "all";

export const ALL_TOURNAMENTS = "all";
export const TOURNAMENT_STORAGE_KEY = "active-tournament";
export const CAMPAIGN_STORAGE_KEY = "active-campaign";

export const CAMPAIGN_IDS = Object.keys(CAMPAIGNS) as CampaignId[];
export const TOURNAMENT_IDS = Object.keys(TOURNAMENTS) as TournamentId[];

/** Кому доступен свод по кампании целиком — вариант «Оба» в тумблере.
 *
 *  Тем же, кому нужен взгляд поверх контуров: супервайзеру это надзор,
 *  аналитику — сквозная работа по игрокам. Остальным такого варианта нет, и у
 *  них турнир обязан быть выбран всегда: иначе в тумблере не подсвечено ничего,
 *  а список молча показывает оба контура сразу.
 *
 *  Живёт здесь, а не в тумблере: по этому же правилу выбирается значение по
 *  умолчанию при входе и при смене кампании, и разъехаться они не должны. */
export function canSelectWholeCampaign(role: string | undefined): boolean {
  return role === "superuser" || role === "analyst";
}

export function isCampaign(scope: string): scope is CampaignId {
  return scope in CAMPAIGNS;
}

export function isTournament(scope: string): scope is TournamentId {
  return scope in TOURNAMENTS;
}

export function campaignOf(tournament: string): CampaignId | null {
  return CAMPAIGN_IDS.find((c) => CAMPAIGN_TOURNAMENTS[c].includes(tournament as TournamentId)) ?? null;
}

/** Турниры, попадающие в область просмотра. Одна точка разворачивания кампании
 *  в набор — ею же считаются значки и режутся списки. */
export function tournamentsIn(scope: TournamentScope): readonly TournamentId[] {
  if (scope === ALL_TOURNAMENTS) return TOURNAMENT_IDS;
  if (isCampaign(scope)) return CAMPAIGN_TOURNAMENTS[scope];
  return [scope];
}

// Tournaments with code-word registration (mirror of REGISTRATION_TOURNAMENTS
// in app/services/tournaments.py). Mixer Cup has none.
const REGISTRATION_TOURNAMENTS: TournamentId[] = ["super_mixer"];

export function hasRegistration(scope: TournamentScope): boolean {
  return tournamentsIn(scope).some((t) => REGISTRATION_TOURNAMENTS.includes(t));
}

export function tournamentLabel(scope: TournamentScope): string {
  if (scope === ALL_TOURNAMENTS) return "Все турниры";
  if (isCampaign(scope)) return CAMPAIGNS[scope];
  return TOURNAMENTS[scope];
}
