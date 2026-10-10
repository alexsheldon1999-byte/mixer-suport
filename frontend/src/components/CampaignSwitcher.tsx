import { Check, ChevronDown } from "lucide-react";

import pariLight from "@/assets/campaign-pari-light.png";
import pariDark from "@/assets/campaign-pari.png";
import winline from "@/assets/campaign-winline.png";
import { BrandMark } from "@/components/BrandMark";
import { CountBadge } from "@/components/CountBadge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useAuth } from "@/lib/auth";
import { pendingActions, useTicketCounters } from "@/lib/counters";
import { useTournament } from "@/lib/tournament";
import { ALL_TOURNAMENTS, CAMPAIGNS, CAMPAIGN_IDS, type CampaignId } from "@/lib/tournaments";
import { cn } from "@/lib/utils";

/** Фирменный знак кампании, по одному на тему.
 *
 *  У Winline знак один на обе темы: оранжевая обводка держит его и на белом, и
 *  на чёрном. У PARI это тёмные буквы на белой плашке без обводки — на светлой
 *  теме плашка слилась бы с фоном, поэтому там знак инвертирован.
 *
 *  ponytail: знаки вырезаны из скриншотов, поэтому растровые и не крупнее
 *  полутора сотен пикселей по высоте. В шапке этого хватает с запасом; потолок
 *  вылезет на печати или на вдвое большем размере. Замена на вектор из
 *  брендбука — подмена файлов, разметка не меняется. */
const MARK: Record<CampaignId, { light: string; dark: string }> = {
  pari: { light: pariLight, dark: pariDark },
  winline: { light: winline, dark: winline },
};

/** Логотип кампании в шапке — он же переключатель между PARI и Winline.
 *
 *  Кампания выбирается здесь, турнир внутри неё — тумблером рядом. Два уровня
 *  вместо одного ряда кнопок: турниров стало три, и в строку они не помещались
 *  даже на настольном экране, не говоря о телефоне. */
export function CampaignSwitcher() {
  const { user } = useAuth();
  const { campaign, setCampaign } = useTournament();
  const { data: counters } = useTicketCounters();
  if (!user) return null;

  // Надзорный взгляд поверх кампаний — тем же, кому доступен свод по турнирам.
  const canSeeAll = ["superuser", "analyst"].includes(user.role);
  const options: (CampaignId | "all")[] = canSeeAll
    ? [ALL_TOURNAMENTS, ...CAMPAIGN_IDS]
    : CAMPAIGN_IDS;

  const label = campaign === ALL_TOURNAMENTS ? "Поддержка" : CAMPAIGNS[campaign];

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="ghost"
          className="-ml-2 shrink-0 gap-2 px-2"
          aria-label={`Кампания: ${label}`}
        >
          {campaign === ALL_TOURNAMENTS ? (
            <>
              <BrandMark className="h-6 w-6 shrink-0 text-primary" aria-hidden />
              <span className="text-base font-semibold tracking-tight sm:text-lg">
                {label}
              </span>
            </>
          ) : (
            // Логотип — сам по себе начертание названия, поэтому дублировать его
            // текстом рядом незачем. Название остаётся в доступном имени кнопки
            // и в пунктах меню.
            // shrink-0 обязателен: кнопка — флекс-строка, и картинка без него
            // сжимается по ширине, теряя пропорции. Базовый класс кнопки
            // защищает от этого только SVG (`[&_svg]:shrink-0`), а знаки —
            // растровые.
            <>
              <img src={MARK[campaign].light} alt="" className="h-6 w-auto shrink-0 dark:hidden" />
              <img src={MARK[campaign].dark} alt="" className="hidden h-6 w-auto shrink-0 dark:block" />
            </>
          )}
          <ChevronDown className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-56">
        {options.map((value) => (
          <DropdownMenuItem
            key={value}
            onClick={() => setCampaign(value)}
            className="gap-2"
          >
            <Check className={cn("h-4 w-4", campaign !== value && "invisible")} />
            <span className="flex-1">
              {value === ALL_TOURNAMENTS ? "Все кампании" : CAMPAIGNS[value]}
            </span>
            {/* Сколько ждёт в соседней кампании — иначе про неё забывают,
                пока не переключишься вручную. */}
            <CountBadge
              count={pendingActions(counters, value)}
              label="действий требует внимания"
              tone="primary"
            />
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
